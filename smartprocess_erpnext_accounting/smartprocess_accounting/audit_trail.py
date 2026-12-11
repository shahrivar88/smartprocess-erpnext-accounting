"""Opt-in deletion of cancelled documents only when accounting history is absent."""
from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, escape_html

SETTINGS = "SmartProcess Accounting Settings"
FLAG = "allow_cancelled_document_deletion"
DOCTYPES = ("SmartProcess Accounting Document", "SmartProcess Receipt Conversion")
ROLES = {"Accounts Manager", "System Manager"}


def deletion_problem(doc):
	if doc.doctype not in DOCTYPES or cint(doc.docstatus) != 2:
		return _("Only cancelled SmartProcess financial documents are eligible.")
	if not cint(frappe.db.get_single_value(SETTINGS, FLAG)):
		return _("Controlled deletion is disabled in SmartProcess Accounting Settings.")
	if not ROLES.intersection(frappe.get_roles()) or not frappe.has_permission(doc.doctype, "delete", doc=doc):
		return _("You do not have permission to delete this cancelled document.")
	# Never allow the parent AccountsController to erase ledger history, including
	# cancelled/delinked rows. Posting units are permanent and retain their source.
	if cint(frappe.db.get_single_value("Accounts Settings", "delete_linked_ledger_entries")):
		return _("Disable automatic linked ledger deletion before attempting this operation.")
	for table in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry"):
		if frappe.db.exists(table, {"voucher_type": doc.doctype, "voucher_no": doc.name}):
			return _("Deletion blocked: accounting history exists in {0}.").format(_(table))
	if frappe.db.exists("GL Entry", {"against_voucher_type": doc.doctype, "against_voucher": doc.name}) or frappe.db.exists(
		"Payment Ledger Entry", {"against_voucher_type": doc.doctype, "against_voucher_no": doc.name}
	):
		return _("Deletion blocked: a ledger entry references this document.")
	if frappe.db.exists("SmartProcess Accounting Posting", {"source_document": doc.name}):
		return _("Deletion blocked: an internal Accounting Posting exists. The audit history must be retained.")
	if doc.get("settlement_payment_entry") or doc.get("amended_from") or doc.get("source_receipt"):
		return _("Linked or amended accounting documents cannot be deleted.")
	if frappe.db.exists(doc.doctype, {"amended_from": doc.name}):
		return _("Linked or amended accounting documents cannot be deleted.")
	if doc.doctype == DOCTYPES[0] and frappe.db.exists(DOCTYPES[1], {"source_receipt": doc.name}):
		return _("Linked or amended accounting documents cannot be deleted.")
	return None


def keep_cancelled_history(doc) -> None:
	"""Standard delete and bulk delete must not bypass the reason-bearing action."""
	if cint(doc.docstatus) != 2:
		return
	problem = deletion_problem(doc)
	if problem:
		frappe.throw(problem)
	if frappe.flags.get("sp_cancelled_delete") != (doc.doctype, doc.name):
		frappe.throw(_("Use the controlled cancelled-document deletion action and provide a reason."))


def assert_unused_deleted_name(doc):
	if doc.is_new() and frappe.db.exists("Deleted Document", {"deleted_doctype": doc.doctype, "deleted_name": doc.name}):
		frappe.throw(_("An archived accounting document number cannot be reused."))


def reserve_deleted_name(doc):
	"""Use native naming series; never reuse a name retained by Deleted Document."""
	from frappe.model.naming import set_name_by_naming_series

	if not doc.meta.autoname.startswith("naming_series:"):
		return
	for _attempt in range(1000):
		set_name_by_naming_series(doc)
		if not frappe.db.exists("Deleted Document", {"deleted_doctype": doc.doctype, "deleted_name": doc.name}):
			return
	frappe.throw(_("Unable to allocate an unused accounting document number."))


def _read_doc(doctype, name):
	if doctype not in DOCTYPES:
		frappe.throw(_("Unsupported document type."))
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	return doc


@frappe.whitelist(methods=["POST"])
def can_delete_cancelled(doctype, name):
	doc = _read_doc(doctype, name)
	problem = deletion_problem(doc)
	return {"allowed": problem is None, "reason": problem}


@frappe.whitelist(methods=["POST"])
def delete_cancelled(doctype, name, reason):
	doc = _read_doc(doctype, name)
	reason = reason.strip() if isinstance(reason, str) else ""
	if not reason or len(reason) > 1000:
		frappe.throw(_("A deletion reason of 1 to 1000 characters is required."))
	problem = deletion_problem(doc)
	if problem:
		frappe.throw(problem)
	previous = frappe.flags.get("sp_cancelled_delete")
	try:
		frappe.flags.sp_cancelled_delete = (doctype, name)
		# Native Frappe permission, locks, link checks, rollback and Deleted Document.
		frappe.delete_doc(doctype, name, delete_permanently=False)
		archive = frappe.db.get_value("Deleted Document", {
			"deleted_doctype": doctype, "deleted_name": name, "owner": frappe.session.user,
		}, "name", order_by="creation desc")
		if not archive:
			frappe.throw(_("Deletion audit record was not created."))
		frappe.get_doc("Deleted Document", archive).add_comment(
			"Comment", text=escape_html(reason)
		)
	finally:
		frappe.flags.sp_cancelled_delete = previous
	return {"deleted": True}
