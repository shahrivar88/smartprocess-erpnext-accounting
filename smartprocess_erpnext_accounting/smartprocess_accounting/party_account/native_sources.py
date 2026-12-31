# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Resolve native Journal Entry / Payment Entry rows back to their SmartProcess
source document through persisted SmartProcess Native Posting Link records.

Batch first: one link query per voucher type and one readable-document query per
source DocType. A source is returned only when the link identity is unambiguous;
otherwise the caller keeps the actual native posting document and never guesses."""

from collections import defaultdict

import frappe
from frappe.utils import flt

from .labels import ACCOUNTING_DOCUMENT, RECEIPT_CONVERSION

LINK_DOCTYPE = "SmartProcess Native Posting Link"
NATIVE_VOUCHER_TYPES = ("Journal Entry", "Payment Entry")
SOURCE_DOCTYPES = (ACCOUNTING_DOCUMENT, RECEIPT_CONVERSION)
PAIR_DOCTYPE = "SmartProcess Accounting Pair"
LEG_DOCTYPE = "SmartProcess Receipt Conversion Leg"
FIELDS = (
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
)
SOURCE_FIELDS = {
	ACCOUNTING_DOCUMENT: ["name", "company", "operation_type", "docstatus"],
	RECEIPT_CONVERSION: ["name", "company", "conversion_mode", "docstatus"],
}


def _value(row, key, default=None):
	if row is None:
		return default
	if hasattr(row, "get"):
		value = row.get(key)
	else:
		value = getattr(row, key, None)
	return default if value is None else value


def _db_ready():
	try:
		return bool(frappe.local.site and frappe.db)
	except Exception:
		return False


def _line_side(line):
	if flt(_value(line, "debit")) or flt(_value(line, "debit_base")) or flt(_value(line, "debit_in_account_currency")):
		return "debit"
	if flt(_value(line, "credit")) or flt(_value(line, "credit_base")) or flt(_value(line, "credit_in_account_currency")):
		return "credit"
	return None


def _line_amounts(line):
	values = []
	for key in ("debit", "credit", "debit_base", "credit_base", "debit_in_account_currency", "credit_in_account_currency"):
		value = _value(line, key)
		if value not in (None, "") and flt(value):
			values.append(flt(value))
	return values


def _line_company(line, context):
	if context and context.get("company"):
		return context.get("company")
	return _value(line, "company") or ""


def _amount_matches(candidates, line):
	amounts = _line_amounts(line)
	if not amounts:
		return candidates
	with_amount = [link for link in candidates if flt(link.get("amount"))]
	if not with_amount:
		return candidates
	matched = [
		link for link in with_amount
		if any(abs(flt(link.get("amount")) - amount) <= max(1e-6, abs(amount) * 1e-12) for amount in amounts)
	]
	return matched


def _side_matches(link_side, line_side):
	if not link_side:
		return True
	link_side = str(link_side).lower()
	if link_side == "fee":
		return True
	if not line_side:
		return True
	return link_side == line_side


def _candidate_links(links, line):
	detail = _value(line, "voucher_detail_no") or ""
	if detail:
		candidates = [link for link in links if (link.get("native_detail_no") or "") == detail]
		if not candidates:
			return []
	else:
		candidates = list(links)
	side = _line_side(line)
	if side:
		side_filtered = [link for link in candidates if _side_matches(link.get("source_side"), side)]
		if not side_filtered:
			return []
		candidates = side_filtered
	if len(candidates) > 1:
		candidates = _amount_matches(candidates, line) or candidates
	return candidates


def _source_identity(candidate):
	return (
		candidate.get("source_doctype") or "",
		candidate.get("source_name") or "",
		candidate.get("source_row") or "",
	)


def _readable_rows(doctype, names, fields):
	names = [name for name in names if name]
	if not names or not frappe.db.exists("DocType", doctype):
		return {}
	try:
		rows = frappe.get_list(doctype, filters={"name": ["in", names]}, fields=fields or ["name"], limit_page_length=0)
	except frappe.PermissionError:
		frappe.clear_last_message()
		return {}
	return {row.name: row for row in rows}


def _row_numbers(sources):
	"""Batch load the posted child-row index for the resolved source rows."""
	by_doctype = defaultdict(set)
	for source in sources:
		if source and source.get("row") and source.get("readable"):
			by_doctype[source["doctype"]].add(source["name"])
	numbers = {}
	if by_doctype.get(ACCOUNTING_DOCUMENT) and _db_ready():
		for row in frappe.get_all(
			PAIR_DOCTYPE,
			filters={"parent": ["in", list(by_doctype[ACCOUNTING_DOCUMENT])], "parenttype": ACCOUNTING_DOCUMENT},
			fields=["name", "parent", "idx"],
			limit_page_length=0,
		):
			numbers[(ACCOUNTING_DOCUMENT, row.parent, row.name)] = row.idx
	if by_doctype.get(RECEIPT_CONVERSION) and _db_ready():
		for row in frappe.get_all(
			LEG_DOCTYPE,
			filters={"parent": ["in", list(by_doctype[RECEIPT_CONVERSION])], "parenttype": RECEIPT_CONVERSION},
			fields=["name", "parent", "idx"],
			limit_page_length=0,
		):
			numbers[(RECEIPT_CONVERSION, row.parent, row.name)] = row.idx
	return numbers


def resolve_native_sources(voucher_type, lines, context=None, readable=None):
	"""Return one source resolution per input line (aligned by index).

	Each entry is None when there is no reliable unique source. Otherwise it is a
	dict with doctype/name/row/side/link_role and readable plus the source document
	fields needed for display. Unreadable linked sources stay non-openable."""
	lines = list(lines or [])
	if voucher_type not in NATIVE_VOUCHER_TYPES or not lines or not _db_ready():
		return [None] * len(lines)
	names = sorted({_value(line, "voucher_no") for line in lines if _value(line, "voucher_no")})
	if not names:
		return [None] * len(lines)
	links = frappe.get_all(
		LINK_DOCTYPE,
		filters={
			"native_doctype": voucher_type,
			"native_name": ["in", names],
			"source_doctype": ["in", list(SOURCE_DOCTYPES)],
		},
		fields=list(FIELDS),
		limit_page_length=0,
	)
	if not links:
		return [None] * len(lines)
	links_by_voucher = defaultdict(list)
	for link in links:
		links_by_voucher[(link.native_doctype, link.native_name)].append(link)

	resolved = []
	for line in lines:
		company = _line_company(line, context)
		candidates = []
		for link in links_by_voucher.get((voucher_type, _value(line, "voucher_no")), []):
			link_company = link.get("company") or ""
			if company and link_company and link_company != company:
				continue
			candidates.append(link)
		candidates = _candidate_links(candidates, line)
		identities = {_source_identity(link) for link in candidates}
		if len(identities) != 1:
			resolved.append(None)
			continue
		chosen = candidates[0]
		side = _line_side(line)
		matching_side = next(
			(
				link for link in candidates
				if str(link.get("source_side") or "").lower() in (side or "", "fee")
			),
			chosen,
		)
		chosen = matching_side
		doctype, name, row = _source_identity(chosen)
		if not doctype or not name or doctype not in SOURCE_DOCTYPES:
			resolved.append(None)
			continue
		resolved.append(
			{
				"doctype": doctype,
				"name": name,
				"row": row or None,
				"side": chosen.get("source_side") or side or None,
				"link_role": chosen.get("link_role") or "Document",
				"company": chosen.get("company") or "",
				"row_number": None,
				"readable": False,
			}
		)

	read = readable or _readable_rows
	wanted = defaultdict(set)
	for source in resolved:
		if source:
			wanted[source["doctype"]].add(source["name"])
	documents = defaultdict(dict)
	for doctype, source_names in wanted.items():
		documents[doctype] = read(doctype, list(source_names), SOURCE_FIELDS[doctype]) or {}
	for source in resolved:
		if not source:
			continue
		doc = documents[source["doctype"]].get(source["name"])
		if doc is None:
			continue
		doc_company = _value(doc, "company") or ""
		link_company = source.get("company") or ""
		if doc_company and link_company and doc_company != link_company:
			source.clear()
			continue
		docstatus = _value(doc, "docstatus")
		if docstatus is not None and int(docstatus) == 0:
			source.clear()
			continue
		source["readable"] = True
		if source["doctype"] == ACCOUNTING_DOCUMENT:
			source["operation_type"] = _value(doc, "operation_type") or ""
		else:
			source["conversion_mode"] = _value(doc, "conversion_mode") or ""

	numbers = _row_numbers([source for source in resolved if source])
	for source in resolved:
		if source and source.get("readable"):
			source["row_number"] = numbers.get((source["doctype"], source["name"], source.get("row")))

	# Company isolation is also checked against the ledger request's company.
	request_company = (context or {}).get("company") or ""
	if request_company:
		for source in resolved:
			if not source or not source.get("readable"):
				continue
			doc = documents[source["doctype"]].get(source["name"])
			if doc is not None and _value(doc, "company") and _value(doc, "company") != request_company:
				source.clear()
	return [source or None for source in resolved]
