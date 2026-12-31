# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Receipt / Payment drill-down. The GL voucher is the internal posting unit; the
user sees the SmartProcess Accounting Document and the exact Pair of the GL line."""

import frappe

from ..access import HIDDEN_PARTY_TYPES
from ..labels import (
	ACCOUNTING_DOCUMENT,
	ACCOUNTING_POSTING,
	OPERATION_LABELS,
	RECEIPT_CONVERSION,
	docstatus_label,
)
from .common import (
	NATURE,
	column,
	document,
	item,
	line_side,
	link,
	party_title,
	party_titles,
	payload,
	readable_doc,
	section,
	voucher_lines,
)

ROLES = {"debit": "دریافت‌کننده", "credit": "پرداخت‌کننده"}
PAIR_REFERENCES = (
	("tracking_number", "شماره پیگیری", "text"),
	("transfer_reference", "مرجع انتقال", "text"),
	("cheque_number", "شماره چک", "text"),
	("cheque_date", "تاریخ چک", "date"),
	("bank_reference", "مرجع بانکی", "text"),
	("deposit_identifier", "شناسه واریز", "text"),
	("depositor_name", "نام واریزکننده", "text"),
	("bank_name", "نام بانک", "text"),
)
LINE_COLUMNS = [
	column("row", "ردیف"),
	column("role", "سمت"),
	column("nature", "ماهیت"),
	column("account", "حساب"),
	column("party", "طرف حساب"),
	column("currency", "ارز"),
	column("amount", "مبلغ", "amount"),
	column("rate", "نرخ تجاری", "rate"),
	column("base_amount", "معادل پایه", "amount"),
	column("description", "شرح"),
]


def resolve_accounting_posting(gl, context):
	posting = frappe.get_doc(ACCOUNTING_POSTING, gl.voucher_no)
	source = readable_doc(ACCOUNTING_DOCUMENT, posting.source_document)
	operation = OPERATION_LABELS.get(source.operation_type, source.operation_type)
	pairs = {pair.name: pair for pair in source.operational_pairs}
	numbers = {row.source_pair: row.pair_index for row in posting.source_rows}
	lines = voucher_lines(ACCOUNTING_POSTING, posting.name)
	titles = party_titles(lines)
	return payload(
		"accounting_posting",
		operation,
		document(ACCOUNTING_DOCUMENT, source.name),
		summary=[
			item("شماره سند", source.name, "link", ACCOUNTING_DOCUMENT),
			item("نوع عملیات", operation),
			item("تاریخ ثبت", posting.posting_date, "date"),
			item("شرکت", source.company),
			item("وضعیت سند", docstatus_label(source.docstatus)),
			item("مرجع", source.get("general_reference")),
			item("شرح", source.get("general_description")),
		],
		focus=pair_items(gl, pairs.get(gl.voucher_detail_no), numbers, titles),
		sections=[section("ردیف‌های سند", LINE_COLUMNS, line_rows(gl, lines, pairs, numbers, titles))],
		related=[link(ACCOUNTING_POSTING, posting.name, "ثبت حسابداری"), *conversion_links(posting.name)],
		technical=[
			item("ثبت حسابداری", posting.name),
			item("ردیف دفتر کل", gl.name),
			item("شناسه ردیف (voucher_detail_no)", gl.voucher_detail_no),
		],
	)


def pair_items(gl, pair, numbers, titles, side=None):
	if not pair:
		return []
	side = side if side in ("debit", "credit") else line_side(gl)
	party_type, party = pair.get(f"{side}_party_type"), pair.get(f"{side}_party")
	if party_type in HIDDEN_PARTY_TYPES:
		return []
	currency = pair.get(f"{side}_account_currency")
	return [
		item("ردیف", numbers.get(pair.name)),
		item("سمت", ROLES[side]),
		item("طرف حساب", party_title(titles, party_type, party)),
		item("حساب", pair.get(f"{side}_account")),
		item("مبلغ", pair.get(f"{side}_amount"), "amount", currency=currency),
		item("نرخ تجاری", pair.get(f"{side}_exchange_rate"), "rate"),
		item("معادل پایه", pair.get(f"{side}_company_amount"), "amount"),
		item("تاریخ ردیف", pair.get("receipt_posting_date"), "date"),
		item("شرح ردیف", pair.get(f"{side}_description")),
		*(item(label, pair.get(field), kind) for field, label, kind in PAIR_REFERENCES),
	]


def line_rows(gl, lines, pairs, numbers, titles):
	rows = []
	for line in lines:
		if line.get("party_type") in HIDDEN_PARTY_TYPES:
			continue
		side = line_side(line)
		pair = pairs.get(line.voucher_detail_no) or {}
		rows.append(
			{
				"row": numbers.get(line.voucher_detail_no),
				"role": ROLES[side],
				"nature": NATURE[side],
				"account": line.account,
				"party": party_title(titles, line.party_type, line.party),
				"currency": line.account_currency,
				"amount": line[f"{side}_in_account_currency"],
				"rate": pair.get(f"{side}_exchange_rate"),
				"base_amount": line[side],
				"description": pair.get(f"{side}_description") or "",
				"is_current": line.name == gl.name,
			}
		)
	rows.sort(key=lambda row: (row["row"] or 0, row["nature"] != "بدهکار"))
	return rows


def resolve_linked_accounting_document(gl, context, source):
	"""Drill-down of a native JE/PE linked to the original SmartProcess document."""
	source_doc = readable_doc(ACCOUNTING_DOCUMENT, source["name"])
	operation = OPERATION_LABELS.get(source_doc.operation_type, source_doc.operation_type)
	pairs = list(source_doc.operational_pairs or [])
	pair_map = {pair.name: pair for pair in pairs}
	numbers = {pair.name: (pair.get("idx") or index) for index, pair in enumerate(pairs, start=1)}
	focus = pair_map.get(source.get("row"))
	side = source.get("side") if source.get("side") in ("debit", "credit") else None
	titles = party_titles(pair_party_rows(pairs))
	native = f"{gl.voucher_type} {gl.voucher_no}"
	return payload(
		"accounting_document",
		operation,
		document(ACCOUNTING_DOCUMENT, source_doc.name),
		summary=[
			item("شماره سند", source_doc.name, "link", ACCOUNTING_DOCUMENT),
			item("نوع عملیات", operation),
			item("تاریخ ثبت", source_doc.get("posting_date"), "date"),
			item("شرکت", source_doc.get("company")),
			item("وضعیت سند", docstatus_label(source_doc.docstatus)),
			item("مرجع", source_doc.get("general_reference")),
			item("شرح", source_doc.get("general_description")),
		],
		focus=pair_items(gl, focus, numbers, titles, side=side),
		sections=[section("ردیف‌های سند", LINE_COLUMNS, source_pair_rows(gl, pairs, numbers, titles, focus, side, source_doc))],
		related=[link(gl.voucher_type, gl.voucher_no, "سند حسابداری")],
		technical=[
			item("سند حسابداری", native),
			item("ردیف دفتر کل", gl.name),
			item("شناسه ردیف (voucher_detail_no)", gl.voucher_detail_no),
			item("ردیف مبدأ", source.get("row")),
		],
	)


def pair_party_rows(pairs):
	rows = []
	for pair in pairs:
		for side in ("debit", "credit"):
			party_type, party = pair.get(f"{side}_party_type"), pair.get(f"{side}_party")
			if party_type and party:
				rows.append({"party_type": party_type, "party": party})
		if pair.get("receipt_recipient_type") and pair.get("receipt_recipient"):
			rows.append({"party_type": pair.get("receipt_recipient_type"), "party": pair.get("receipt_recipient")})
	return rows


def source_pair_rows(gl, pairs, numbers, titles, focus=None, focus_side=None, source_doc=None):
	current_side = focus_side or line_side(gl)
	row_side = "debit" if getattr(source_doc, "operation_type", None) == "Payment" else "credit"
	rows = []
	for pair in pairs:
		for side in ("debit", "credit"):
			fields = [f"{side}_{name}" for name in ("account", "party", "party_type", "amount", "exchange_rate", "company_amount")]
			if not any(pair.get(field) not in (None, "") for field in fields):
				continue
			party_type, party = pair.get(f"{side}_party_type"), pair.get(f"{side}_party")
			if not party and side == row_side and pair.get("receipt_recipient"):
				party = pair.get("receipt_recipient")
				party_type = party_type or pair.get("receipt_recipient_type")
			if party_type in HIDDEN_PARTY_TYPES:
				continue
			rows.append(
				{
					"row": numbers.get(pair.name),
					"role": ROLES[side],
					"nature": NATURE[side],
					"account": pair.get(f"{side}_account") or "",
					"party": party_title(titles, party_type, party),
					"currency": pair.get(f"{side}_account_currency") or "",
					"amount": pair.get(f"{side}_amount"),
					"rate": pair.get(f"{side}_exchange_rate"),
					"base_amount": pair.get(f"{side}_company_amount"),
					"description": pair.get(f"{side}_description") or "",
					"is_current": focus is not None and pair is focus and side == current_side,
				}
			)
	rows.sort(key=lambda row: (row["row"] or 0, row["nature"] != "بدهکار"))
	return rows


def conversion_links(posting):
	parents = frappe.get_all(
		"SmartProcess Receipt Conversion Leg",
		filters={"parenttype": RECEIPT_CONVERSION, "source_posting": posting},
		pluck="parent",
		distinct=True,
	)
	if not parents:
		return []
	submitted = frappe.get_all(RECEIPT_CONVERSION, filters={"name": ["in", parents], "docstatus": 1}, pluck="name")
	return [link(RECEIPT_CONVERSION, name, "تبدیل ارز از این ردیف‌ها") for name in submitted]
