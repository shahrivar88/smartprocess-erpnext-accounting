"""Atomic link records between SmartProcess documents and native ERPNext vouchers."""

from __future__ import annotations

from collections import OrderedDict

import frappe
from frappe import _
from frappe.utils import cint, getdate

LINK_DOCTYPE = "SmartProcess Native Posting Link"
SETTINGS_DOCTYPE = "SmartProcess Accounting Settings"
PAYMENT_ENTRY_DOCTYPE = "Payment Entry"
JOURNAL_ENTRY_DOCTYPE = "Journal Entry"
NATIVE_DOCTYPES = (PAYMENT_ENTRY_DOCTYPE, JOURNAL_ENTRY_DOCTYPE)
NATIVE_LINK_IGNORE = (
	LINK_DOCTYPE,
	"SmartProcess Accounting Document",
	"SmartProcess Receipt Conversion",
	"GL Entry",
	"Payment Ledger Entry",
	"Repost Payment Ledger",
	"Repost Payment Ledger Items",
	"Repost Accounting Ledger",
	"Repost Accounting Ledger Items",
	"Unreconcile Payment",
	"Unreconcile Payment Entries",
)


def native_backend_enabled() -> bool:
	"""The existing settlement switch also activates the native JE backend."""
	meta = frappe.get_meta(SETTINGS_DOCTYPE)
	if not meta.has_field("enable_payment_entry_settlement"):
		return False
	return bool(cint(frappe.db.get_single_value(SETTINGS_DOCTYPE, "enable_payment_entry_settlement")))


def links_for_source(source_doctype: str, source_name: str, filters: dict | None = None) -> list:
	if not source_doctype or not source_name:
		return []
	criteria = {"source_doctype": source_doctype, "source_name": source_name}
	if filters:
		criteria.update(filters)
	return frappe.get_all(
		LINK_DOCTYPE,
		filters=criteria,
		fields=[
			"name",
			"source_doctype",
			"source_name",
			"source_row",
			"source_side",
			"link_role",
			"native_doctype",
			"native_name",
			"native_detail_no",
			"company",
			"posting_date",
			"amount",
		],
		order_by="creation, name",
		limit_page_length=0,
	)


def has_links(source_doctype: str, source_name: str, *, native_doctype: str | None = None) -> bool:
	filters = {"source_doctype": source_doctype, "source_name": source_name}
	if native_doctype:
		filters["native_doctype"] = native_doctype
	return bool(frappe.db.exists(LINK_DOCTYPE, filters))


def lock_source_document(source_doctype: str, source_name: str) -> None:
	"""Serialize native posting attempts on one source document."""
	if not source_doctype or not source_name:
		frappe.throw(_("A source document is required for native posting."))
	stored = frappe.db.get_value(source_doctype, source_name, "name", for_update=True)
	if not stored:
		frappe.throw(_("Source document {0} no longer exists.").format(source_name))


def assert_source_unposted(source_doctype: str, source_name: str) -> None:
	"""Reject a second native or legacy posting for the same source document."""
	if has_links(source_doctype, source_name):
		frappe.throw(_("This document already has a native accounting posting."))
	if source_doctype == "SmartProcess Accounting Document" and frappe.db.exists(
		"SmartProcess Accounting Posting",
		{"source_document": source_name},
	):
		frappe.throw(_("This document already has a SmartProcess accounting posting."))
	if frappe.db.exists(
		"GL Entry",
		{
			"voucher_type": source_doctype,
			"voucher_no": source_name,
			"is_cancelled": 0,
		},
	):
		frappe.throw(_("This document already has active General Ledger entries."))


def allow_native_cancel(native, source_doc) -> None:
	native.flags.smartprocess_cancel_source = (source_doc.doctype, source_doc.name)


def record_link(
	*,
	source_doctype: str,
	source_name: str,
	source_row: str | None,
	source_side: str | None,
	native_doctype: str,
	native_name: str,
	native_detail_no: str | None = None,
	company: str | None = None,
	posting_date=None,
	amount=None,
	link_role: str = "Document",
) -> str:
	"""Insert one immutable link row without committing the caller's transaction."""
	doc = frappe.get_doc(
		{
			"doctype": LINK_DOCTYPE,
			"source_doctype": source_doctype,
			"source_name": source_name,
			"source_row": source_row or None,
			"source_side": source_side or None,
			"link_role": link_role or "Document",
			"native_doctype": native_doctype,
			"native_name": native_name,
			"native_detail_no": native_detail_no or None,
			"company": company,
			"posting_date": getdate(posting_date) if posting_date else None,
			"amount": float(amount) if amount not in (None, "") else 0,
		}
	)
	doc.flags.from_native_posting = True
	doc.insert()
	return doc.name


def record_document_links(doc, lines, native_docs: list[tuple]) -> list[str]:
	"""Persist links for each native voucher account row produced from ``lines``.

	``native_docs`` is an ordered list of ``(line, native_doctype, native_name, native_detail_no)``.
	"""
	names = []
	for line, native_doctype, native_name, detail_no in native_docs:
		record_link(
			source_doctype=doc.doctype,
			source_name=doc.name,
			source_row=line.voucher_detail_no,
			source_side="fee" if getattr(line, "is_fee", False) else line.side,
			native_doctype=native_doctype,
			native_name=native_name,
			native_detail_no=detail_no,
			company=doc.company,
			posting_date=line.posting_date,
			amount=line.amount,
			link_role="Document",
		)
		names.append(native_name)
	return names


def record_payment_entry_links(doc, payment_name: str, payment) -> None:
	"""Record both sides of the single Pair behind a Path A Payment Entry."""
	for pair in doc.operational_pairs or []:
		for side in ("debit", "credit"):
			record_link(
				source_doctype=doc.doctype,
				source_name=doc.name,
				source_row=pair.name,
				source_side=side,
				native_doctype=PAYMENT_ENTRY_DOCTYPE,
				native_name=payment_name,
				company=doc.company,
				posting_date=pair.get("receipt_posting_date") or doc.posting_date,
				amount=pair.get(f"{side}_company_amount"),
				link_role="Document",
			)


def linked_native_documents(source_doctype: str, source_name: str) -> list[tuple[str, str]]:
	"""Distinct active-capable native documents in stable order."""
	rows = links_for_source(
		source_doctype,
		source_name,
		{"native_doctype": ["in", list(NATIVE_DOCTYPES)]},
	)
	ordered = OrderedDict()
	for row in rows:
		ordered[(row.native_doctype, row.native_name)] = None
	return list(ordered)


def cancel_linked_documents(doc) -> bool:
	"""Cancel every native document linked to ``doc`` atomically.

	Returns False when the document has no native links. Raises and restores the
	savepoint if any linked document cannot be cancelled.
	"""
	linked = linked_native_documents(doc.doctype, doc.name)
	if not linked:
		return False

	def _cancel_all():
		for native_doctype, native_name in linked:
			_cancel_native(native_doctype, native_name, doc)
		return True

	return atomic(_cancel_all)


def _cancel_native(native_doctype: str, native_name: str, source_doc) -> None:
	native = frappe.get_doc(native_doctype, native_name)
	state = cint(native.docstatus)
	if state == 2:
		return
	if state != 1:
		frappe.throw(_("Linked {0} {1} is not submitted.").format(native_doctype, native_name))
	frappe.has_permission(native_doctype, "cancel", doc=native, throw=True)
	allow_native_cancel(native, source_doc)
	native.ignore_linked_doctypes = tuple(NATIVE_LINK_IGNORE) + (source_doc.doctype,)
	_wrap_cancel_ignore_links(native, source_doc)
	native.cancel()


def _wrap_cancel_ignore_links(native, source_doc) -> None:
	"""Keep audit links intact while keeping Frappe's own link checks in force."""
	original = native.on_cancel

	def on_cancel(*args, **kwargs):
		original(*args, **kwargs)
		ignored = tuple(getattr(native, "ignore_linked_doctypes", None) or ())
		extra = [doctype for doctype in (*NATIVE_LINK_IGNORE, source_doc.doctype) if doctype not in ignored]
		if extra:
			native.ignore_linked_doctypes = ignored + tuple(extra)

	native.on_cancel = on_cancel


def atomic(action):
	"""Run ``action`` inside a named savepoint; rollback on any failure."""
	point = f"smartprocess_native_{frappe.generate_hash(length=8)}"
	frappe.db.savepoint(point)
	try:
		return action()
	except Exception:
		frappe.db.rollback(save_point=point)
		raise
