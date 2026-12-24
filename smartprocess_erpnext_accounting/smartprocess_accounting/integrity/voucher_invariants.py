"""Incremental, voucher-scoped accounting consistency checks.

Checks are deliberately scoped to the vouchers written by the current
transaction so unrelated historical discrepancies never block a valid posting.
Stored PLE account_type semantics are always used for normalization.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import cint

from .semantics import (
	GL,
	LEDGER_TYPES,
	PERIOD_CLOSING_VOUCHER,
	PLE,
	account_currency_precision,
	canonical_gl_amount,
	canonical_ple_amount,
	company_currency,
	currency_precision,
	decimal_value,
	is_immutable_ledger_enabled,
	quantize,
	voucher_docstatus,
	voucher_exists_map,
)

GL_FIELDS = (
	"name",
	"company",
	"account",
	"party_type",
	"party",
	"account_currency",
	"debit",
	"credit",
	"debit_in_account_currency",
	"credit_in_account_currency",
	"against_voucher_type",
	"against_voucher",
)
PLE_FIELDS = (
	"name",
	"company",
	"account",
	"account_type",
	"party_type",
	"party",
	"account_currency",
	"amount",
	"amount_in_account_currency",
	"against_voucher_type",
	"against_voucher_no",
	"remarks",
)
GROUP_FIELDS = ("company", "account", "party_type", "party", "account_currency")


def check_voucher(voucher_type: str, voucher_no: str, *, status_cache: dict | None = None) -> list[dict]:
	pairs = [(voucher_type, voucher_no)]
	exists = voucher_exists_map(pairs)
	status = voucher_docstatus(voucher_type, voucher_no, status_cache)
	gl_rows = _active_rows(GL, voucher_type, voucher_no, GL_FIELDS)
	ple_rows = _active_rows(PLE, voucher_type, voucher_no, PLE_FIELDS)
	if not exists.get((voucher_type, voucher_no)):
		if gl_rows or ple_rows:
			return [
				{
					"code": "orphan_ledger_reference",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"gl_rows": len(gl_rows),
					"ple_rows": len(ple_rows),
				}
			]
		return []
	account_map = _account_map(
		{row.account for row in gl_rows} | {row.account for row in ple_rows}
	)
	issues = []
	issues.extend(_gl_balance_issues(voucher_type, voucher_no, gl_rows))
	if voucher_type != PERIOD_CLOSING_VOUCHER:
		issues.extend(_ple_type_issues(voucher_type, voucher_no, ple_rows, account_map))
		if cint(status) == 2:
			issues.extend(_cancelled_voucher_issues(voucher_type, voucher_no, gl_rows, ple_rows))
		issues.extend(_gl_ple_mismatch_issues(voucher_type, voucher_no, gl_rows, ple_rows, account_map))
		issues.extend(_orphan_reference_issues(voucher_type, voucher_no, gl_rows, ple_rows))
	return issues


def check_amendment(voucher_type: str, voucher_no: str) -> list[dict]:
	issues = []
	meta = frappe.get_meta(voucher_type)
	if not meta.has_field("amended_from"):
		return issues
	seen = set()
	current = voucher_no
	for _depth in range(100):
		row = frappe.db.get_value(
			voucher_type,
			current,
			["name", "docstatus", "amended_from", "company"],
			as_dict=True,
		) if frappe.get_meta(voucher_type).has_field("company") else frappe.db.get_value(
			voucher_type, current, ["name", "docstatus", "amended_from"], as_dict=True
		)
		if not row:
			break
		source = row.get("amended_from")
		if not source:
			break
		key = (voucher_type, current, source)
		if key in seen:
			issues.append(
				{
					"code": "amendment_cycle",
					"voucher_type": voucher_type,
					"voucher_no": current,
					"amended_from": source,
				}
			)
			break
		seen.add(key)
		source_row = frappe.db.get_value(
			voucher_type,
			source,
			["name", "docstatus", "amended_from", "company"],
			as_dict=True,
		) if frappe.get_meta(voucher_type).has_field("company") else frappe.db.get_value(
			voucher_type, source, ["name", "docstatus", "amended_from"], as_dict=True
		)
		if not source_row:
			issues.append(
				{
					"code": "amendment_source_missing",
					"voucher_type": voucher_type,
					"voucher_no": current,
					"amended_from": source,
				}
			)
			break
		if cint(source_row.docstatus) != 2:
			issues.append(
				{
					"code": "amendment_source_not_cancelled",
					"voucher_type": voucher_type,
					"voucher_no": current,
					"amended_from": source,
					"source_docstatus": cint(source_row.docstatus),
				}
			)
		if row.get("company") and source_row.get("company") and row.company != source_row.company:
			issues.append(
				{
					"code": "amendment_company_mismatch",
					"voucher_type": voucher_type,
					"voucher_no": current,
					"amended_from": source,
					"company": row.company,
					"source_company": source_row.company,
				}
			)
		if source == current:
			issues.append(
				{
					"code": "amendment_self_reference",
					"voucher_type": voucher_type,
					"voucher_no": current,
					"amended_from": source,
				}
			)
			break
		current = source
	return issues


def _active_rows(table: str, voucher_type: str, voucher_no: str, fields: tuple[str, ...]):
	filters = {"voucher_type": voucher_type, "voucher_no": voucher_no}
	filters["is_cancelled" if table == GL else "delinked"] = 0
	return frappe.get_all(
		table,
		filters=filters,
		fields=list(fields),
		order_by="creation, name",
		limit_page_length=0,
	)


def _account_map(accounts):
	accounts = sorted({account for account in accounts if account})
	if not accounts:
		return {}
	rows = frappe.get_all(
		"Account",
		filters={"name": ["in", accounts]},
		fields=["name", "company", "account_type", "account_currency"],
		limit_page_length=0,
	)
	return {row.name: row for row in rows}


def _group_key(row):
	return (
		row.get("company") or "",
		row.get("account") or "",
		row.get("party_type") or "",
		row.get("party") or "",
		row.get("account_currency") or "",
	)


def _gl_balance_issues(voucher_type, voucher_no, gl_rows):
	if not gl_rows:
		return []
	totals = defaultdict(lambda: [Decimal("0"), Decimal("0")])
	for row in gl_rows:
		key = row.company
		totals[key][0] += decimal_value(row.debit)
		totals[key][1] += decimal_value(row.credit)
	issues = []
	for company, (debit, credit) in totals.items():
		places = currency_precision(company_currency(company))
		if quantize(debit, places) != quantize(credit, places):
			issues.append(
				{
					"code": "gl_unbalanced",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"company": company,
					"debit": float(debit),
					"credit": float(credit),
				}
			)
	return issues


def _ple_type_issues(voucher_type, voucher_no, ple_rows, account_map):
	issues = []
	for row in ple_rows:
		master = account_map.get(row.account)
		stored = row.get("account_type")
		if stored not in LEDGER_TYPES:
			issues.append(
				{
					"code": "invalid_stored_account_type",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"account": row.account,
					"stored_account_type": stored,
				}
			)
			continue
		if not master:
			issues.append(
				{
					"code": "ple_or_gl_account_missing",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"account": row.account,
				}
			)
			continue
		if master.company != row.company:
			issues.append(
				{
					"code": "account_company_mismatch",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"account": row.account,
					"company": row.company,
					"account_company": master.company,
				}
			)
		if master.account_type != stored:
			issues.append(
				{
					"code": "stored_account_type_mismatch",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"account": row.account,
					"stored_account_type": stored,
					"master_account_type": master.account_type,
					"party_type": row.party_type,
					"party": row.party,
				}
			)
		if master.account_currency and row.account_currency and master.account_currency != row.account_currency:
			issues.append(
				{
					"code": "stored_account_currency_mismatch",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"account": row.account,
					"stored_account_currency": row.account_currency,
					"master_account_currency": master.account_currency,
				}
			)
	return _dedupe_issues(issues)


def _cancelled_voucher_issues(voucher_type, voucher_no, gl_rows, ple_rows):
	if not ple_rows:
		return []
	issues = []
	immutable = is_immutable_ledger_enabled()
	if not immutable:
		grouped = _group_ple_rows(ple_rows)
		for key, rows in grouped.items():
			issues.append(
				{
					"code": "active_ple_on_cancelled_voucher",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"company": key[0],
					"account": key[1],
					"party_type": key[2],
					"party": key[3],
					"account_currency": key[4],
					"ple_rows": len(rows),
					"stored_account_types": sorted({row.account_type for row in rows}),
					"message": "Active Payment Ledger Entry rows remain on a cancelled voucher.",
				}
			)
		return issues
	gl_groups = _group_gl_rows(gl_rows)
	for key, rows in _group_ple_rows(ple_rows).items():
		stored_types = {row.account_type for row in rows}
		ple_sum = sum((canonical_ple_amount(row.account_type, row.amount) or Decimal("0") for row in rows), Decimal("0"))
		ple_account_sum = sum(
			(canonical_ple_amount(row.account_type, row.amount_in_account_currency) or Decimal("0") for row in rows),
			Decimal("0"),
		)
		gl_rows_for_key = gl_groups.get(key, [])
		gl_sum = sum((canonical_gl_amount(row.debit, row.credit) for row in gl_rows_for_key), Decimal("0"))
		gl_account_sum = sum(
			(
				canonical_gl_amount(row.debit_in_account_currency, row.credit_in_account_currency)
				for row in gl_rows_for_key
			),
			Decimal("0"),
		)
		account_currency = key[4] or company_currency(key[0])
		places = currency_precision(company_currency(key[0]))
		account_places = account_currency_precision(account_currency)
		legitimate = (
			len(stored_types) == 1
			and stored_types.issubset(set(LEDGER_TYPES))
			and quantize(ple_sum, places) == 0
			and quantize(ple_account_sum, account_places) == 0
			and quantize(gl_sum, places) == 0
			and quantize(gl_account_sum, account_places) == 0
		)
		if not legitimate:
			issues.append(
				{
					"code": "active_ple_on_cancelled_voucher",
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"company": key[0],
					"account": key[1],
					"party_type": key[2],
					"party": key[3],
					"account_currency": key[4],
					"ple_rows": len(rows),
					"stored_account_types": sorted(str(value) for value in stored_types),
					"message": "Cancelled voucher has an unmatched active reversal Payment Ledger Entry.",
				}
			)
	return issues


def _group_ple_rows(rows):
	grouped = defaultdict(list)
	for row in rows:
		grouped[_group_key(row)].append(row)
	return grouped


def _group_gl_rows(rows):
	grouped = defaultdict(list)
	for row in rows:
		grouped[_group_key(row)].append(row)
	return grouped


def _gl_ple_mismatch_issues(voucher_type, voucher_no, gl_rows, ple_rows, account_map):
	ple_groups = defaultdict(lambda: {"amount": Decimal("0"), "account_amount": Decimal("0"), "rows": 0})
	for row in ple_rows:
		canonical = canonical_ple_amount(row.get("account_type"), row.get("amount"))
		canonical_account = canonical_ple_amount(row.get("account_type"), row.get("amount_in_account_currency"))
		if canonical is None or canonical_account is None:
			continue
		bucket = ple_groups[_group_key(row)]
		bucket["amount"] += canonical
		bucket["account_amount"] += canonical_account
		bucket["rows"] += 1
	candidate_accounts = {row.account for row in ple_rows}
	for row in gl_rows:
		master = account_map.get(row.account)
		if master and master.account_type in LEDGER_TYPES:
			candidate_accounts.add(row.account)
	gl_groups = defaultdict(lambda: {"amount": Decimal("0"), "account_amount": Decimal("0"), "rows": 0})
	for row in gl_rows:
		if row.account not in candidate_accounts:
			continue
		bucket = gl_groups[_group_key(row)]
		bucket["amount"] += canonical_gl_amount(row.get("debit"), row.get("credit"))
		bucket["account_amount"] += canonical_gl_amount(
			row.get("debit_in_account_currency"), row.get("credit_in_account_currency")
		)
		bucket["rows"] += 1
	issues = []
	for key in sorted(set(ple_groups) | set(gl_groups)):
		ple_bucket = ple_groups.get(key, {"amount": Decimal("0"), "account_amount": Decimal("0"), "rows": 0})
		gl_bucket = gl_groups.get(key, {"amount": Decimal("0"), "account_amount": Decimal("0"), "rows": 0})
		company, account, party_type, party, account_currency = key
		company_places = currency_precision(company_currency(company))
		account_places = account_currency_precision(account_currency or company_currency(company))
		if (
			quantize(ple_bucket["amount"], company_places) == quantize(gl_bucket["amount"], company_places)
			and quantize(ple_bucket["account_amount"], account_places)
			== quantize(gl_bucket["account_amount"], account_places)
		):
			continue
		issues.append(
			{
				"code": "gl_ple_mismatch",
				"voucher_type": voucher_type,
				"voucher_no": voucher_no,
				"company": company,
				"account": account,
				"party_type": party_type,
				"party": party,
				"account_currency": account_currency,
				"gl_amount": float(gl_bucket["amount"]),
				"ple_amount": float(ple_bucket["amount"]),
				"difference": float(gl_bucket["amount"] - ple_bucket["amount"]),
				"gl_account_amount": float(gl_bucket["account_amount"]),
				"ple_account_amount": float(ple_bucket["account_amount"]),
				"gl_rows": gl_bucket["rows"],
				"ple_rows": ple_bucket["rows"],
			}
		)
	return issues


def _orphan_reference_issues(voucher_type, voucher_no, gl_rows, ple_rows):
	refs = set()
	for row in gl_rows:
		if row.get("against_voucher") or row.get("against_voucher_type"):
			refs.add((row.get("against_voucher_type"), row.get("against_voucher")))
	for row in ple_rows:
		if row.get("against_voucher_no") or row.get("against_voucher_type"):
			refs.add((row.get("against_voucher_type"), row.get("against_voucher_no")))
	refs = {(str(pair[0] or ""), str(pair[1] or "")) for pair in refs if pair[0] or pair[1]}
	refs = {pair for pair in refs if pair[0] or pair[1]}
	if not refs:
		return []
	exists = voucher_exists_map(refs)
	issues = []
	for pair in sorted(refs):
		if pair[0] and pair[1] and exists.get(pair):
			continue
		issues.append(
			{
				"code": "orphan_ledger_reference",
				"voucher_type": voucher_type,
				"voucher_no": voucher_no,
				"reference_type": pair[0] or None,
				"reference_no": pair[1] or None,
			}
		)
	return issues


def _dedupe_issues(issues):
	seen = set()
	unique = []
	for issue in issues:
		key = tuple(sorted((k, str(v)) for k, v in issue.items()))
		if key in seen:
			continue
		seen.add(key)
		unique.append(issue)
	return unique
