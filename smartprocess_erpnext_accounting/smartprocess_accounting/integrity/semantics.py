"""Stored ledger semantics shared by guards and the read-only health checker.

A Payment Ledger Entry stores the account_type that existed when it was
created. ``Receivable`` rows use debit-credit; ``Payable`` rows use
credit-debit. Never interpret a stored PLE row with the current Account master
type: a historical or concurrent type change would invert its meaning.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import frappe
from frappe.model.meta import get_field_precision
from frappe.utils import cint

GL = "GL Entry"
PLE = "Payment Ledger Entry"
APLE = "Advance Payment Ledger Entry"
RECEIVABLE = "Receivable"
PAYABLE = "Payable"
LEDGER_TYPES = (RECEIVABLE, PAYABLE)
PERIOD_CLOSING_VOUCHER = "Period Closing Voucher"
ACCOUNTS_SETTINGS = "Accounts Settings"


def canonical_sign(account_type: str | None) -> Decimal | None:
	if account_type == RECEIVABLE:
		return Decimal("1")
	if account_type == PAYABLE:
		return Decimal("-1")
	return None


def decimal_value(value) -> Decimal:
	try:
		return Decimal(str(value or 0))
	except (InvalidOperation, ValueError):
		return Decimal("0")


def canonical_ple_amount(account_type: str | None, amount) -> Decimal | None:
	sign = canonical_sign(account_type)
	if sign is None:
		return None
	return decimal_value(amount) * sign


def canonical_gl_amount(debit, credit) -> Decimal:
	return decimal_value(debit) - decimal_value(credit)


def company_currency(company: str) -> str:
	return frappe.get_cached_value("Company", company, "default_currency")


def company_precision(company: str) -> int:
	currency = company_currency(company)
	return currency_precision(currency)


def currency_precision(currency: str | None) -> int:
	field = frappe.get_meta(GL).get_field("debit")
	return get_field_precision(field, currency=currency)


def account_currency_precision(currency: str | None) -> int:
	field = frappe.get_meta(GL).get_field("debit_in_account_currency")
	return get_field_precision(field, currency=currency)


def quantize(value, places: int) -> Decimal:
	unit = Decimal("1").scaleb(-int(places or 0))
	return decimal_value(value).quantize(unit, rounding=ROUND_HALF_UP)


def is_immutable_ledger_enabled() -> bool:
	return bool(cint(frappe.db.get_single_value(ACCOUNTS_SETTINGS, "enable_immutable_ledger")))


def voucher_docstatus(voucher_type: str | None, voucher_no: str | None, cache: dict | None = None):
	key = (voucher_type, voucher_no)
	if cache is not None and key in cache:
		return cache[key]
	status = None
	if voucher_type and voucher_no and frappe.db.exists("DocType", voucher_type):
		try:
			status = frappe.db.get_value(voucher_type, voucher_no, "docstatus")
			if status is not None:
				status = cint(status)
		except Exception:
			status = None
	if cache is not None:
		cache[key] = status
	return status


def voucher_docstatus_map(pairs, cache: dict | None = None) -> dict:
	"""Resolve docstatus for many (doctype, name) pairs in batched queries."""
	result = {} if cache is None else cache
	pending: dict[str, set[str]] = {}
	for voucher_type, voucher_no in pairs:
		if not voucher_type or not voucher_no:
			continue
		key = (voucher_type, voucher_no)
		if key in result:
			continue
		result.setdefault(key, None)
		pending.setdefault(voucher_type, set()).add(voucher_no)
	for voucher_type, names in pending.items():
		if not frappe.db.exists("DocType", voucher_type):
			continue
		table = frappe.qb.DocType(voucher_type)
		for chunk in _chunks(sorted(names)):
			try:
				rows = (
					frappe.qb.from_(table)
					.select(table.name, table.docstatus)
					.where(table.name.isin(chunk))
					.run(as_dict=True)
				)
			except Exception:
				continue
			for row in rows:
				result[(voucher_type, row.name)] = cint(row.docstatus)
	return result


def voucher_exists_map(pairs) -> dict:
	result = {}
	pending: dict[str, set[str]] = {}
	for voucher_type, voucher_no in pairs:
		key = (voucher_type, voucher_no)
		if not voucher_type or not voucher_no:
			result[key] = False
			continue
		if key in result:
			continue
		result[key] = False
		pending.setdefault(voucher_type, set()).add(voucher_no)
	for voucher_type, names in pending.items():
		if not frappe.db.exists("DocType", voucher_type):
			continue
		table = frappe.qb.DocType(voucher_type)
		for chunk in _chunks(sorted(names)):
			try:
				rows = frappe.qb.from_(table).select(table.name).where(table.name.isin(chunk)).run()
			except Exception:
				continue
			for (name,) in rows:
				result[(voucher_type, name)] = True
	return result


def voucher_company(voucher_type: str | None, voucher_no: str | None, cache: dict | None = None):
	key = (voucher_type, voucher_no)
	if cache is not None and key in cache:
		return cache[key]
	company = None
	if voucher_type and voucher_no and frappe.db.exists("DocType", voucher_type):
		meta = frappe.get_meta(voucher_type)
		if meta.has_field("company"):
			company = frappe.db.get_value(voucher_type, voucher_no, "company")
	if cache is not None:
		cache[key] = company
	return company


def _chunks(items, size: int = 500):
	for index in range(0, len(items), size):
		yield items[index : index + size]


def bilingual(english: str, persian: str) -> str:
	return f"{persian} ({english})"
