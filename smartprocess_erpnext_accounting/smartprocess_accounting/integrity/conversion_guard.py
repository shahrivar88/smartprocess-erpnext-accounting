"""Safety checks for currency conversion and ledger consumers.

Stored Payment Ledger rows are interpreted with the account_type and currency
saved on each row. An account whose historical PLE rows disagree with its
current Account master (or contain more than one stored type) is unsafe for
conversion and is blocked with an explicit explanation; nothing is rewritten.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

import frappe

from .semantics import (
	LEDGER_TYPES,
	PLE,
	account_currency_precision,
	canonical_ple_amount,
	currency_precision,
	decimal_value,
	is_immutable_ledger_enabled,
	quantize,
	voucher_docstatus_map,
)


def account_type_consistency_issues(company: str, account: str, master_type: str | None = None) -> list[dict]:
	rows = frappe.db.sql(
		f"select account_type, account_currency, delinked, count(*) as row_count "
		f"from `tab{PLE}` where company = %s and account = %s "
		"group by account_type, account_currency, delinked",
		(company, account),
		as_dict=True,
	)
	if not rows:
		return []
	master = frappe.db.get_value(
		"Account", account, ["company", "account_type", "account_currency"], as_dict=True
	)
	if not master:
		return [
			{
				"code": "historical_account_missing",
				"company": company,
				"account": account,
				"row_count": sum(int(row.row_count) for row in rows),
				"message": "Payment Ledger Entry references a missing Account master.",
			}
		]
	effective_master_type = master_type if master_type is not None else master.account_type
	company_currency = frappe.get_cached_value("Company", company, "default_currency")
	effective_master_currency = master.account_currency or company_currency
	stored_types = sorted({row.account_type or "" for row in rows})
	stored_currencies = sorted({row.account_currency or "" for row in rows})
	issues = []
	if (
		len(stored_types) != 1
		or stored_types[0] not in LEDGER_TYPES
		or stored_types[0] != effective_master_type
	):
		issues.append(
			{
				"code": "historical_account_type_inconsistency",
				"company": company,
				"account": account,
				"stored_account_types": stored_types,
				"master_account_type": effective_master_type,
				"row_count": sum(int(row.row_count) for row in rows),
				"message": (
					"Historical Payment Ledger entries use account type(s) "
					f"{', '.join(stored_types)} while the Account master is {effective_master_type or 'blank'}."
				),
			}
		)
	if len(stored_currencies) != 1 or stored_currencies[0] != effective_master_currency:
		issues.append(
			{
				"code": "historical_account_currency_inconsistency",
				"company": company,
				"account": account,
				"stored_account_currencies": stored_currencies,
				"master_account_currency": effective_master_currency,
				"row_count": sum(int(row.row_count) for row in rows),
				"message": (
					"Historical Payment Ledger entries use currency(ies) "
					f"{', '.join(stored_currencies)} while the Account master is {effective_master_currency or 'blank'}."
				),
			}
		)
	if master.company != company:
		issues.append(
			{
				"code": "historical_account_company_mismatch",
				"company": company,
				"account": account,
				"account_company": master.company,
				"message": "Payment Ledger entries reference an Account from another Company.",
			}
		)
	return issues


def cancelled_ple_issues(
	company: str,
	account: str,
	*,
	party_type: str | None = None,
	party: str | None = None,
	currency: str | None = None,
) -> list[dict]:
	params: list = [company, account]
	filters = ["company = %s", "account = %s", "delinked = 0"]
	if party_type:
		filters.append("party_type = %s")
		params.append(party_type)
	if party:
		filters.append("party = %s")
		params.append(party)
	if currency:
		filters.append("account_currency = %s")
		params.append(currency)
	rows = frappe.db.sql(
		f"select name, company, voucher_type, voucher_no, account, account_type, party_type, party, "
		f"account_currency, amount, amount_in_account_currency from `tab{PLE}` where "
		+ " and ".join(filters),
		tuple(params),
		as_dict=True,
	)
	if not rows:
		return []
	statuses = voucher_docstatus_map(
		[(row.voucher_type, row.voucher_no) for row in rows]
	)
	cancelled = [
		row
		for row in rows
		if row.voucher_type
		and row.voucher_no
		and statuses.get((row.voucher_type, row.voucher_no)) == 2
	]
	if not cancelled:
		return []
	def group_key(row):
		return (
			row.voucher_type or "",
			row.voucher_no or "",
			row.company,
			row.account,
			row.party_type or "",
			row.party or "",
			row.account_currency or "",
		)

	if not is_immutable_ledger_enabled():
		grouped = defaultdict(list)
		for row in cancelled:
			grouped[group_key(row)].append(row)
		return [
			{
				"code": "active_ple_on_cancelled_voucher",
				"voucher_type": key[0],
				"voucher_no": key[1],
				"company": key[2],
				"account": key[3],
				"party_type": key[4] or None,
				"party": key[5] or None,
				"account_currency": key[6] or None,
				"ple_rows": len(rows),
				"message": "Active Payment Ledger Entry rows remain linked to a cancelled voucher.",
			}
			for key, rows in grouped.items()
		]
	grouped = defaultdict(list)
	for row in cancelled:
		grouped[group_key(row)].append(row)
	issues = []
	for key, rows in grouped.items():
		types = {row.account_type for row in rows}
		total = sum((canonical_ple_amount(row.account_type, row.amount) or Decimal("0") for row in rows), Decimal("0"))
		account_total = sum(
			(canonical_ple_amount(row.account_type, row.amount_in_account_currency) or Decimal("0") for row in rows),
			Decimal("0"),
		)
		company_currency = frappe.get_cached_value("Company", key[2], "default_currency")
		places = currency_precision(company_currency)
		account_places = account_currency_precision(key[6] or company_currency)
		if (
			len(types) != 1
			or not types.issubset(set(LEDGER_TYPES))
			or quantize(total, places) != 0
			or quantize(account_total, account_places) != 0
		):
			issues.append(
				{
					"code": "active_ple_on_cancelled_voucher",
					"voucher_type": key[0],
					"voucher_no": key[1],
					"company": key[2],
					"account": key[3],
					"party_type": key[4] or None,
					"party": key[5] or None,
					"account_currency": key[6] or None,
					"ple_rows": len(rows),
					"stored_account_types": sorted(str(value) for value in types),
					"message": "Cancelled voucher has an unmatched active reversal Payment Ledger Entry.",
				}
			)
	return issues


def assert_ledger_account_safe(
	company: str,
	account: str,
	*,
	party_type: str | None = None,
	party: str | None = None,
	currency: str | None = None,
	master_type: str | None = None,
	label: str = "Account",
	check_cancelled: bool = True,
) -> None:
	issues = account_type_consistency_issues(company, account, master_type=master_type)
	if check_cancelled:
		issues.extend(
			cancelled_ple_issues(
				company,
				account,
				party_type=party_type,
				party=party,
				currency=currency,
			)
		)
	if not issues:
		return
	details = "; ".join(
		f"{issue.get('code', 'integrity_issue')}: {issue.get('message', '')}".strip(": ")
		for issue in issues
	)
	message = (
		f"{label} «{account}» در شرکت «{company}» برای تبدیل/استفاده از دفتر ناامن است: {details}. "
		"هیچ مبلغ، نرخ، نوع حساب یا رکورد تاریخی به‌طور خودکار تغییر داده نشد؛ ابتدا گزارش سلامت حسابداری را بررسی کنید.\n"
		f"{label} {account} in Company {company} is unsafe for ledger use/conversion: {details}. "
		"No amount, rate, account type or historical ledger record was rewritten; review the accounting health check first."
	)
	frappe.throw(message, frappe.ValidationError, title="SmartProcess Accounting Integrity")


def assert_effective_exchange_rate(
	base_amount,
	share,
	company_places: int,
	*,
	label: str = "Conversion",
) -> None:
	amount = decimal_value(getattr(share, "amount", None))
	rate = decimal_value(getattr(share, "rate", None))
	base = decimal_value(base_amount)
	if amount <= 0 or rate <= 0:
		frappe.throw(
			f"{label}: نرخ ارز مؤثر یا مبلغ مقصد معتبر نیست. "
			f"{label}: effective exchange rate or target amount is not valid.",
			frappe.ValidationError,
		)
	unit = Decimal("1").scaleb(-int(company_places or 0))
	posted = (amount * rate).quantize(unit, rounding=ROUND_HALF_UP)
	if posted != base:
		frappe.throw(
			f"{label}: نرخ ارز مؤثر با مبلغ پایه ({base}) سازگار نیست؛ مبلغ یا نرخ به‌طور خودکار تغییر نمی‌کند. "
			f"{label}: effective exchange rate does not reproduce the base amount ({base}); amounts and rates are never silently rewritten.",
			frappe.ValidationError,
		)
