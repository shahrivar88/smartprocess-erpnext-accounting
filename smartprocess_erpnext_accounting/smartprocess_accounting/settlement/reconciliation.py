# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Allocate open invoices through standard Payment Reconciliation. No GL writes here."""

from __future__ import annotations

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import flt

from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.payment_entry_builder import (
	REMARK_PREFIX,
)


def load_open_entries(filters: dict) -> dict:
	_assert_filters(filters)
	tool = _tool(filters)
	tool.get_unreconciled_entries()
	invoices = _rows(tool.invoices, filters.get("currency"))
	payments = _rows(tool.payments, filters.get("currency"))
	refs = [r["reference_name"] for r in payments if r.get("reference_type") == "Payment Entry" and r.get("reference_name")]
	owners = {}
	if refs:
		for row in frappe.get_list("SmartProcess Accounting Document",
			filters={"company": filters["company"], "docstatus": 1, "settlement_payment_entry": ["in", refs]},
			fields=["name", "settlement_payment_entry"], limit_page_length=0):
			ref = row.settlement_payment_entry
			owners[ref] = row.name if ref not in owners else None
	for payment in payments:
		payment["source_document"] = owners.get(payment.get("reference_name")) if payment.get("reference_type") == "Payment Entry" else None
	from .historical import list_unallocatable_credits

	legacy = list_unallocatable_credits(filters)
	return {
		"invoices": invoices,
		"payments": payments,
		"outstanding": sum(Decimal(str(row.get("outstanding_amount") or 0)) for row in invoices),
		"unallocated": sum(Decimal(str(row.get("amount") or 0)) for row in payments),
		"legacy_unallocatable": legacy,
	}


def suggest_fifo(filters: dict) -> list[dict]:
	entries = load_open_entries(filters)
	tool = _tool(filters)
	for row in entries["invoices"]:
		tool.append("invoices", row)
	for row in entries["payments"]:
		tool.append("payments", row)
	tool.allocate_entries(
		frappe._dict(invoices=list(entries["invoices"]), payments=list(entries["payments"]))
	)
	return [_plain(row) for row in tool.allocation if flt(row.allocated_amount)]


def apply_allocations(filters: dict, allocations: list[dict] | None = None) -> dict:
	_assert_filters(filters)
	if not isinstance(allocations, list) or not allocations:
		frappe.throw(_("هیچ تخصیصی برای ثبت وجود ندارد."))
	point = f"sp_reconcile_{frappe.generate_hash(length=10)}"
	frappe.db.savepoint(point)
	try:
		# Match Frappe's save order (document rows before Account rows) so a
		# concurrent cancel/update of a payment or invoice cannot deadlock with
		# reconciliation's account lock. These are locking reads, so the
		# consistent snapshot used by load_open_entries starts after them.
		_lock_allocation_documents(allocations)
		_lock_account(filters["account"])
		entries = load_open_entries(filters)
		tool = _tool(filters)
		for row in entries["invoices"]:
			tool.append("invoices", row)
		for row in entries["payments"]:
			tool.append("payments", row)
		# Only freshly generated ERPNext rows may reach reconcile(), including FX metadata.
		tool.allocate_entries(frappe._dict(invoices=list(entries["invoices"]), payments=list(entries["payments"])))
		current = [_plain(r) for r in tool.allocation if flt(r.allocated_amount)]
		if not current or _signature(current) != _signature(allocations):
			frappe.throw(_("پیشنهاد تخصیص تغییر کرده است. دوباره پیش‌نمایش بگیرید."))
		tool.reconcile()
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import posting_guard

		posting_guard.release_reconciliation_savepoint()
		posting_guard.validate_reconciliation_pairs(
			filters["company"], allocations, account=filters["account"]
		)
		result = load_open_entries(filters)
	except Exception:
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import posting_guard

		posting_guard.clear_reconciliation_savepoint()
		try:
			frappe.db.rollback(save_point=point)
		except Exception:
			# A database-level deadlock rollback may already have removed the
			# savepoint; keep the original failure visible to the caller.
			pass
		raise
	frappe.db.release_savepoint(point)
	return result


def _signature(rows):
	from ..decimal_utils import to_decimal
	keys = ("reference_type", "reference_name", "invoice_type", "invoice_number", "currency",
		"difference_account", "gain_loss_posting_date", "reference_row", "payment_term")
	amounts = ("allocated_amount", "exchange_rate", "difference_amount", "unreconciled_amount")
	return [tuple(str(row.get(k) or "") for k in keys) +
		tuple(to_decimal(row.get(k), k) for k in amounts) for row in rows]


def linked_allocations(company: str, doctype: str, name: str) -> list[dict]:
	from erpnext.accounts.doctype.unreconcile_payment.unreconcile_payment import (
		get_linked_payments_for_doc,
	)

	frappe.has_permission(doctype, "read", doc=name, throw=True)
	return get_linked_payments_for_doc(company=company, doctype=doctype, docname=name)


def unreconcile_selection(selections: list[dict]) -> None:
	from erpnext.accounts.doctype.unreconcile_payment.unreconcile_payment import (
		create_unreconcile_doc_for_selection,
	)

	if not selections:
		frappe.throw(_("یک ردیف تخصیص برای لغو تطبیق لازم است."))
	point = f"sp_unreconcile_{frappe.generate_hash(length=10)}"
	frappe.db.savepoint(point)
	try:
		create_unreconcile_doc_for_selection(selections)
	except Exception:
		frappe.db.rollback(save_point=point)
		raise
	frappe.db.release_savepoint(point)


def source_document_of(payment_name: str | None) -> str | None:
	if not payment_name:
		return None
	owners = frappe.get_list("SmartProcess Accounting Document", filters={"settlement_payment_entry": payment_name, "docstatus": 1}, pluck="name", limit_page_length=2)
	return owners[0] if len(owners) == 1 else None


def parse_source_document(remarks: str | None) -> str | None:
	marker = f"{REMARK_PREFIX} SmartProcess Accounting Document/"
	text = remarks or ""
	if not text.startswith(marker):
		return None
	return text[len(marker):].partition("\n")[0].strip() or None


def _assert_filters(filters: dict) -> None:
	for field in ("company", "party_type", "party", "account"):
		if not filters.get(field):
			frappe.throw(_("شرکت، نوع طرف‌حساب، طرف‌حساب و حساب لازم است."))
	# The Company and Account checks apply User Permissions; the party check alone
	# would let a company-restricted user reach another Company's ledger.
	if not frappe.has_permission("Company", "read", doc=filters["company"]):
		frappe.throw(_("اجازه دسترسی به این شرکت را ندارید."), frappe.PermissionError)
	if filters["party_type"] not in ("Customer", "Supplier"):
		frappe.throw(_("تطبیق استاندارد فقط برای مشتری و تأمین‌کننده است."))
	if not frappe.has_permission(filters["party_type"], "read", doc=filters["party"]):
		frappe.throw(_("اجازه خواندن این طرف‌حساب را ندارید."), frappe.PermissionError)
	if not frappe.has_permission("Account", "read", doc=filters["account"]):
		frappe.throw(_("اجازه خواندن این حساب را ندارید."), frappe.PermissionError)
	account = frappe.get_cached_value(
		"Account",
		filters["account"],
		["company", "account_currency", "account_type"],
		as_dict=True,
	)
	if not account or account.company != filters["company"]:
		frappe.throw(_("حساب انتخاب‌شده به این شرکت تعلق ندارد."))
	from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
		assert_ledger_account_safe,
	)

	assert_ledger_account_safe(
		filters["company"],
		filters["account"],
		party_type=filters["party_type"],
		party=filters["party"],
		currency=filters.get("currency") or account.account_currency,
		master_type=account.account_type,
		label=_("Party Account"),
	)
	expected = "Receivable" if filters["party_type"] == "Customer" else "Payable"
	if account.account_type != expected:
		frappe.throw(_("نوع حساب با نوع طرف‌حساب سازگار نیست."))
	if filters.get("currency") and filters["currency"] != account.account_currency:
		frappe.throw(_("ارز انتخاب‌شده با ارز حساب یکی نیست."))


def _tool(filters: dict):
	doc = frappe.new_doc("Payment Reconciliation")
	doc.company = filters["company"]
	doc.party_type = filters["party_type"]
	doc.party = filters["party"]
	doc.receivable_payable_account = filters["account"]
	doc.from_invoice_date = filters.get("from_date")
	doc.to_invoice_date = filters.get("to_date")
	return doc


def _rows(rows, currency):
	out = [_plain(row) for row in rows]
	if currency:
		out = [row for row in out if row.get("currency") == currency]
	return out


def _plain(row) -> dict:
	data = row.as_dict() if hasattr(row, "as_dict") else dict(row)
	data.pop("name", None)
	data.pop("parent", None)
	data.pop("parenttype", None)
	data.pop("parentfield", None)
	data.pop("doctype", None)
	return data


def _lock_allocation_documents(allocations) -> None:
	"""Lock every voucher/invoice row the reconciliation will update, sorted."""
	lockable = ("Payment Entry", "Journal Entry", "Sales Invoice", "Purchase Invoice")
	pairs = set()
	for row in allocations or []:
		for type_field, no_field in (
			("reference_type", "reference_name"),
			("invoice_type", "invoice_number"),
		):
			doctype = row.get(type_field) if isinstance(row, dict) else getattr(row, type_field, None)
			name = row.get(no_field) if isinstance(row, dict) else getattr(row, no_field, None)
			if doctype in lockable and name:
				pairs.add((doctype, name))
	for doctype, name in sorted(pairs):
		frappe.db.sql(f"select name from `tab{doctype}` where name=%s for update", name)


def _lock_account(account: str) -> None:
	frappe.db.sql("select name from `tabAccount` where name=%s for update", account)
