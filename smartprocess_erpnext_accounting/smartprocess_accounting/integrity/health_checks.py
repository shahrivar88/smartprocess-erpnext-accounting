"""Read-only detector queries for the accounting health check."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import cint

from .semantics import (
	APLE,
	GL,
	LEDGER_TYPES,
	PLE,
	PERIOD_CLOSING_VOUCHER,
	account_currency_precision,
	canonical_ple_amount,
	company_currency,
	currency_precision,
	decimal_value,
	is_immutable_ledger_enabled,
	quantize,
	voucher_docstatus_map,
	voucher_exists_map,
)

LINK = "SmartProcess Native Posting Link"
POSTING = "SmartProcess Accounting Posting"
AMENDMENT_DOCTYPES = (
	"Sales Invoice",
	"Purchase Invoice",
	"Payment Entry",
	"Journal Entry",
	"SmartProcess Accounting Document",
	"SmartProcess Receipt Conversion",
)


def _marks(companies) -> str:
	return ", ".join(["%s"] * len(companies))


def active_ple_on_cancelled_vouchers(companies) -> list[dict]:
	if not companies:
		return []
	rows = frappe.db.sql(
		f"select name, company, voucher_type, voucher_no, account, account_type, party_type, party, "
		f"account_currency, amount, amount_in_account_currency from `tab{PLE}` "
		f"where delinked = 0 and company in ({_marks(companies)})",
		tuple(companies),
		as_dict=True,
	)
	if not rows:
		return []
	statuses = voucher_docstatus_map([(row.voucher_type, row.voucher_no) for row in rows])
	immutable = is_immutable_ledger_enabled()
	by_voucher = defaultdict(list)
	for row in rows:
		if statuses.get((row.voucher_type, row.voucher_no)) == 2:
			by_voucher[(row.voucher_type, row.voucher_no)].append(row)
	issues = []
	for (voucher_type, voucher_no), voucher_rows in sorted(by_voucher.items()):
		grouped = defaultdict(list)
		for row in voucher_rows:
			grouped[(row.company, row.account, row.party_type or "", row.party or "", row.account_currency or "")].append(row)
		for key, group_rows in grouped.items():
			if not immutable:
				issues.append(_cancelled_issue(voucher_type, voucher_no, key, group_rows))
				continue
			types = {row.account_type for row in group_rows}
			total = sum((canonical_ple_amount(row.account_type, row.amount) or Decimal("0") for row in group_rows), Decimal("0"))
			account_total = sum(
				(canonical_ple_amount(row.account_type, row.amount_in_account_currency) or Decimal("0") for row in group_rows),
				Decimal("0"),
			)
			places = currency_precision(company_currency(key[0]))
			account_places = account_currency_precision(key[4] or company_currency(key[0]))
			if (
				len(types) != 1
				or not types.issubset(set(LEDGER_TYPES))
				or quantize(total, places) != 0
				or quantize(account_total, account_places) != 0
			):
				issues.append(_cancelled_issue(voucher_type, voucher_no, key, group_rows))
	return issues


def _cancelled_issue(voucher_type, voucher_no, key, rows):
	return {
		"company": key[0],
		"voucher_type": voucher_type,
		"voucher_no": voucher_no,
		"account": key[1],
		"party_type": key[2],
		"party": key[3],
		"account_currency": key[4],
		"ple_rows": len(rows),
		"stored_account_types": sorted({str(row.account_type or "") for row in rows}),
		"sample_names": [row.name for row in rows[:20]],
		"message": "Active Payment Ledger Entry rows remain linked to a cancelled voucher.",
	}


def gl_ple_mismatches(companies) -> list[dict]:
	if not companies:
		return []
	ple_rows = frappe.db.sql(
		"select voucher_type, voucher_no, company, account, "
		"ifnull(party_type, '') as party_type, ifnull(party, '') as party, "
		"ifnull(account_currency, '') as account_currency, "
		"sum(case when account_type = 'Receivable' then amount "
		"when account_type = 'Payable' then -amount else 0 end) as ple_amount, "
		"sum(case when account_type = 'Receivable' then amount_in_account_currency "
		"when account_type = 'Payable' then -amount_in_account_currency else 0 end) as ple_account_amount, "
		"count(*) as ple_rows "
		f"from `tab{PLE}` where delinked = 0 and voucher_type != %s and company in ({_marks(companies)}) "
		"group by voucher_type, voucher_no, company, account, party_type, party, account_currency",
		(PERIOD_CLOSING_VOUCHER, *companies),
		as_dict=True,
	)
	gl_rows = frappe.db.sql(
		"select g.voucher_type, g.voucher_no, g.company, g.account, "
		"ifnull(g.party_type, '') as party_type, ifnull(g.party, '') as party, "
		"ifnull(g.account_currency, '') as account_currency, "
		"sum(g.debit - g.credit) as gl_amount, "
		"sum(g.debit_in_account_currency - g.credit_in_account_currency) as gl_account_amount, "
		"count(*) as gl_rows "
		f"from `tab{GL}` g where g.is_cancelled = 0 and g.voucher_type != %s "
		f"and g.company in ({_marks(companies)}) and ("
		f"exists (select 1 from `tab{PLE}` ple where ple.company = g.company and ple.account = g.account) or "
		"exists (select 1 from `tabAccount` a where a.name = g.account and a.company = g.company "
		"and a.account_type in ('Receivable', 'Payable'))) "
		"group by g.voucher_type, g.voucher_no, g.company, g.account, g.party_type, g.party, g.account_currency",
		(PERIOD_CLOSING_VOUCHER, *companies),
		as_dict=True,
	)
	ple_map = {_voucher_key(row): row for row in ple_rows}
	gl_map = {_voucher_key(row): row for row in gl_rows}
	grouped = defaultdict(list)
	for key in sorted(set(ple_map) | set(gl_map)):
		ple = ple_map.get(key)
		gl = gl_map.get(key)
		company = key[2]
		places = currency_precision(company_currency(company))
		account_places = account_currency_precision(key[6] or company_currency(company))
		ple_amount = decimal_value(ple.ple_amount if ple else 0)
		gl_amount = decimal_value(gl.gl_amount if gl else 0)
		ple_account = decimal_value(ple.ple_account_amount if ple else 0)
		gl_account = decimal_value(gl.gl_account_amount if gl else 0)
		if (
			quantize(ple_amount, places) == quantize(gl_amount, places)
			and quantize(ple_account, account_places) == quantize(gl_account, account_places)
		):
			continue
		row = {
			"voucher_type": key[0],
			"voucher_no": key[1],
			"gl_amount": float(gl_amount),
			"ple_amount": float(ple_amount),
			"difference": float(gl_amount - ple_amount),
			"gl_account_amount": float(gl_account),
			"ple_account_amount": float(ple_account),
			"gl_rows": int(gl.gl_rows if gl else 0),
			"ple_rows": int(ple.ple_rows if ple else 0),
		}
		scope = (key[2], key[4], key[5], key[3], key[6])
		grouped[scope].append(row)
	issues = []
	for scope, rows in sorted(grouped.items()):
		issues.append(
			{
				"company": scope[0],
				"party_type": scope[1],
				"party": scope[2],
				"account": scope[3],
				"account_currency": scope[4],
				"gl_amount": float(sum(decimal_value(row["gl_amount"]) for row in rows)),
				"ple_amount": float(sum(decimal_value(row["ple_amount"]) for row in rows)),
				"difference": float(sum(decimal_value(row["difference"]) for row in rows)),
				"voucher_count": len(rows),
				"vouchers": rows,
			}
		)
	return issues


def _voucher_key(row):
	return (
		row.voucher_type or "",
		row.voucher_no or "",
		row.company or "",
		row.account or "",
		row.party_type or "",
		row.party or "",
		row.account_currency or "",
	)


def historical_account_inconsistencies(companies) -> list[dict]:
	if not companies:
		return []
	ple_rows = frappe.db.sql(
		"select ple.company, ple.account, ple.account_type, ple.account_currency, "
		"sum(case when ple.delinked = 0 then 1 else 0 end) as active_rows, count(*) as row_count, "
		"a.company as account_company, a.account_type as master_type, a.account_currency as master_currency "
		f"from `tab{PLE}` ple left join `tabAccount` a on a.name = ple.account "
		f"where ple.company in ({_marks(companies)}) "
		"group by ple.company, ple.account, ple.account_type, ple.account_currency, "
		"a.company, a.account_type, a.account_currency",
		tuple(companies),
		as_dict=True,
	)
	grouped = defaultdict(list)
	for row in ple_rows:
		grouped[(row.company, row.account)].append(row)
	issues = []
	for (company, account), rows in sorted(grouped.items()):
		first = rows[0]
		if not first.account_company:
			continue
		stored_types = sorted({str(row.account_type or "") for row in rows})
		stored_currencies = sorted({str(row.account_currency or "") for row in rows})
		master_type = first.master_type or ""
		master_currency = first.master_currency or company_currency(company)
		row_count = sum(int(row.row_count) for row in rows)
		if len(stored_types) != 1 or stored_types[0] not in LEDGER_TYPES or stored_types[0] != master_type:
			issues.append(
				{
					"code": "historical_account_type_inconsistency",
					"company": company,
					"account": account,
					"stored_account_types": stored_types,
					"master_account_type": master_type,
					"row_count": row_count,
					"active_rows": sum(int(row.active_rows) for row in rows),
					"mixed_types": len(stored_types) > 1,
				}
			)
		if len(stored_currencies) != 1 or stored_currencies[0] != master_currency:
			issues.append(
				{
					"code": "historical_account_currency_inconsistency",
					"company": company,
					"account": account,
					"stored_account_currencies": stored_currencies,
					"master_account_currency": master_currency,
					"row_count": row_count,
				}
			)
		if first.account_company != company:
			issues.append(
				{
					"code": "historical_account_company_mismatch",
					"company": company,
					"account": account,
					"account_company": first.account_company,
					"row_count": row_count,
				}
			)
	gl_rows = frappe.db.sql(
		"select g.company, g.account, g.account_currency, "
		"sum(case when g.is_cancelled = 0 then 1 else 0 end) as active_rows, count(*) as row_count, "
		"a.company as account_company, a.account_currency as master_currency "
		f"from `tab{GL}` g left join `tabAccount` a on a.name = g.account "
		f"where g.company in ({_marks(companies)}) "
		"group by g.company, g.account, g.account_currency, a.company, a.account_currency",
		tuple(companies),
		as_dict=True,
	)
	gl_grouped = defaultdict(list)
	for row in gl_rows:
		gl_grouped[(row.company, row.account)].append(row)
	for (company, account), rows in sorted(gl_grouped.items()):
		first = rows[0]
		if not first.account_company:
			continue
		stored_currencies = sorted({str(row.account_currency or "") for row in rows})
		master_currency = first.master_currency or company_currency(company)
		if len(stored_currencies) != 1 or stored_currencies[0] != master_currency:
			issues.append(
				{
					"code": "historical_gl_account_currency_inconsistency",
					"company": company,
					"account": account,
					"stored_account_currencies": stored_currencies,
					"master_account_currency": master_currency,
					"row_count": sum(int(row.row_count) for row in rows),
				}
			)
		if first.account_company != company:
			issues.append(
				{
					"code": "historical_account_company_mismatch",
					"company": company,
					"account": account,
					"account_company": first.account_company,
					"table": GL,
					"row_count": sum(int(row.row_count) for row in rows),
				}
			)
	return issues


def orphan_ledger_references(companies) -> list[dict]:
	if not companies:
		return []
	issues = []
	specs = (
		(GL, "voucher_type", "voucher_no", "company"),
		(PLE, "voucher_type", "voucher_no", "company"),
		(APLE, "voucher_type", "voucher_no", "company"),
	)
	for table, type_field, no_field, company_field in specs:
		for type_col, no_col, kind in (
			(f"{type_field}", f"{no_field}", "voucher"),
			("against_voucher_type", "against_voucher_no", "against_voucher"),
		):
			if table == GL and kind == "against_voucher":
				no_col = "against_voucher"
			rows = frappe.db.sql(
				f"select {type_col} as ref_type, {no_col} as ref_no, count(*) as row_count "
				f"from `tab{table}` where {company_field} in ({_marks(companies)}) "
				f"and ((ifnull({type_col}, '') != '') or (ifnull({no_col}, '') != '')) "
				f"group by {type_col}, {no_col}",
				tuple(companies),
				as_dict=True,
			)
			exists = voucher_exists_map([(row.ref_type, row.ref_no) for row in rows])
			for row in rows:
				if not row.ref_type or not row.ref_no or exists.get((row.ref_type, row.ref_no)):
					continue
				issues.append(
					{
						"code": "orphan_ledger_reference",
						"table": table,
						"reference_kind": kind,
						"reference_type": row.ref_type,
						"reference_no": row.ref_no,
						"row_count": int(row.row_count),
						"company_scope": list(companies),
					}
				)
	for table in (GL, PLE):
		rows = frappe.db.sql(
			f"select g.company, g.account, count(*) as row_count from `tab{table}` g "
			"left join `tabAccount` a on a.name = g.account "
			f"where g.company in ({_marks(companies)}) and a.name is null "
			"group by g.company, g.account",
			tuple(companies),
			as_dict=True,
		)
		for row in rows:
			issues.append(
				{
					"code": "orphan_account_reference",
					"table": table,
					"company": row.company,
					"account": row.account,
					"row_count": int(row.row_count),
				}
			)
		party_rows = frappe.db.sql(
			f"select company, party_type, party, count(*) as row_count from `tab{table}` "
			f"where company in ({_marks(companies)}) and ifnull(party, '') != '' "
			"group by company, party_type, party",
			tuple(companies),
			as_dict=True,
		)
		party_exists = voucher_exists_map([(row.party_type, row.party) for row in party_rows])
		for row in party_rows:
			if row.party_type and party_exists.get((row.party_type, row.party)):
				continue
			issues.append(
				{
					"code": "orphan_party_reference",
					"table": table,
					"company": row.company,
					"party_type": row.party_type,
					"party": row.party,
					"row_count": int(row.row_count),
				}
			)
	return issues


def broken_amendment_chains(companies) -> list[dict]:
	if not companies:
		return []
	issues = []
	for doctype in AMENDMENT_DOCTYPES:
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if not meta.has_field("amended_from"):
			continue
		has_company = meta.has_field("company")
		company_select = "company" if has_company else "'' as company"
		company_where = f" and company in ({_marks(companies)})" if has_company else ""
		params = tuple(companies) if has_company else ()
		rows = frappe.db.sql(
			f"select name, docstatus, amended_from, {company_select} from `tab{doctype}` "
			f"where ifnull(amended_from, '') != ''{company_where}",
			params,
			as_dict=True,
		)
		if not rows:
			continue
		names = sorted({row.name for row in rows} | {row.amended_from for row in rows if row.amended_from})
		source_map = {}
		for chunk_start in range(0, len(names), 500):
			chunk = names[chunk_start : chunk_start + 500]
			for source in frappe.db.sql(
				f"select name, docstatus, amended_from, {company_select} from `tab{doctype}` where name in ({_marks(chunk)})",
				tuple(chunk),
				as_dict=True,
			):
				source_map[source.name] = source
		row_map = {row.name: row for row in rows}
		for row in rows:
			seen = set()
			current = row
			while current and current.amended_from:
				source_name = current.amended_from
				if (current.name, source_name) in seen:
					issues.append({"code": "amendment_cycle", "doctype": doctype, "name": current.name, "amended_from": source_name})
					break
				seen.add((current.name, source_name))
				source = source_map.get(source_name)
				if not source:
					issues.append({"code": "amendment_source_missing", "doctype": doctype, "name": current.name, "amended_from": source_name})
					break
				if cint(source.docstatus) != 2:
					issues.append(
						{
							"code": "amendment_source_not_cancelled",
							"doctype": doctype,
							"name": current.name,
							"amended_from": source_name,
							"source_docstatus": cint(source.docstatus),
						}
					)
				if current.name == source_name:
					issues.append({"code": "amendment_self_reference", "doctype": doctype, "name": current.name, "amended_from": source_name})
					break
				if has_company:
					current_row = row_map.get(current.name) or source
					current_company = current_row.get("company")
					source_company = source.get("company")
					if current_company and source_company and current_company != source_company:
						issues.append(
							{
								"code": "amendment_company_mismatch",
								"doctype": doctype,
								"name": current.name,
								"amended_from": source_name,
								"company": current_company,
								"source_company": source_company,
							}
						)
				current = row_map.get(source_name) or source
		active_by_source = defaultdict(list)
		for row in rows:
			if cint(row.docstatus) in (0, 1):
				active_by_source[row.amended_from].append((row.name, cint(row.docstatus)))
		for source_name, replacements in active_by_source.items():
			if len(replacements) > 1:
				issues.append(
					{
						"code": "duplicate_active_amendments",
						"doctype": doctype,
						"amended_from": source_name,
						"replacements": replacements,
					}
				)
	return issues


def duplicate_postings_and_links(companies) -> tuple[list[dict], list[dict]]:
	if not companies:
		return [], []
	duplicate_issues = []
	link_issues = []
	links = frappe.db.sql(
		"select name, source_doctype, source_name, source_row, source_side, link_role, "
		"native_doctype, native_name, native_detail_no, company "
		f"from `tab{LINK}` where company in ({_marks(companies)}) or ifnull(company, '') = ''",
		tuple(companies),
		as_dict=True,
	)
	if links:
		link_issues.extend(_link_integrity_issues(links))
	duplicate_issues.extend(_posting_unit_duplicates(companies))
	return duplicate_issues, link_issues


def _link_integrity_issues(links):
	issues = []
	key_groups = defaultdict(list)
	for row in links:
		key = (
			row.source_doctype,
			row.source_name,
			row.source_row or "",
			row.source_side or "",
			row.link_role or "",
			row.native_doctype,
			row.native_name,
			row.native_detail_no or "",
		)
		key_groups[key].append(row)
	for key, rows in key_groups.items():
		if len(rows) > 1:
			issues.append(
				{
					"code": "duplicate_native_posting_link",
					"source_doctype": key[0],
					"source_name": key[1],
					"native_doctype": key[5],
					"native_name": key[6],
					"row_count": len(rows),
					"names": [row.name for row in rows],
				}
			)
	source_pairs = {(row.source_doctype, row.source_name) for row in links}
	native_pairs = {(row.native_doctype, row.native_name) for row in links}
	source_status = voucher_docstatus_map(source_pairs)
	native_status = voucher_docstatus_map(native_pairs)
	source_exists = voucher_exists_map(source_pairs)
	native_exists = voucher_exists_map(native_pairs)
	active_sources = defaultdict(set)
	active_natives = defaultdict(set)
	for row in links:
		source_key = (row.source_doctype, row.source_name)
		native_key = (row.native_doctype, row.native_name)
		if not source_exists.get(source_key):
			issues.append(
				{
					"code": "native_link_source_missing",
					"source_doctype": row.source_doctype,
					"source_name": row.source_name,
					"native_doctype": row.native_doctype,
					"native_name": row.native_name,
					"link": row.name,
				}
			)
		if not native_exists.get(native_key):
			issues.append(
				{
					"code": "native_link_target_missing",
					"source_doctype": row.source_doctype,
					"source_name": row.source_name,
					"native_doctype": row.native_doctype,
					"native_name": row.native_name,
					"link": row.name,
				}
			)
		native_state = native_status.get(native_key)
		source_state = source_status.get(source_key)
		if native_state not in (1, 2):
			issues.append(
				{
					"code": "native_link_target_not_submitted",
					"source_doctype": row.source_doctype,
					"source_name": row.source_name,
					"native_doctype": row.native_doctype,
					"native_name": row.native_name,
					"native_docstatus": native_state,
					"link": row.name,
				}
			)
		if source_state == 2 and native_state == 1:
			issues.append(
				{
					"code": "native_link_active_for_cancelled_source",
					"source_doctype": row.source_doctype,
					"source_name": row.source_name,
					"native_doctype": row.native_doctype,
					"native_name": row.native_name,
					"link": row.name,
				}
			)
		if source_state == 1 and native_state == 1:
			active_sources[source_key].add(native_key)
			active_natives[native_key].add(source_key)
	for source_key, native_keys in active_sources.items():
		pe_names = {native_name for native_doctype, native_name in native_keys if native_doctype == "Payment Entry"}
		if len(pe_names) > 1:
			issues.append(
				{
					"code": "duplicate_active_payment_entries",
					"source_doctype": source_key[0],
					"source_name": source_key[1],
					"payment_entries": sorted(pe_names),
				}
			)
		if source_key[0] == "SmartProcess Accounting Document" and frappe.db.exists(
			POSTING, {"source_document": source_key[1], "docstatus": 1}
		):
			issues.append(
				{
					"code": "duplicate_posting_paths",
					"source_doctype": source_key[0],
					"source_name": source_key[1],
				}
			)
	linked_sources = {(row.source_doctype, row.source_name) for row in links}
	for source_key in linked_sources:
		if source_status.get(source_key) != 1:
			continue
		if not any(native_status.get(key) == 1 for key in active_sources.get(source_key, set())):
			issues.append(
				{
					"code": "active_source_without_active_native_voucher",
					"source_doctype": source_key[0],
					"source_name": source_key[1],
				}
			)
	for native_key, source_keys in active_natives.items():
		if len(source_keys) > 1:
			issues.append(
				{
					"code": "native_voucher_linked_to_multiple_sources",
					"native_doctype": native_key[0],
					"native_name": native_key[1],
					"sources": sorted([f"{dt}/{name}" for dt, name in source_keys]),
				}
			)
	return issues


def _posting_unit_duplicates(companies):
	issues = []
	rows = frappe.db.sql(
		"select source_document, company, posting_date, count(*) as row_count "
		f"from `tab{POSTING}` where docstatus = 1 and company in ({_marks(companies)}) "
		"group by source_document, company, posting_date having count(*) > 1",
		tuple(companies),
		as_dict=True,
	)
	for row in rows:
		issues.append(
			{
				"code": "duplicate_active_posting_unit",
				"source_document": row.source_document,
				"company": row.company,
				"posting_date": str(row.posting_date),
				"row_count": int(row.row_count),
			}
		)
	rows = frappe.db.sql(
		"select source_document, company, group_identity, count(*) as row_count "
		f"from `tab{POSTING}` where docstatus = 1 and company in ({_marks(companies)}) "
		"group by source_document, company, group_identity having count(*) > 1",
		tuple(companies),
		as_dict=True,
	)
	for row in rows:
		if any(
			issue["source_document"] == row.source_document
			and issue["company"] == row.company
			and issue["code"] == "duplicate_active_posting_unit"
			for issue in issues
		):
			continue
		issues.append(
			{
				"code": "duplicate_posting_group_identity",
				"source_document": row.source_document,
				"company": row.company,
				"group_identity": row.group_identity,
				"row_count": int(row.row_count),
			}
		)
	return issues
