# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Batch display data for ledger lines: label, openable business document, the GL
voucher that posted the line, Pair/leg and invoice presentation rows.

`document` is the business document the user works with (a Receipt, an invoice);
`voucher` is GL Entry.voucher_type / voucher_no — the document that wrote the GL
row (a SmartProcess Accounting Posting, or the native document itself).

One query per voucher type, never per line. Documents the user cannot read stay
as plain text. Nothing here changes a GL amount: invoice rows only split it."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import flt

from .invoice_lines import plain_text
from .invoice_presentation import amount_basis, both_currency_components, money_row, with_running_balance
from .labels import ACCOUNTING_DOCUMENT, ACCOUNTING_POSTING, RECEIPT_CONVERSION, voucher_label
from .native_sources import resolve_native_sources

POSTING_ROW = "SmartProcess Accounting Posting Row"
CONVERSION_LEG = "SmartProcess Receipt Conversion Leg"
INVOICE_TYPES = ("Sales Invoice", "Purchase Invoice")
ITEM_FIELDS = ["parent", "item_code", "item_name", "description", "qty", "rate", "amount", "base_rate", "base_amount"]
INVOICE_AMOUNTS = ("total", "net_total", "grand_total", "rounding_adjustment", "rounded_total", "discount_amount", "write_off_amount", "paid_amount")
INVOICE_FIELDS = ["name", "is_return", "currency"] + [f"{basis}{field}" for basis in ("", "base_") for field in INVOICE_AMOUNTS]
PAYMENT_FLAG = {"Sales Invoice": "is_pos", "Purchase Invoice": "is_paid"}
TAX_DOCTYPE = {"Sales Invoice": "Sales Taxes and Charges", "Purchase Invoice": "Purchase Taxes and Charges"}


def decorate_lines(lines, include_items=True, context=None):
	"""`context` is the ledger context (company, party, account, currencies); invoice
	lines are split into presentation rows only when it is given."""
	groups = defaultdict(list)
	for line in lines:
		line.update(voucher_label=voucher_label(line["voucher_type"]) or _(line["voucher_type"]), document=None, document_number=line["voucher_no"], voucher=None, detail_ref=None, components=[])
		groups[line["voucher_type"]].append(line)
	for voucher_type, group in groups.items():
		describe = DESCRIBERS.get(voucher_type, describe_generic)
		describe(voucher_type, group, include_items, context)
		if voucher_type in RATE_SOURCES:
			confirm_exchange_rates(voucher_type, group)
	return lines


def confirm_exchange_rates(voucher_type, lines):
	"""Journal Entry and Payment Entry store one transaction rate on all their GL rows,
	even on a row whose own document rate differs. A line keeps its stored rate only
	when every document row of the same account carries exactly that rate."""
	rated = [line for line in lines if line.get("exchange_rate")]
	if not rated:
		return
	candidates = RATE_SOURCES[voucher_type](voucher_numbers(rated))
	for line in rated:
		rates = candidates.get((line["voucher_no"], line["account"]), set())
		if rates != {flt(line["exchange_rate"], 9)}:
			line["exchange_rate"] = None


def journal_entry_rates(names):
	rates = defaultdict(set)
	for row in frappe.get_all(
		"Journal Entry Account",
		filters={"parenttype": "Journal Entry", "parent": ["in", names]},
		fields=["parent", "account", "exchange_rate"],
	):
		rates[(row.parent, row.account)].add(flt(row.exchange_rate, 9))
	return rates


def payment_entry_rates(names):
	rates = defaultdict(set)
	for row in frappe.get_all(
		"Payment Entry",
		filters={"name": ["in", names]},
		fields=["name", "paid_from", "paid_to", "source_exchange_rate", "target_exchange_rate"],
	):
		rates[(row.name, row.paid_from)].add(flt(row.source_exchange_rate, 9))
		rates[(row.name, row.paid_to)].add(flt(row.target_exchange_rate, 9))
	return rates


def describe_generic(voucher_type, lines, include_items, context=None):
	readable = set(readable_rows(voucher_type, voucher_numbers(lines)))
	for line in lines:
		if line["voucher_no"] in readable:
			line["document"] = line["voucher"] = own_voucher(line)


def own_voucher(line):
	return {"doctype": line["voucher_type"], "name": line["voucher_no"]}


def describe_posting(voucher_type, lines, include_items, context=None):
	sources = dict(frappe.get_all(ACCOUNTING_POSTING, filters={"name": ["in", voucher_numbers(lines)]}, fields=["name", "source_document"], as_list=True))
	readable_postings = set(readable_rows(ACCOUNTING_POSTING, voucher_numbers(lines)))
	for line in lines:
		if line["voucher_no"] in readable_postings:
			line["voucher"] = own_voucher(line)
	operations = readable_rows(ACCOUNTING_DOCUMENT, set(sources.values()), ["name", "operation_type"])
	pair_numbers = dict(
		frappe.get_all(
			POSTING_ROW,
			filters={"parenttype": ACCOUNTING_POSTING, "parent": ["in", list(sources)]},
			fields=["source_pair", "pair_index"],
			as_list=True,
		)
	)
	for line in lines:
		source = sources.get(line["voucher_no"])
		if source not in operations:
			continue
		operation = operations[source].operation_type
		line.update(
			voucher_label=voucher_label(ACCOUNTING_DOCUMENT, operation_type=operation) or line["voucher_label"],
			document={"doctype": ACCOUNTING_DOCUMENT, "name": source},
			document_number=source,
			detail_ref=row_reference(pair_numbers.get(line["voucher_detail_no"]), side_role(line)),
		)


def describe_conversion(voucher_type, lines, include_items, context=None):
	readable = set(readable_rows(voucher_type, voucher_numbers(lines)))
	legs = dict(
		frappe.get_all(
			CONVERSION_LEG,
			filters={"parenttype": RECEIPT_CONVERSION, "name": ["in", [line["voucher_detail_no"] for line in lines if line["voucher_detail_no"]]]},
			fields=["name", "idx"],
			as_list=True,
		)
	)
	for line in lines:
		if line["voucher_no"] not in readable:
			continue
		role = "برگشت از مبدا" if line["against_voucher_type"] == ACCOUNTING_POSTING else "مقصد"
		line["document"] = line["voucher"] = own_voucher(line)
		line["detail_ref"] = row_reference(legs.get(line["voucher_detail_no"]), role)


def describe_invoice(voucher_type, lines, include_items, context=None):
	"""Item rows only split the party's own invoice line; an account ledger keeps every
	GL line whole, because an income or tax line is not the invoice total."""
	invoices = readable_rows(voucher_type, voucher_numbers(lines), [*INVOICE_FIELDS, PAYMENT_FLAG[voucher_type]])
	split_items = include_items and context and context.get("party")
	sources = invoice_sources(voucher_type, list(invoices), context) if split_items else None
	split = set()
	for line in lines:
		invoice = invoices.get(line["voucher_no"])
		if not invoice:
			continue
		line["voucher_label"] = voucher_label(voucher_type, invoice.is_return)
		line["document"] = line["voucher"] = own_voucher(line)
		key = (invoice.name, line["account"])
		if sources and key not in split:
			rows = invoice_line_components(line, voucher_type, invoice, sources, context)
			if rows:
				line["components"] = with_running_balance(line, rows)
				split.add(key)


def describe_native(voucher_type, lines, include_items, context=None):
	"""Native Journal Entry / Payment Entry: keep the actual posting voucher as the
	accounting link and use the persisted SmartProcess link for the business form.
	Without a reliable unique link the native posting document stays the document."""
	sources = resolve_native_sources(voucher_type, lines, context, readable=readable_rows)
	readable_vouchers = set(readable_rows(voucher_type, voucher_numbers(lines)))
	for line, source in zip(lines, sources):
		voucher_readable = line["voucher_no"] in readable_vouchers
		if voucher_readable:
			line["voucher"] = own_voucher(line)
		if source is None:
			if voucher_readable:
				line["document"] = own_voucher(line)
			continue
		if not source.get("readable"):
			continue
		if source["doctype"] == ACCOUNTING_DOCUMENT:
			label = voucher_label(ACCOUNTING_DOCUMENT, operation_type=source.get("operation_type")) or line["voucher_label"]
		else:
			label = voucher_label(RECEIPT_CONVERSION) or line["voucher_label"]
		line.update(
			voucher_label=label,
			document={"doctype": source["doctype"], "name": source["name"]},
			document_number=source["name"],
		)
		if source.get("row"):
			role = "کارمزد" if str(source.get("side") or "").lower() == "fee" else side_role(line)
			line["detail_ref"] = row_reference(source.get("row_number"), role)


def describe_payment_entry(voucher_type, lines, include_items, context=None):
	"""The allocated invoices follow the GL line as text rows; they carry no amount."""
	describe_native(voucher_type, lines, include_items, context)
	readable = list({line["voucher_no"] for line in lines if line.get("voucher")})
	if not include_items or not context or not readable:
		return
	references = defaultdict(list)
	for row in frappe.get_all(
		"Payment Entry Reference",
		filters={"parenttype": voucher_type, "parent": ["in", readable]},
		fields=["parent", "reference_doctype", "reference_name"],
		order_by="parent asc, idx asc",
	):
		references[row.parent].append(row)
	shown = set()
	for line in lines:
		allocated = references.get(line["voucher_no"])
		if not allocated or line["voucher_no"] in shown:
			continue
		shown.add(line["voucher_no"])
		rows = [{**money_row("line", "", "debit", 0), "description": line["remarks"] or "", **gl_amounts(line)}]
		rows += [reference_row(row) for row in allocated]
		with_running_balance(line, rows)
		for row in rows[1:]:
			row.update(balance=None, balance_base=None, nature=None)
		line["components"] = rows


def gl_amounts(line):
	return {field: line[field] for field in ("debit", "credit", "debit_base", "credit_base")}


def reference_row(row):
	label = voucher_label(row.reference_doctype) or _(row.reference_doctype)
	return {**money_row("reference", f"{_('تخصیص به')} {label} {row.reference_name}", "debit", 0), "debit_base": 0, "credit_base": 0}


def invoice_sources(voucher_type, names, context):
	if not names:
		return None
	return {
		"items": invoice_items(voucher_type, names),
		"inclusive_tax": inclusive_tax_invoices(voucher_type, names),
		"party_lines": party_line_counts(voucher_type, names, context),
		"precision": frappe.get_precision("GL Entry", "debit_in_account_currency", currency=context["currency"]),
		"base_precision": frappe.get_precision("GL Entry", "debit", currency=context["company_currency"]),
	}


def invoice_line_components(line, voucher_type, invoice, sources, context):
	basis = amount_basis(invoice.currency, context["currency"], context["company_currency"])
	if basis is None:
		return None
	return both_currency_components(
		line,
		voucher_type,
		invoice,
		sources["items"].get(invoice.name, []),
		basis,
		sources["precision"],
		sources["base_precision"],
		inclusive_tax=invoice.name in sources["inclusive_tax"],
		only_line=sources["party_lines"].get((invoice.name, line["account"])) == 1,
	)


def invoice_items(voucher_type, names):
	if not names:
		return {}
	items = defaultdict(list)
	for row in frappe.get_all(
		f"{voucher_type} Item",
		filters={"parenttype": voucher_type, "parent": ["in", names]},
		fields=ITEM_FIELDS,
		order_by="parent asc, idx asc",
	):
		row.description = plain_text(row.description)
		items[row.pop("parent")].append(row)
	return items


def inclusive_tax_invoices(voucher_type, names):
	return set(
		frappe.get_all(
			TAX_DOCTYPE[voucher_type],
			filters={"parenttype": voucher_type, "parent": ["in", names], "included_in_print_rate": 1},
			pluck="parent",
			distinct=True,
		)
	)


def party_line_counts(voucher_type, names, context):
	"""Live GL lines per (invoice, account) of this exact Company + Party."""
	gle = frappe.qb.DocType("GL Entry")
	rows = (
		frappe.qb.from_(gle)
		.select(gle.voucher_no, gle.account, Count(gle.name))
		.where(
			(gle.voucher_type == voucher_type)
			& gle.voucher_no.isin(names)
			& (gle.company == context["company"])
			& (gle.party_type == context["party_type"])
			& (gle.party == context["party"])
			& (gle.is_cancelled == 0)
		)
		.groupby(gle.voucher_no, gle.account)
		.run()
	)
	return {(voucher_no, account): count for voucher_no, account, count in rows}


def readable_rows(doctype, names, fields=None):
	"""Rows of `names` that the session user may read, keyed by name."""
	names = [name for name in names if name]
	if not names or not frappe.db.exists("DocType", doctype):
		return {}
	try:
		rows = frappe.get_list(doctype, filters={"name": ["in", names]}, fields=fields or ["name"], limit_page_length=0)
	except frappe.PermissionError:
		frappe.clear_last_message()
		return {}
	return {row.name: row for row in rows}


def voucher_numbers(lines):
	return list({line["voucher_no"] for line in lines})


def side_role(line):
	return "دریافت‌کننده" if line["debit"] or line["debit_base"] else "پرداخت‌کننده"


def row_reference(number, role):
	if not number:
		return role
	return f"ردیف {number} · {role}"


RATE_SOURCES = {"Journal Entry": journal_entry_rates, "Payment Entry": payment_entry_rates}

DESCRIBERS = {
	ACCOUNTING_POSTING: describe_posting,
	RECEIPT_CONVERSION: describe_conversion,
	"Journal Entry": describe_native,
	"Payment Entry": describe_payment_entry,
	**{doctype: describe_invoice for doctype in INVOICE_TYPES},
}
