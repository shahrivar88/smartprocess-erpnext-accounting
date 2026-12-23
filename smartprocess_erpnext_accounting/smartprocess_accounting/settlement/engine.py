# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Submit and cancel Path A through a standard Payment Entry document."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, getdate

from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.allocation import (
	INVOICE_TYPES,
	normalize_mode,
	offers_from_outstanding,
	resolve_allocations,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.eligibility import (
	SettlementSkip,
	settlement_leg,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.payment_entry_builder import (
	REMARK_PREFIX,
	payment_entry_values,
)

LINK_FIELD = "settlement_payment_entry"
MODE_FIELD = "settlement_mode"
ROWS_FIELD = "settlement_allocations"
PARENT_DOCTYPE = "SmartProcess Accounting Document"


def post_via_payment_entry(doc) -> bool:
	"""Create and submit one Payment Entry. Return False to keep the posting path."""
	leg = settlement_leg(doc)
	if isinstance(leg, SettlementSkip):
		return False
	from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
		assert_ledger_account_safe,
	)

	assert_ledger_account_safe(
		leg.company,
		leg.party_account,
		party_type=leg.party_type,
		party=leg.party,
		currency=leg.party_currency,
		label=_("Party Account"),
	)
	from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import (
		assert_source_unposted,
		atomic as run_atomically,
		lock_source_document,
		record_payment_entry_links,
	)

	lock_source_document(doc.doctype, doc.name)
	existing = find_settlement_payment_entry(doc.name)
	if existing:
		frappe.throw(_("This document already has Payment Entry {0}.").format(existing))
	assert_source_unposted(doc.doctype, doc.name)
	invoices = [] if normalize_mode(doc.get(MODE_FIELD)) == "Open" else load_open_invoices(leg)
	plan = resolve_allocations(
		doc.get(MODE_FIELD),
		leg.party_amount,
		invoices,
		_chosen_rows(doc),
		account=leg.party_account,
		currency=leg.party_currency,
		party_type=leg.party_type,
	)
	values = payment_entry_values(leg, plan, source_doctype=doc.doctype, source_name=doc.name)

	def _create():
		payment = frappe.get_doc(values)
		payment.insert()
		payment.submit()
		record_payment_entry_links(doc, payment.name, payment)
		_store_link(doc, payment.name)
		return payment

	run_atomically(_create)
	return True


def cancel_settlement_if_present(doc) -> bool:
	name = find_settlement_payment_entry(doc.name, include_cancelled=True)
	if not name:
		return False
	_lock_payment(name)
	payment = frappe.get_doc("Payment Entry", name)
	if cint(payment.docstatus) == 2:
		return True
	if cint(payment.docstatus) != 1:
		frappe.throw(_("وضعیت سند پرداخت معتبر نیست."))
	frappe.has_permission("Payment Entry", "cancel", doc=payment, throw=True)
	from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import allow_native_cancel

	allow_native_cancel(payment, doc)
	_cancel_payment_keeping_parent_link(payment)
	return True


def settlement_used(doc) -> bool:
	from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import has_links

	return bool(find_settlement_payment_entry(doc.name, include_cancelled=True)) or has_links(doc.doctype, doc.name)


def find_settlement_payment_entry(source_name, include_cancelled=False):
	if not source_name:
		return None
	# A text marker can block an ambiguous legacy operation, never authorize a cancellation.
	stored = frappe.db.get_value(PARENT_DOCTYPE, source_name, LINK_FIELD)
	if stored:
		payment = frappe.db.get_value("Payment Entry", stored,
			["company", "docstatus", "remarks"], as_dict=True)
		owners = frappe.get_all(PARENT_DOCTYPE, filters={LINK_FIELD: stored}, pluck="name", limit_page_length=2)
		if (not payment or owners != [source_name]
			or payment.company != frappe.db.get_value(PARENT_DOCTYPE, source_name, "company")
			or frappe.db.exists("SmartProcess Accounting Posting", {"source_document": source_name, "docstatus": 1})):
			frappe.throw(_("ارتباط سند پرداخت مبهم است. پیش از ادامه آن را بررسی کنید."))
		if not include_cancelled or payment.docstatus not in (1, 2):
			frappe.throw(_("این سند از قبل به پرداخت متصل است."))
		from .reconciliation import parse_source_document
		marker = parse_source_document(payment.remarks)
		if marker and marker != source_name:
			frappe.throw(_("مرجع پرداخت با سند مادر یکسان نیست."))
		return stored
	from .reconciliation import parse_source_document
	marker = f"{REMARK_PREFIX} {PARENT_DOCTYPE}/{source_name}"
	for row in frappe.get_all("Payment Entry", filters={"remarks": ["like", marker + "%"], "docstatus": 1}, fields=["remarks"]):
		if parse_source_document(row.remarks) == source_name:
			frappe.throw(_("پرداخت قدیمی بدون ارتباط قطعی یافت شد. بررسی دستی لازم است."))
	return None


def load_open_invoices(leg):
	from erpnext.accounts.utils import get_outstanding_invoices
	from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
		assert_ledger_account_safe,
	)

	assert_ledger_account_safe(
		leg.company,
		leg.party_account,
		party_type=leg.party_type,
		party=leg.party,
		currency=leg.party_currency,
		label=_("Party Account"),
	)
	expected = INVOICE_TYPES[leg.party_type]
	ple = frappe.qb.DocType("Payment Ledger Entry")
	rows = get_outstanding_invoices(
		leg.party_type,
		leg.party,
		[leg.party_account],
		posting_date=[ple.posting_date <= getdate(leg.posting_date)],
	)
	visible = set(frappe.get_list(expected, filters={"company": leg.company, "name": ["in", [r.get("voucher_no") for r in rows]]}, pluck="name", limit_page_length=0)) if rows else set()
	return offers_from_outstanding(
		[row for row in rows if row.get("voucher_no") in visible and (row.get("voucher_type") or expected) == expected and row.get("posting_date") and frappe.utils.getdate(row["posting_date"]) <= frappe.utils.getdate(leg.posting_date)],
		voucher_type=expected,
	)


def _chosen_rows(doc):
	if normalize_mode(doc.get(MODE_FIELD)) != "Manual":
		return []
	if not frappe.get_meta(doc.doctype).has_field(ROWS_FIELD):
		return []
	return [
		{
			"voucher_type": row.voucher_type,
			"voucher_no": row.voucher_no,
			"allocated": row.allocated_amount,
		}
		for row in doc.get(ROWS_FIELD) or []
	]


def _cancel_payment_keeping_parent_link(payment) -> None:
	# Payment Entry.on_cancel replaces ignore_linked_doctypes. Re-add the
	# parent after that hook so Frappe's own link check still runs.
	original = payment.on_cancel

	def on_cancel(*_args, **_kwargs):
		original()
		ignored = list(getattr(payment, "ignore_linked_doctypes", None) or [])
		for doctype in (PARENT_DOCTYPE, "SmartProcess Native Posting Link"):
			if doctype not in ignored:
				ignored.append(doctype)
		payment.ignore_linked_doctypes = ignored

	payment.on_cancel = on_cancel
	payment.cancel()


def _lock_payment(name: str) -> None:
	frappe.db.sql("select name from `tabPayment Entry` where name=%s for update", name)


def _store_link(doc, payment_name):
	if not frappe.get_meta(doc.doctype).has_field(LINK_FIELD):
		return
	doc.settlement_payment_entry = payment_name
	if doc.name:
		frappe.db.set_value(doc.doctype, doc.name, LINK_FIELD, payment_name, update_modified=False)
