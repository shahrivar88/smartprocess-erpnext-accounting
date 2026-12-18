# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Identify historical SmartProcess credits that official allocation cannot see."""

from __future__ import annotations

import frappe
from decimal import Decimal
from .reconciliation import parse_source_document

from smartprocess_erpnext_accounting.smartprocess_accounting.posting import FLOW_OPERATIONS
from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.engine import LINK_FIELD
from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.payment_entry_builder import (
	REMARK_PREFIX,
)

SOURCE = "SmartProcess Accounting Document"
POSTING = "SmartProcess Accounting Posting"
REASON = "اعتبار در دفتر کل هست، ولی سند دریافت یا پرداخت استاندارد برای تخصیص ندارد."


def list_unallocatable_credits(filters: dict | None = None) -> list[dict]:
	filters = filters or {}
	criteria = {"docstatus": 1, "operation_type": ["in", FLOW_OPERATIONS]}
	if filters.get("company"):
		criteria["company"] = filters["company"]
	documents = frappe.get_list(SOURCE, filters=criteria,
		fields=["name", "company", "operation_type", "posting_date"], limit_page_length=0)
	if not documents:
		return []
	settled = _settled_names(documents)
	credits = _credits_by_document([d for d in documents if d.name not in settled])
	rows = []
	for document in documents:
		if document.name in settled:
			continue
		for credit in credits.get(document.name, []):
			if filters.get("party_type") and credit["party_type"] != filters["party_type"]:
				continue
			if filters.get("party") and credit["party"] != filters["party"]:
				continue
			if filters.get("account") and credit["account"] != filters["account"]:
				continue
			if filters.get("currency") and credit["account_currency"] != filters["currency"]:
				continue
			rows.append(
				{
					"source_document": document.name,
					"operation_type": document.operation_type,
					"company": document.company,
					"posting_date": document.posting_date,
					"party_type": credit["party_type"],
					"party": credit["party"],
					"account": credit["account"],
					"account_currency": credit["account_currency"],
					"credit_amount": credit["credit_amount"],
					"reason": REASON,
				}
			)
	return rows


def _settled_names(documents) -> set[str]:
	names = [d.name for d in documents]
	found = set()
	if not names:
		return found
	if frappe.get_meta(SOURCE).has_field(LINK_FIELD):
		found.update(
			frappe.get_all(SOURCE, filters={"name": ["in", names], LINK_FIELD: ["!=", ""]}, pluck="name")
		)
	companies = {d.name: d.company for d in documents}
	like = f"%{REMARK_PREFIX} {SOURCE}/%"
	for row in frappe.get_all(
		"Payment Entry",
		filters={"remarks": ["like", like], "docstatus": 1, "company": ["in", list(set(companies.values()))]},
		fields=["remarks", "company"],
	):
		source = parse_source_document(row.remarks)
		if source in companies and companies[source] == row.company:
			found.add(source)
	return found


def _credits_by_document(documents):
	from collections import defaultdict
	by_company = defaultdict(list)
	for doc in documents:
		by_company[doc.company].append(doc.name)
	grouped = defaultdict(Decimal)
	for company, names in by_company.items():
		for start in range(0, len(names), 500):
			postings = frappe.get_all(POSTING, filters={"source_document": ["in", names[start:start+500]],
				"company": company, "docstatus": 1}, fields=["name", "source_document"])
			owners = {r.name: r.source_document for r in postings}
			if not owners:
				continue
			rows = frappe.get_list("Payment Ledger Entry", filters={
				"company": company, "voucher_type": POSTING, "voucher_no": ["in", list(owners)],
				"delinked": 0, "party": ["!=", ""]},
				fields=["voucher_no", "party_type", "party", "account", "account_type",
					"account_currency", "amount_in_account_currency"], limit_page_length=0)
			for row in rows:
				if (row.party_type, row.account_type) not in {("Customer","Receivable"), ("Supplier","Payable")}:
					continue
				key = (owners[row.voucher_no], row.party_type, row.party, row.account, row.account_currency)
				grouped[key] += Decimal(str(row.amount_in_account_currency or 0))
	result = defaultdict(list)
	for (source, party_type, party, account, currency), amount in grouped.items():
		# ERPNext uses debit-credit on Receivable and credit-debit on Payable.
		if amount >= 0:
			continue
		credits = result[source]
		credits.append(
			{
				"party_type": party_type,
				"party": party,
				"account": account,
				"account_currency": currency,
				"credit_amount": abs(amount),
			}
		)
	return result
