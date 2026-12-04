"""Source side of a Conversion: one posted Receipt, Payment or Transfer Pair side.

GL is the only truth. A source leg is one (source Pair, side) GL line on a
submitted posting unit. Its converted balance lives in ``conversion_consumption``.
The Pair orientation is the same for every flow operation: Receiver is the debit
side and Payer is the credit side.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import cint

from smartprocess_erpnext_accounting.smartprocess_accounting.posting import FLOW_OPERATIONS

RECEIPT_DOCTYPE = "SmartProcess Accounting Document"
PAIR_DOCTYPE = "SmartProcess Accounting Pair"
POSTING_DOCTYPE = "SmartProcess Accounting Posting"
CONVERSION_DOCTYPE = "SmartProcess Receipt Conversion"
LEG_DOCTYPE = "SmartProcess Receipt Conversion Leg"
RECEIPT_MODE = "Receipt"
BALANCE_MODE = "Balance"
OFF_BALANCE_PAIR = "off-balance"
# Expense and Income accounts do not hold a convertible balance.
SOURCE_SKIP_ROOT_TYPES = ("Income", "Expense")

RECEIVER = "Receiver"
PAYER = "Payer"
# Every flow Pair debits the receiver/recipient side and credits the payer side.
SOURCE_GL_SIDE = {RECEIVER: "debit", PAYER: "credit"}


@dataclass(frozen=True)
class SourceLeg:
	receipt: str
	posting: str
	pair: str
	pair_index: int
	side: str
	company: str
	posting_date: object
	account: str
	account_currency: str
	party_type: str | None
	party: str | None
	original_amount: Decimal
	account_root_type: str | None = None

	@property
	def gl_side(self) -> str:
		return SOURCE_GL_SIDE[self.side]

	@property
	def reversal_side(self) -> str:
		return "credit" if self.gl_side == "debit" else "debit"


def load_source_receipt(name: str) -> frappe._dict:
	if not name:
		frappe.throw(_("Source Document is required."))
	if not frappe.has_permission(RECEIPT_DOCTYPE, "read", doc=name):
		frappe.throw(_("You do not have permission to read document {0}.").format(name), frappe.PermissionError)
	receipt = frappe.db.get_value(
		RECEIPT_DOCTYPE, name, ["name", "company", "operation_type", "docstatus"], as_dict=True
	)
	if not receipt or receipt.operation_type not in FLOW_OPERATIONS:
		frappe.throw(_("{0} is not a Receipt, Payment or Transfer document.").format(name))
	if cint(receipt.docstatus) != 1:
		frappe.throw(_("Source document {0} must be submitted.").format(name))
	return receipt


def lock_source_receipt(name: str) -> None:
	"""Serialize every Conversion submit and source-document cancel on the same document."""
	docstatus = frappe.db.get_value(RECEIPT_DOCTYPE, name, "docstatus", for_update=True)
	if cint(docstatus) != 1:
		frappe.throw(_("Source document {0} must be submitted.").format(name))


def receipt_pair_names(receipt: str) -> list[str]:
	return frappe.get_all(
		PAIR_DOCTYPE,
		filters={"parent": receipt, "parenttype": RECEIPT_DOCTYPE, "parentfield": "operational_pairs"},
		pluck="name",
		order_by="idx",
	)


def load_source_leg(receipt: str, pair: str, side: str) -> SourceLeg:
	if side not in SOURCE_GL_SIDE:
		frappe.throw(_("Source Side must be Receiver or Payer."))
	pair_row = frappe.db.get_value(
		PAIR_DOCTYPE,
		pair,
		[
			"parent",
			"parenttype",
			"parentfield",
			"idx",
			"debit_account",
			"credit_account",
			"debit_company_amount",
			"credit_company_amount",
			"debit_party_type",
			"debit_party",
			"credit_party_type",
			"credit_party",
			"payment_fee",
		],
		as_dict=True,
	)
	if not (
		pair_row
		and pair_row.parenttype == RECEIPT_DOCTYPE
		and pair_row.parentfield == "operational_pairs"
		and pair_row.parent == receipt
	):
		frappe.throw(_("Source Pair {0} does not belong to document {1}.").format(pair, receipt))
	gl_side = SOURCE_GL_SIDE[side]
	# A Payment fee adds a second debit line to the same Pair. Identify the main
	# row by the Pair's own side amount and party, not by the account name, so the
	# fee remains outside the convertible amount even when both accounts are equal.
	entry = _source_gl_entry(
		pair,
		gl_side,
		pair_row.idx,
		pair_row.get(f"{gl_side}_account"),
		pair_row.get(f"{gl_side}_company_amount"),
		pair_row.get(f"{gl_side}_party_type") or None,
		pair_row.get(f"{gl_side}_party") or None,
		bool(pair_row.get("payment_fee")),
	)
	_validate_posting(entry, receipt)
	original_amount = Decimal(str(entry[SOURCE_GL_SIDE[side]]))
	if side == PAYER and pair_row.get("payment_fee"):
		# The Payment fee is part of the payer's bank credit but is not a
		# convertible source amount. Remove its company-currency equivalent.
		operation_type = frappe.db.get_value(RECEIPT_DOCTYPE, receipt, "operation_type")
		if operation_type == "Payment":
			fee_base = _amount(pair_row.get("credit_company_amount")) - _amount(
				pair_row.get("debit_company_amount")
			)
			if fee_base > 0:
				original_amount = max(original_amount - fee_base, Decimal("0"))
	return SourceLeg(
		receipt=receipt,
		posting=entry.voucher_no,
		pair=pair,
		pair_index=cint(pair_row.idx),
		side=side,
		company=entry.company,
		posting_date=entry.posting_date,
		account=entry.account,
		account_currency=entry.account_currency,
		party_type=entry.party_type or None,
		party=entry.party or None,
		original_amount=original_amount,
		account_root_type=frappe.get_cached_value("Account", entry.account, "root_type"),
	)


def assert_no_active_conversions(receipt: str) -> None:
	"""Keep the source document and its ledger untouched while a Conversion depends on it.

	A Conversion depends on the document through its header or through any Leg that
	consumes one of the document's posting units, whatever the Conversion mode.
	"""
	frappe.db.get_value(RECEIPT_DOCTYPE, receipt, "name", for_update=True)
	active = _linked_active_conversions(receipt) or _consuming_active_conversions(receipt)
	if active:
		frappe.throw(
			_("Document {0} has submitted Conversion {1}. Cancel every linked Conversion first.").format(
				receipt, active[0]
			),
			title=_("Document is locked by Conversion"),
		)


def _linked_active_conversions(receipt: str) -> list[str]:
	conversion = frappe.qb.DocType(CONVERSION_DOCTYPE)
	return (
		frappe.qb.from_(conversion)
		.select(conversion.name)
		.where(conversion.source_receipt == receipt)
		.where(conversion.docstatus == 1)
		.limit(1)
		.for_update()
		.run(pluck=True)
	)


def _consuming_active_conversions(receipt: str) -> list[str]:
	conversion = frappe.qb.DocType(CONVERSION_DOCTYPE)
	leg = frappe.qb.DocType(LEG_DOCTYPE)
	posting = frappe.qb.DocType(POSTING_DOCTYPE)
	return (
		frappe.qb.from_(leg)
		.join(conversion)
		.on(leg.parent == conversion.name)
		.join(posting)
		.on(posting.name == leg.source_posting)
		.select(conversion.name)
		.where(leg.parenttype == CONVERSION_DOCTYPE)
		.where(posting.source_document == receipt)
		.where(conversion.docstatus == 1)
		.limit(1)
		.for_update()
		.run(pluck=True)
	)


def _source_gl_entry(
	pair: str,
	gl_side: str,
	pair_index,
	account: str | None = None,
	expected_amount=None,
	party_type: str | None = None,
	party: str | None = None,
	has_fee: bool = False,
) -> frappe._dict:
	filters = {
		"voucher_type": POSTING_DOCTYPE,
		"voucher_detail_no": pair,
		"is_cancelled": 0,
		gl_side: [">", 0],
	}
	if account:
		filters["account"] = account
	entries = frappe.get_all(
		"GL Entry",
		filters=filters,
		fields=[
			"voucher_no",
			"company",
			"posting_date",
			"account",
			"account_currency",
			"party_type",
			"party",
			"debit",
			"credit",
			"remarks",
		],
	)
	if len(entries) > 1 and expected_amount not in (None, ""):
		expected = _amount(expected_amount)
		entries = [entry for entry in entries if _amount(entry.get(gl_side)) == expected]
	if len(entries) > 1 and (party_type or party):
		entries = [
			entry
			for entry in entries
			if (entry.party_type or None) == party_type and (entry.party or None) == party
		]
	if len(entries) > 1 and has_fee:
		# The main row and fee can be identical in account and amount. The fee line
		# carries the posting role marker, so it is removed explicitly; never pick
		# an arbitrary ledger line or add the fee to the source capacity.
		entries = [entry for entry in entries if (entry.get("remarks") or None) != _("Payment Fee")]
	if len(entries) != 1:
		frappe.throw(
			_("Source row {0} needs exactly one active {1} ledger line matching the Pair row; found {2}.").format(
				pair_index, _(gl_side), len(entries)
			)
		)
	return entries[0]


def _amount(value) -> Decimal:
	return Decimal(str(value or 0)).quantize(Decimal("0.000000001"))


def _validate_posting(entry: frappe._dict, receipt: str) -> None:
	posting = frappe.db.get_value(
		POSTING_DOCTYPE, entry.voucher_no, ["source_document", "company", "docstatus"], as_dict=True
	)
	if not posting or cint(posting.docstatus) != 1 or posting.source_document != receipt:
		frappe.throw(_("Source posting {0} is not an active posting of document {1}.").format(entry.voucher_no, receipt))
	if posting.company != entry.company:
		frappe.throw(_("Source posting {0} Company does not match its ledger.").format(entry.voucher_no))
