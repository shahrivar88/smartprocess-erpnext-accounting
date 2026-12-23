"""Native Journal Entry posting for complex SmartProcess documents and conversions."""

from __future__ import annotations

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, getdate

from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import (
	JOURNAL_ENTRY_DOCTYPE,
	PAYMENT_ENTRY_DOCTYPE,
	assert_source_unposted,
	atomic,
	lock_source_document,
	record_document_links,
	record_link,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import get_company_currency

ALLOWED_REFERENCE_TYPES = (
	JOURNAL_ENTRY_DOCTYPE,
	PAYMENT_ENTRY_DOCTYPE,
	"Sales Invoice",
	"Purchase Invoice",
	"Sales Order",
	"Purchase Order",
	"Expense Claim",
	"Asset",
	"Loan",
	"Payroll Entry",
	"Employee Advance",
	"Exchange Rate Revaluation",
	"Invoice Discounting",
	"Fees",
	"Full and Final Statement",
	"Bank Transaction",
)


def post_document_via_journal_entry(doc, lines=None) -> list[str]:
	if lines is None:
		from smartprocess_erpnext_accounting.smartprocess_accounting.posting import validate_document

		lines = validate_document(doc)
	return post_lines_via_journal_entry(
		doc,
		lines,
		source_doctype=doc.doctype,
		source_name=doc.name,
		link_role="Document",
		remark=f"SmartProcess {doc.get('operation_type') or doc.doctype}: {doc.name}",
	)


def post_lines_via_journal_entry(
	owner_doc,
	lines,
	*,
	source_doctype: str,
	source_name: str,
	link_role: str = "Document",
	remark: str | None = None,
) -> list[str]:
	if not lines:
		frappe.throw(_("Posting lines are required for Journal Entry posting."))
	lock_source_document(source_doctype, source_name)
	assert_source_unposted(source_doctype, source_name)

	def _post():
		names = []
		linked_rows = []
		company_currency = get_company_currency(owner_doc.company)
		for posting_date, date_lines in _group_lines(lines).items():
			je = _make_journal_entry(owner_doc, date_lines, posting_date, company_currency, remark, source_name)
			je.insert()
			if len(je.accounts) != len(date_lines):
				frappe.throw(_("Journal Entry account rows do not match the SmartProcess posting lines."))
			je.submit()
			names.append(je.name)
			linked_rows.extend(
				(line, JOURNAL_ENTRY_DOCTYPE, je.name, _line_reference_detail(line))
				for line in date_lines
			)
		record_document_links(owner_doc, lines, linked_rows)
		return names

	return atomic(_post)


def _group_lines(lines) -> dict:
	groups = defaultdict(list)
	for line in lines:
		groups[getdate(line.posting_date)].append(line)
	return dict(sorted(groups.items()))


def _make_journal_entry(owner_doc, lines, posting_date, company_currency, remark, source_name):
	multi_currency = any(line.account_currency != company_currency for line in lines)
	return frappe.get_doc(
		{
			"doctype": JOURNAL_ENTRY_DOCTYPE,
			"voucher_type": JOURNAL_ENTRY_DOCTYPE,
			"company": owner_doc.company,
			"posting_date": posting_date,
			"multi_currency": int(multi_currency),
			"user_remark": remark or f"SmartProcess posting: {source_name}",
			"accounts": [_account_row(owner_doc, line) for line in lines],
		}
	)


def _line_reference_detail(line) -> str:
	"""Keep the source row token on GL; only fee lines need a separate token."""
	return f"{line.voucher_detail_no}:fee" if getattr(line, "is_fee", False) else line.voucher_detail_no


def _account_row(owner_doc, line) -> dict:
	row = {
		"account": line.account,
		"party_type": line.party_type or None,
		"party": line.party or None,
		"exchange_rate": float(line.exchange_rate),
		"user_remark": line.remarks or None,
		"reference_detail_no": _line_reference_detail(line),
	}
	if line.side == "debit":
		row["debit_in_account_currency"] = float(line.amount)
	else:
		row["credit_in_account_currency"] = float(line.amount)
	cost_center = line.cost_center or _profit_and_loss_cost_center(owner_doc, line.account)
	if cost_center:
		row["cost_center"] = cost_center
	if line.against_voucher_type and line.against_voucher and line.against_voucher_type != JOURNAL_ENTRY_DOCTYPE:
		if line.against_voucher_type not in ALLOWED_REFERENCE_TYPES:
			frappe.throw(
				_("Journal Entry cannot reference voucher type {0}.").format(line.against_voucher_type)
			)
		row["reference_type"] = line.against_voucher_type
		row["reference_name"] = line.against_voucher
	return row


def _profit_and_loss_cost_center(owner_doc, account: str):
	from smartprocess_erpnext_accounting.smartprocess_accounting.posting import _profit_and_loss_cost_center

	return _profit_and_loss_cost_center(owner_doc, account)
