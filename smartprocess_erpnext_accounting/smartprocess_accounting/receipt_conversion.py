"""Source-document Company-currency -> foreign-currency conversion.

The source may be a submitted Receipt, Payment or Transfer. The same source row
side can appear on several Legs, which splits its convertible amount across
several target rows; the legs together may never exceed the remaining amount.

Every positive leg posts its own balanced Pair through the shared posting engine:
one source reversal line, linked to the source posting unit so the Party Ledger
nets it against the original entry, and one target line in the target currency.
A zero leg stays on the document as information and posts nothing.

``target_rate`` is the user's business rate and is never changed. When the
rounded target amount cannot reproduce the base amount at that rate, the hidden
``posting_exchange_rate`` carries the effective rate that does.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import frappe
from frappe import _
from frappe.model.naming import set_new_name
from frappe.utils import cint, getdate

from smartprocess_erpnext_accounting.smartprocess_accounting.conversion_consumption import source_consumption
from smartprocess_erpnext_accounting.smartprocess_accounting.decimal_utils import decimal_text, to_decimal
from smartprocess_erpnext_accounting.smartprocess_accounting.posting import PostingLine
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_allocation import ReceiverAllocation
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	BALANCE_MODE,
	LEG_DOCTYPE,
	PAYER,
	POSTING_DOCTYPE,
	RECEIVER,
	SourceLeg,
	load_source_leg,
	load_source_receipt,
	lock_source_receipt,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_lookups import ReceiptLookups
from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import (
	assert_one_currency_per_party,
	get_company_currency,
	validate_account,
	validate_party,
	validate_party_ledger_currency,
)


def target_share(amount: Decimal, rate: Decimal, target_places: int, company_places: int):
	"""The single rounding rule shared by submit and the form preview."""
	return ReceiverAllocation(rate, target_places, company_places).shares([amount])[0]


def has_company_places(amount: Decimal, company_places: int) -> bool:
	return amount == amount.quantize(Decimal("1").scaleb(-company_places))


@dataclass(frozen=True)
class LegPosting:
	leg: object
	source: SourceLeg
	base_amount: Decimal
	target_amount: Decimal
	posting_rate: Decimal

	def lines(self, doc) -> list[PostingLine]:
		leg, source = self.leg, self.source
		common = {
			"pair_number": leg.idx,
			"voucher_detail_no": leg.name,
			"posting_date": getdate(doc.posting_date),
			"company_amount": self.base_amount,
			"remarks": doc.remarks or self.narration(doc),
		}
		reversal = PostingLine(
			**common,
			side=source.reversal_side,
			account=source.account,
			account_currency=source.account_currency,
			party_type=source.party_type,
			party=source.party,
			amount=self.base_amount,
			exchange_rate=Decimal("1"),
			against=leg.target_account,
			against_voucher_type=source.voucher_type if source.posting else None,
			against_voucher=source.posting or None,
		)
		target = PostingLine(
			**common,
			side=source.gl_side,
			account=leg.target_account,
			account_currency=doc.target_currency,
			party_type=leg.target_party_type or None,
			party=leg.target_party or None,
			amount=self.target_amount,
			exchange_rate=self.posting_rate,
			against=source.account,
		)
		return [reversal, target]

	def narration(self, doc) -> str:
		"""Default GL remarks naming the real source: one Receipt row, or one allocation of a Party balance."""
		source = self.source
		if doc.conversion_mode == BALANCE_MODE and not source.posting:
			return _("Off-balance Conversion of {0} {1} · {2} · {3}").format(
				_(source.party_type), source.party, source.account, _(source.side)
			)
		if doc.conversion_mode == BALANCE_MODE:
			return _("Balance Conversion of {0} {1} · {2} · Source {3} Row {4} · {5}").format(
				_(source.party_type), source.party, source.account, source.posting, source.pair_index, _(source.side)
			)
		return _("Conversion of {0} · Row {1} · {2}").format(source.receipt, source.pair_index, _(source.side))


class ReceiptConversionService:
	def __init__(self, doc, lookups: ReceiptLookups | None = None):
		self.doc = doc
		self.lookups = lookups or ReceiptLookups()
		self.postings: list[LegPosting] = []

	def validate(self, *, for_submit: bool = False) -> None:
		"""Recompute every leg from GL; ``for_submit`` locks the source document first.

		New drafts keep their user input in the two side tables. Their audit ``legs``
		are rebuilt from that input. A legacy draft, or an old API caller, still has
		only ``legs``; that table remains the input and is used as-is.
		"""
		doc = self.doc
		receipt = load_source_receipt(doc.source_receipt)
		if for_submit:
			lock_source_receipt(receipt.name)
		self._validate_header(receipt)
		inputs = self._input_rows()
		use_inputs = bool(inputs) or bool(cint(doc.get("conversion_rows_mode")))
		rows = inputs if use_inputs else list(doc.get("legs") or [])
		if not rows:
			frappe.throw(_("At least one Conversion row is required."))
		if use_inputs:
			doc.conversion_rows_mode = 1
		self._apply_common_rate(rows)
		party_entries = []
		self.postings = []
		requested: dict[tuple, Decimal] = {}
		prepared = []
		for leg in rows:
			source = load_source_leg(receipt.name, leg.source_pair, leg.source_side)
			amount, remaining = self._apply_source(leg, source, lock=for_submit)
			key = (source.posting, source.pair, source.side)
			requested[key] = requested.get(key, Decimal("0")) + amount
			if requested[key] > remaining:
				_leg_error(
					leg,
					_("Conversion Amount {0} for this source row exceeds the remaining amount {1}.").format(
						decimal_text(requested[key]), decimal_text(remaining)
					),
				)
			share = self._apply_target(leg, source, amount, party_entries, strict=use_inputs)
			prepared.append((leg, source, amount, share))
		assert_one_currency_per_party(party_entries)
		if use_inputs:
			self._rebuild_legs(prepared)
			self.postings = [
				LegPosting(audit, source, amount, share.amount, share.rate)
				for (_row, source, amount, share), audit in zip(prepared, doc.legs, strict=True)
				if share is not None
			]
		else:
			self.postings = [
				LegPosting(leg, source, amount, share.amount, share.rate)
				for leg, source, amount, share in prepared
				if share is not None
			]
		if for_submit and not self.postings:
			frappe.throw(_("At least one leg needs a Conversion Amount greater than zero."))

	def posting_lines(self) -> list[PostingLine]:
		return [line for posting in self.postings for line in posting.lines(self.doc)]

	def _validate_header(self, receipt) -> None:
		doc = self.doc
		if doc.company and doc.company != receipt.company:
			frappe.throw(_("Company must match the source document Company {0}.").format(receipt.company))
		doc.company = receipt.company
		self.company_currency = get_company_currency(doc.company)
		if not doc.target_currency:
			frappe.throw(_("Target Currency is required."))
		if not self.lookups.is_enabled_currency(doc.target_currency):
			frappe.throw(_("Target Currency {0} is not enabled.").format(doc.target_currency))
		if doc.target_currency == self.company_currency:
			frappe.throw(_("Target Currency must differ from the Company currency {0}.").format(self.company_currency))
		if not doc.posting_date:
			frappe.throw(_("Posting Date is required."))
		self.company_places = self.lookups.company_precision(self.company_currency)
		self.target_places = self.lookups.amount_precision(doc.target_currency)

	def _apply_common_rate(self, rows) -> None:
		"""Copy the header business rate onto every leg; the posting rate stays per leg."""
		doc = self.doc
		if not cint(doc.get("use_common_rate")):
			doc.common_target_rate = None
			return
		rate = doc.get("common_target_rate")
		if to_decimal(rate, _("Common Exchange Rate")) <= 0:
			frappe.throw(_("Common Exchange Rate must be greater than zero."))
		for leg in rows:
			leg.target_rate = rate

	def _input_rows(self) -> list:
		"""Rows from the two side tables; the table decides the source side."""
		doc = self.doc
		rows = []
		for table, side in (("payer_rows", PAYER), ("receiver_rows", RECEIVER)):
			for row in doc.get(table) or []:
				if not row.get("source_pair"):
					continue
				row.source_side = side
				rows.append(row)
		return rows

	def _rebuild_legs(self, prepared: list) -> None:
		"""Mirror the user input into the backend-owned audit legs, one row at a time."""
		doc = self.doc
		doc.set("legs", [])
		for row, _source, _amount, _share in prepared:
			values = {}
			for field in frappe.get_meta(LEG_DOCTYPE).fields:
				if field.fieldtype in ("Section Break", "Column Break", "Button"):
					continue
				values[field.fieldname] = row.get(field.fieldname)
			leg = doc.append("legs", values)
			set_new_name(leg)

	def _apply_source(self, leg, source: SourceLeg, *, lock: bool) -> tuple[Decimal, Decimal]:
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
			assert_ledger_account_safe,
		)

		doc = self.doc
		if source.company != doc.company:
			_leg_error(leg, _("Source ledger Company does not match the Conversion Company."))
		if source.account_currency != self.company_currency:
			_leg_error(leg, _("Only Company-currency ({0}) source sides can be converted.").format(self.company_currency))
		assert_ledger_account_safe(
			source.company,
			source.account,
			party_type=source.party_type,
			party=source.party,
			currency=source.account_currency,
			label=_("Source Account"),
		)
		if getdate(doc.posting_date) < getdate(source.posting_date):
			_leg_error(leg, _("Posting Date cannot be before the source posting date {0}.").format(source.posting_date))
		consumption = source_consumption(source, lock=lock)
		already, remaining = consumption.converted, consumption.remaining
		amount = self._conversion_amount(leg)
		if amount > remaining:
			_leg_error(
				leg,
				_("Conversion Amount {0} exceeds the remaining amount {1}.").format(
					decimal_text(amount), decimal_text(remaining)
				),
			)
		leg.update(
			{
				"source_posting": source.posting,
				"source_voucher_type": source.voucher_type,
				"source_account": source.account,
				"source_party_type": source.party_type,
				"source_party": source.party,
				"company_currency": self.company_currency,
				"original_amount": decimal_text(source.original_amount),
				"already_converted": decimal_text(already),
				"remaining_amount": decimal_text(remaining),
			}
		)
		return amount, remaining

	def _apply_target(self, leg, source: SourceLeg, amount: Decimal, party_entries: list, *, strict: bool):
		doc = self.doc
		leg.target_currency = doc.target_currency
		if strict:
			source_type = source.party_type or None
			if leg.target_party:
				if not source_type:
					_leg_error(leg, _("A row without a source Party cannot set a target Party."))
				leg.target_party_type = leg.target_party_type or source_type
			else:
				leg.target_party_type = None
		party_entries.append((source.party_type, source.party, source.account_currency, _("Leg {0}").format(leg.idx)))
		if amount == 0:
			leg.update({"target_amount": 0, "posting_exchange_rate": 0, "posted_base_amount": 0})
			return None
		self._validate_target_account(leg)
		party_entries.append((leg.target_party_type, leg.target_party, doc.target_currency, _("Leg {0}").format(leg.idx)))
		rate = to_decimal(leg.target_rate, _("Target Rate"))
		if rate <= 0:
			_leg_error(leg, _("Target Rate must be greater than zero."))
		share = target_share(amount, rate, self.target_places, self.company_places)
		if share.amount <= 0:
			_leg_error(leg, _("Conversion Amount is too small: the Target Amount rounds to zero."))
		if share.rate is None:
			_leg_error(leg, _("No exchange rate can reproduce the exact Company-currency amount."))
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
			assert_effective_exchange_rate,
		)

		assert_effective_exchange_rate(amount, share, self.company_places, label=_("Leg {0}").format(leg.idx))
		leg.update(
			{
				"target_amount": decimal_text(share.amount),
				"posting_exchange_rate": decimal_text(share.rate),
				"posted_base_amount": decimal_text(amount),
			}
		)
		return share

	def _validate_target_account(self, leg) -> None:
		validate_target(self.doc.company, self.doc.target_currency, leg, lambda message: _leg_error(leg, message))

	def _conversion_amount(self, leg) -> Decimal:
		amount = to_decimal(leg.conversion_amount, _("Conversion Amount"))
		if amount < 0:
			_leg_error(leg, _("Conversion Amount cannot be negative."))
		if not has_company_places(amount, self.company_places):
			_leg_error(leg, _("Conversion Amount has more decimals than the Company currency allows."))
		return amount


def validate_target(company: str, target_currency: str, row, fail) -> None:
	"""Target Account and optional Party of a Leg or a Balance header, in the Target Currency."""
	from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
		assert_ledger_account_safe,
	)

	if not row.target_account:
		fail(_("Target Account is required."))
	account = validate_account(row.target_account, company)
	if account.account_currency != target_currency:
		fail(
			_("Target Account currency {0} must be the Target Currency {1}.").format(
				account.account_currency, target_currency
			)
		)
	party_type, party = row.target_party_type or None, row.target_party or None
	try:
		assert_ledger_account_safe(
			company,
			row.target_account,
			party_type=party_type,
			party=party,
			currency=target_currency,
			master_type=account.account_type,
			label=_("Target Account"),
		)
	except frappe.ValidationError as error:
		fail(str(error))
	validate_party(party_type, party, account.account_type)
	validate_party_ledger_currency(party_type, party, company, target_currency)


def _leg_error(leg, message: str) -> None:
	frappe.throw(_("Leg {0}: {1}").format(leg.idx, message))
