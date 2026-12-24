# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Page 1: one GL balance row per Company + Party Type + Party + Account currency,
or, for an account ledger, one row per Account."""

import heapq

import frappe
from frappe.utils import cint, getdate, today

from smartprocess_erpnext_accounting.smartprocess_accounting.shareholder_accounting import (
	PARTY_TYPE as SHAREHOLDER,
	show_in_explorer as show_shareholder_in_explorer,
)

from .access import (
	ACCOUNT,
	ACCOUNT_CURRENCY,
	ACCOUNT_LEDGER,
	POSTED_IN_OTHER_CURRENCY,
	GLScope,
	assert_readable,
	assert_report_access,
	configured_party_types,
	party_type_label,
	readable_party_types,
)
from .args import key, text
from .gl_period import Period, balance_columns, balance_values, exact, hide_zero_having
from .labels import ACCOUNT_LEDGER_CHOICES, ALL_LEDGERS_LABEL
from .period_ranges import get_current_fiscal_year_to_date

PAGE_LENGTH = 100
MAX_PAGE_LENGTH = 500
# Sortable columns → SQL over the grouped balances; the sort key never reaches SQL itself.
OVERVIEW_SORT = {
	"party": "party_name",
	"currency": "currency",
	"period_debit_base": "period_debit_base",
	"period_credit_base": "period_credit_base",
	"closing_base": "(opening_base + period_debit_base - period_credit_base)",
	"period_debit": "period_debit",
	"period_credit": "period_credit",
	"closing": "(opening + period_debit - period_credit)",
}
TIE_BREAK = "party_name, entity, currency"
AMOUNT_SORT = ("period_debit_base", "period_credit_base", "closing_base", "period_debit", "period_credit", "closing")


@frappe.whitelist(methods=["POST"])
def get_report_defaults(company, as_of=None):
	"""Fiscal year start of `company` for the date `as_of` (the user's today), the
	ledger kinds the user may open and the account currencies of the company."""
	assert_readable("Company", company)
	as_of = getdate(as_of or today())
	try:
		from_date, to_date = get_current_fiscal_year_to_date(company, as_of)
		warning = None
	except frappe.ValidationError as error:
		frappe.clear_last_message()
		from_date, to_date, warning = None, as_of, str(error)
	currencies = frappe.get_all(
		"Account",
		filters={"company": company, "is_group": 0, "account_currency": ["is", "set"]},
		pluck="account_currency",
		distinct=True,
		order_by="account_currency asc",
	)
	return {
		"from_date": from_date,
		"to_date": to_date,
		"warning": warning,
		"company_currency": frappe.get_cached_value("Company", company, "default_currency"),
		"currencies": currencies,
		"ledger_types": ledger_types(),
	}


def explorer_party_types():
	"""Dedicated filter options. Historical Shareholder GL stays in the all-types view."""
	names = readable_party_types()
	if show_shareholder_in_explorer():
		return names
	return [name for name in names if name != SHAREHOLDER]


def ledger_types():
	"""Select options: all allowed kinds, then each readable Party Type and account group."""
	options = [{"value": "", "label": ALL_LEDGERS_LABEL, "party_type": "", "account_type": None}]
	options += [{"value": name, "label": party_type_label(name), "party_type": name, "account_type": None} for name in explorer_party_types()]
	if frappe.has_permission("Account", "read"):
		for account_type, label in ACCOUNT_LEDGER_CHOICES:
			value = f"{ACCOUNT_LEDGER}:{account_type}" if account_type else ACCOUNT_LEDGER
			options.append({"value": value, "label": label, "party_type": ACCOUNT_LEDGER, "account_type": account_type})
	return options


@frappe.whitelist(methods=["POST"])
def get_balance_overview(
	company,
	party_type,
	from_date=None,
	to_date=None,
	party=None,
	account=None,
	currency=None,
	hide_zero=1,
	page=1,
	page_length=PAGE_LENGTH,
	account_type=None,
	sort_by=None,
	sort_order=None,
):
	assert_report_access(company, party_type, account=account, account_type=account_type)
	period = Period(from_date, to_date)
	page = max(cint(page), 1)
	page_length = min(max(cint(page_length), 1), MAX_PAGE_LENGTH)
	if not party_type:
		start = (page - 1) * page_length
		buckets = {}
		def counted_rows():
			for row in iter_combined_rows(company, period, hide_zero, party, account, currency):
				_accumulate(buckets, row)
				yield row
		rows = sort_overview_rows(counted_rows(), sort_by, sort_order, limit=start + page_length + 1)
		return overview_payload(rows[start : start + page_length], _totals(buckets), period, company, False, True, page, page_length, len(rows) > start + page_length)
	scope = GLScope(company, party_type, account=account, currency=currency, search=text(party), account_type=account_type)
	rows = overview_rows(scope, period, hide_zero, limit=page_length + 1, offset=(page - 1) * page_length, sort_by=sort_by, sort_order=sort_order)
	return overview_payload(rows[:page_length], overview_totals(scope, period, hide_zero), period, company, scope.by_account, False, page, page_length, len(rows) > page_length)


def overview_payload(rows, totals, period, company, by_account, mixed, page, page_length, has_more):
	return {
		"rows": rows,
		"has_more": has_more,
		"page": page,
		"page_length": page_length,
		"totals": totals,
		"company_currency": frappe.get_cached_value("Company", company, "default_currency"),
		"by_account": by_account,
		"mixed": mixed,
		**period.as_dict(),
	}


def overview_order(sort_by=None, sort_order=None):
	"""ORDER BY from the allowlist; unknown keys keep the default name order."""
	column = OVERVIEW_SORT.get(key(sort_by))
	if not column:
		return f"order by {TIE_BREAK}"
	direction = "desc" if sort_order == "desc" else "asc"
	return f"order by {column} {direction}, {TIE_BREAK}"


def overview_rows(scope, period, hide_zero, limit=None, offset=0, sort_by=None, sort_order=None):
	tail = overview_order(sort_by, sort_order)
	params = dict(period.params)
	if limit:
		tail += " limit %(limit)s offset %(offset)s"
		params.update(limit=limit, offset=offset)
	data = frappe.db.sql(f"select * from ({grouped_sql(scope, period, hide_zero)}) balances {tail}", {**scope.params, **params}, as_dict=True)
	return [
		{
			"party": None if scope.by_account else row.entity,
			"account": row.entity if scope.by_account else None,
			"party_name": row.party_name or row.entity,
			"currency": row.currency,
			"other_currency_rows": cint(row.other_currency_rows),
			"account_kind": row.get("account_kind"),
			**balance_values(row),
		}
		for row in data
	]


def overview_totals(scope, period, hide_zero):
	sums = ", ".join(
		f"sum({column}) as {column}"
		for suffix in ("", "_base")
		for column in (f"opening{suffix}", f"period_debit{suffix}", f"period_credit{suffix}")
	)
	data = frappe.db.sql(
		f"select currency, count(*) as row_count, {sums} from ({grouped_sql(scope, period, hide_zero)}) balances group by currency order by currency",
		{**scope.params, **period.params},
		as_dict=True,
	)
	return [{"currency": row.currency, "row_count": row.row_count, **balance_values(row)} for row in data]


def grouped_sql(scope, period, hide_zero):
	"""One row per Party + Account currency: every same-currency account of the party
	adds into it. An account ledger has one row per Account (one currency each).
	GL rows posted in another currency are counted, never split off or dropped."""
	having = hide_zero_having() if cint(hide_zero) else ""
	kind = f", max({ACCOUNT}.account_type) as account_kind" if scope.by_account else ", null as account_kind"
	select = (
		f"{scope.key_column} as entity, coalesce(max({scope.name_column}), {scope.key_column}) as party_name, "
		f"{ACCOUNT_CURRENCY} as currency, "
		f"sum(case when {POSTED_IN_OTHER_CURRENCY} then 1 else 0 end) as other_currency_rows{kind}, {balance_columns()}"
	)
	return scope.sql(select, period.until, f"group by {scope.key_column}, {ACCOUNT_CURRENCY}{having}")


def combined_rows(company, period, hide_zero, party=None, account=None, currency=None, limit=None):
	rows = []
	for row in iter_combined_rows(company, period, hide_zero, party, account, currency):
		rows.append(row)
		if limit is not None and len(rows) > limit:
			break
	return rows


def iter_combined_rows(company, period, hide_zero, party=None, account=None, currency=None):
	"""Bound intermediate memory while preserving cross-type sort and exact totals."""
	search = text(party)
	types = list(readable_party_types())
	if frappe.has_permission("Account", "read"):
		types.append(ACCOUNT_LEDGER)
	for name in types:
		by_account = name == ACCOUNT_LEDGER
		scope = GLScope(company, name, account=account, currency=currency, search=search,
			exclude_party_types=configured_party_types() if by_account else None)
		offset = 0
		while True:
			rows = overview_rows(scope, period, hide_zero, limit=2000, offset=offset)
			yield from annotate_rows(rows, name, by_account)
			if len(rows) < 2000:
				break
			offset += len(rows)


def annotate_rows(rows, party_type, by_account):
	label = account_kind_label if by_account else lambda _kind: party_type_label(party_type)
	for row in rows:
		row["party_type"] = party_type
		row["by_account"] = by_account
		row["ledger_label"] = label(row.get("account_kind"))
		row["ledger_kind"] = row["ledger_label"]
	return rows


def account_kind_label(account_type):
	return next((choice_label for choice, choice_label in ACCOUNT_LEDGER_CHOICES if choice == account_type), "حساب دفتر کل")


def sort_overview_rows(rows, sort_by=None, sort_order=None, limit=None):
	reverse = sort_order == "desc"

	def key(row):
		if sort_by in AMOUNT_SORT:
			primary = exact(row.get(sort_by))
		elif sort_by == "currency":
			primary = row.get("currency") or ""
		elif sort_by == "ledger_kind":
			primary = row.get("ledger_label") or ""
		else:
			primary = (row.get("party_name") or "").casefold()
		return (primary, row.get("ledger_label") or "", (row.get("party_name") or "").casefold(), row.get("party") or row.get("account") or "", row.get("currency") or "")

	if limit is not None:
		return (heapq.nlargest if reverse else heapq.nsmallest)(limit, rows, key=key)
	return sorted(rows, key=key, reverse=reverse)


def combined_totals(rows):
	buckets = {}
	for row in rows:
		_accumulate(buckets, row)
	return _totals(buckets)


def _accumulate(buckets, row):
	bucket = buckets.setdefault(row["currency"], {"row_count": 0})
	bucket["row_count"] += 1
	for field in ("opening", "period_debit", "period_credit", "opening_base", "period_debit_base", "period_credit_base"):
		bucket[field] = exact(bucket.get(field)) + exact(row.get(field))


def _totals(buckets):
	return [{"currency": currency, "row_count": bucket["row_count"], **balance_values(bucket)} for currency, bucket in sorted(buckets.items())]
