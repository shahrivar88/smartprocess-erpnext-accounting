"""Balance Conversion: convert a Party's Company-currency balance into one or more targets.

The destination rows are a user-facing child table (``balance_targets``). Submit
allocates every target oldest-first over the shared eligible source capacity and
recreates the audit ``legs`` under backend control. A v0.8.2 single-target draft
or API request still works: its header target is mirrored into one child row on
save, while submitted/cancelled history keeps its original data untouched.
"""

from __future__ import annotations

from decimal import Decimal

import frappe
from frappe import _
from frappe.model.naming import set_new_name
from frappe.utils import cint

from smartprocess_erpnext_accounting.smartprocess_accounting.balance_conversion_sources import (
	BalanceSource,
	BalanceSources,
	balance_conversion_sources,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.decimal_utils import decimal_text, to_decimal
from smartprocess_erpnext_accounting.smartprocess_accounting.posting import PostingLine
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_allocation import ReceiverAllocation
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion import (
	LegPosting,
	has_company_places,
	validate_target,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	OFF_BALANCE_PAIR,
	PAYER,
	RECEIVER,
	SourceLeg,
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

BALANCE_SIDE = {"debit": "Debit", "credit": "Credit"}


class BalanceConversionService:
	def __init__(self, doc, lookups: ReceiptLookups | None = None):
		self.doc = doc
		self.lookups = lookups or ReceiptLookups()
		self.postings: list[LegPosting] = []

	def validate(self, *, for_submit: bool = False) -> None:
		"""Refresh totals; ``for_submit`` locks sources, allocates targets and rebuilds audit Legs."""
		doc = self.doc
		doc.source_receipt = None
		self._validate_header()
		self._backfill_legacy_target()
		targets = self._target_rows()
		picture = self._display_picture() if self.is_off_balance() else self._locked_picture() if for_submit else self._picture()
		self._show(picture)
		total = self._total_amount(targets)
		if not self.is_off_balance():
			if picture is None:
				frappe.throw(_("Source balance could not be read."))
			if total > picture.max_convertible:
				frappe.throw(
					_("Conversion Amount {0} exceeds the maximum convertible amount {1}.").format(
						decimal_text(total), decimal_text(picture.max_convertible)
					)
				)
		self._validate_targets(targets)
		self._set_totals(targets, total, picture)
		doc.set("legs", [])
		self.postings = []
		if for_submit:
			if self.is_off_balance():
				self._build_off_balance_targets(targets)
			else:
				self._build_target_legs(_allocate_targets(picture, targets), targets)

	def posting_lines(self) -> list[PostingLine]:
		return [line for posting in self.postings for line in posting.lines(self.doc)]

	def _validate_header(self) -> None:
		doc = self.doc
		if not doc.company:
			frappe.throw(_("Company is required."))
		self.company_currency = get_company_currency(doc.company)
		doc.source_currency = self.company_currency
		if not (doc.source_party_type and doc.source_party and doc.source_account):
			frappe.throw(_("Source Party Type, Party and Account are required."))
		if not doc.target_currency:
			frappe.throw(_("Target Currency is required."))
		if not self.lookups.is_enabled_currency(doc.target_currency):
			frappe.throw(_("Target Currency {0} is not enabled.").format(doc.target_currency))
		if doc.target_currency == self.company_currency:
			frappe.throw(_("Target Currency must differ from the Company currency {0}.").format(self.company_currency))
		self.company_places = self.lookups.company_precision(self.company_currency)
		self.target_places = self.lookups.amount_precision(doc.target_currency)

	def _backfill_legacy_target(self) -> None:
		"""Mirror a legacy header on draft save or direct submission of a saved draft."""
		doc = self.doc
		if doc.get("balance_targets") or not doc.get("target_account"):
			return
		if doc.docstatus == 1:
			# Frappe sets docstatus before validation, including submissions from a list.
			previous = doc.get_doc_before_save()
			if previous is None or previous.docstatus != 0 or previous.get("balance_targets"):
				return
		elif doc.docstatus != 0:
			return
		doc.append(
			"balance_targets",
			{
				"conversion_amount": doc.get("conversion_amount"),
				"target_rate": doc.get("target_rate"),
				"target_party_type": doc.get("target_party_type"),
				"target_party": doc.get("target_party"),
				"target_account": doc.get("target_account"),
				"company_currency": self.company_currency,
				"target_currency": doc.get("target_currency"),
			},
		)

	def _target_rows(self) -> list:
		rows = [row for row in (self.doc.get("balance_targets") or []) if self._has_target_input(row)]
		if not rows:
			frappe.throw(_("At least one Balance target row is required."))
		return rows

	def _has_target_input(self, row) -> bool:
		fields = (
			"conversion_amount",
			"target_rate",
			"target_amount",
			"target_party_type",
			"target_party",
			"target_account",
		)
		return any(row.get(field) not in (None, "", 0) for field in fields)

	def _validate_targets(self, targets: list) -> None:
		party_entries = [(self.doc.source_party_type, self.doc.source_party, self.company_currency, _("Source Party"))]
		source_type = self.doc.source_party_type or None
		for index, row in enumerate(targets, start=1):
			row.company_currency = self.company_currency
			row.target_currency = self.doc.target_currency
			if row.target_party:
				if not source_type:
					_target_error(index, _("A row without a source Party cannot set a target Party."))
				row.target_party_type = row.target_party_type or source_type
			else:
				row.target_party_type = None
			amount = self._target_amount(row, index)
			rate = self._target_rate(row, index)
			validate_target(
				self.doc.company,
				self.doc.target_currency,
				row,
				lambda message, i=index: _target_error(i, message),
			)
			allocation = ReceiverAllocation(rate, self.target_places, self.company_places)
			total = allocation.total([amount])
			if total <= 0:
				_target_error(index, _("Conversion Amount is too small: the Target Amount rounds to zero."))
			row.target_amount = decimal_text(total)
			party_entries.append(
				(row.target_party_type or None, row.target_party or None, self.doc.target_currency, _("Target Row {0}").format(index))
			)
		assert_one_currency_per_party(party_entries)

	def _target_amount(self, row, index: int) -> Decimal:
		amount = to_decimal(row.get("conversion_amount"), _("Conversion Amount"))
		if amount <= 0:
			_target_error(index, _("Conversion Amount must be greater than zero."))
		if not has_company_places(amount, self.company_places):
			_target_error(index, _("Conversion Amount has more decimals than the Company currency allows."))
		return amount

	def _target_rate(self, row, index: int) -> Decimal:
		rate = to_decimal(row.get("target_rate"), _("Target Rate"))
		if rate <= 0:
			_target_error(index, _("Target Rate must be greater than zero."))
		return rate

	def _total_amount(self, targets: list) -> Decimal:
		total = Decimal("0")
		for row in targets:
			value = row.get("conversion_amount")
			if value not in (None, ""):
				total += to_decimal(value, _("Conversion Amount"))
		return total

	def _set_totals(self, targets: list, total: Decimal, picture: BalanceSources | None) -> None:
		doc = self.doc
		target_total = sum((Decimal(str(row.target_amount)) for row in targets), Decimal("0"))
		doc.conversion_amount = decimal_text(total)
		doc.target_amount = decimal_text(target_total)
		doc.balance_total_amount = decimal_text(total)
		doc.balance_target_total = decimal_text(target_total)
		if self.is_off_balance() or picture is None:
			doc.balance_remaining = None
		else:
			doc.balance_remaining = decimal_text(max(picture.max_convertible - total, Decimal("0")))
		if len(targets) == 1:
			row = targets[0]
			doc.target_rate = row.target_rate
			doc.target_party_type = row.target_party_type or None
			doc.target_party = row.target_party or None
			doc.target_account = row.target_account
		else:
			# Legacy header fields mirror one target only; multiple targets live in the table.
			doc.target_rate = 0
			doc.target_party_type = None
			doc.target_party = None
			doc.target_account = None

	def _picture(self, *, lock: bool = False) -> BalanceSources:
		doc = self.doc
		return balance_conversion_sources(
			doc.company, doc.source_party_type, doc.source_party, doc.source_account, doc.posting_date, lock=lock
		)

	def _locked_picture(self) -> BalanceSources:
		"""Lock every source document in name order and the Party, then read the ledger again."""
		locked = _lock_receipts(self._picture(), set())
		frappe.db.get_value(self.doc.source_party_type, self.doc.source_party, "name", for_update=True)
		picture = self._picture(lock=True)
		while _unlocked_receipts(picture, locked):
			_lock_receipts(picture, locked)
			picture = self._picture(lock=True)
		return picture

	def _show(self, picture: BalanceSources | None) -> None:
		if picture is None:
			self.doc.update({"as_of_balance": None, "balance_side": "", "max_convertible": None})
			return
		self.doc.update(
			{
				"as_of_balance": decimal_text(abs(picture.as_of_balance)),
				"balance_side": BALANCE_SIDE.get(picture.side),
				"max_convertible": decimal_text(picture.max_convertible),
			}
		)

	def is_off_balance(self) -> bool:
		return bool(cint(self.doc.get("off_balance_conversion")))

	def _display_picture(self):
		"""Balance is informational for off-balance; a ledger problem must not block posting."""
		try:
			return self._picture()
		except frappe.ValidationError:
			return None

	def _build_target_legs(self, allocations: list[tuple], targets: list) -> None:
		for row, source_allocations in allocations:
			index = cint(row.idx) or 1
			rate = self._target_rate(row, index)
			allocation = ReceiverAllocation(rate, self.target_places, self.company_places)
			shares = allocation.shares([base for _source, base in source_allocations])
			for (balance_source, base), share in zip(source_allocations, shares, strict=True):
				if share.amount <= 0:
					_target_error(
						index,
						_("The allocation is too small: its Target Amount rounds to zero. Change the amount."),
					)
				if share.rate is None:
					_target_error(index, _("No exchange rate can reproduce the exact Company-currency amount."))
				from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
					assert_effective_exchange_rate,
				)

				assert_effective_exchange_rate(base, share, self.company_places, label=_("Target row {0}").format(index))
				leg = self.doc.append("legs", self._leg_values(balance_source, base, rate, share, row))
				set_new_name(leg)
				self.postings.append(LegPosting(leg, balance_source.source, base, share.amount, share.rate))

	def _off_balance_source(self) -> SourceLeg:
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
			assert_ledger_account_safe,
		)

		doc = self.doc
		choice = doc.get("off_balance_side")
		if choice not in BALANCE_SIDE.values():
			frappe.throw(_("Conversion Type is required."))
		account = validate_account(doc.source_account, doc.company)
		if account.account_currency != self.company_currency:
			frappe.throw(_("Source Account must be in the Company currency {0}.").format(self.company_currency))
		assert_ledger_account_safe(
			doc.company,
			doc.source_account,
			party_type=doc.source_party_type,
			party=doc.source_party,
			currency=self.company_currency,
			master_type=account.account_type,
			label=_("Source Account"),
		)
		validate_party(doc.source_party_type, doc.source_party, account.account_type)
		validate_party_ledger_currency(doc.source_party_type, doc.source_party, doc.company, self.company_currency)
		return SourceLeg(
			receipt="",
			posting="",
			pair=OFF_BALANCE_PAIR,
			pair_index=0,
			side=RECEIVER if choice == "Debit" else PAYER,
			company=doc.company,
			posting_date=doc.posting_date,
			account=doc.source_account,
			account_currency=account.account_currency,
			party_type=doc.source_party_type,
			party=doc.source_party,
			original_amount=Decimal("0"),
		)

	def _build_off_balance_targets(self, targets: list) -> None:
		source = self._off_balance_source()
		frappe.db.get_value(self.doc.source_party_type, self.doc.source_party, "name", for_update=True)
		for row in targets:
			index = cint(row.idx) or 1
			amount = self._target_amount(row, index)
			rate = self._target_rate(row, index)
			allocation = ReceiverAllocation(rate, self.target_places, self.company_places)
			(share,) = allocation.shares([amount])
			if share.amount <= 0:
				_target_error(index, _("Conversion Amount is too small: the Target Amount rounds to zero."))
			if share.rate is None:
				_target_error(index, _("No exchange rate can reproduce the exact Company-currency amount."))
			from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
				assert_effective_exchange_rate,
			)

			assert_effective_exchange_rate(amount, share, self.company_places, label=_("Target row {0}").format(index))
			leg = self.doc.append("legs", self._off_balance_leg_values(source, amount, rate, share, row))
			set_new_name(leg)
			self.postings.append(LegPosting(leg, source, amount, share.amount, share.rate))

	def _off_balance_leg_values(self, source: SourceLeg, base: Decimal, rate: Decimal, share, target) -> dict:
		doc = self.doc
		return {
			"source_pair": source.pair,
			"source_side": source.side,
			"source_posting": None,
			"source_voucher_type": source.voucher_type,
			"source_account": source.account,
			"source_party_type": source.party_type,
			"source_party": source.party,
			"company_currency": self.company_currency,
			"original_amount": doc.as_of_balance,
			"already_converted": 0,
			"remaining_amount": decimal_text(base),
			"conversion_amount": decimal_text(base),
			"target_rate": decimal_text(rate),
			"target_currency": doc.target_currency,
			"target_party_type": target.target_party_type or None,
			"target_party": target.target_party or None,
			"target_account": target.target_account,
			"target_amount": decimal_text(share.amount),
			"posting_exchange_rate": decimal_text(share.rate),
			"posted_base_amount": decimal_text(base),
			"balance_target_idx": cint(target.idx),
		}

	def _leg_values(self, balance_source: BalanceSource, base: Decimal, rate: Decimal, share, target) -> dict:
		doc, source, consumption = self.doc, balance_source.source, balance_source.consumption
		return {
			"source_pair": source.pair,
			"source_side": source.side,
			"source_posting": source.posting,
			"source_voucher_type": source.voucher_type,
			"source_account": source.account,
			"source_party_type": source.party_type,
			"source_party": source.party,
			"company_currency": self.company_currency,
			"original_amount": decimal_text(consumption.original),
			"already_converted": decimal_text(consumption.converted),
			"remaining_amount": decimal_text(consumption.remaining),
			"conversion_amount": decimal_text(base),
			"target_rate": decimal_text(rate),
			"target_currency": doc.target_currency,
			"target_party_type": target.target_party_type or None,
			"target_party": target.target_party or None,
			"target_account": target.target_account,
			"target_amount": decimal_text(share.amount),
			"posting_exchange_rate": decimal_text(share.rate),
			"posted_base_amount": decimal_text(base),
			"balance_target_idx": cint(target.idx),
		}


def _target_error(index: int, message: str) -> None:
	frappe.throw(_("Target row {0}: {1}").format(index, message))


def _allocate_targets(picture: BalanceSources, targets: list) -> list[tuple]:
	"""Allocate every target oldest-first over the shared eligible source capacity."""
	available = [[source, source.convertible] for source in picture.eligible()]
	cursor = 0
	allocations = []
	for target in targets:
		need = Decimal(str(target.conversion_amount))
		rows = []
		while need > 0:
			while cursor < len(available) and available[cursor][1] <= 0:
				cursor += 1
			if cursor >= len(available):
				frappe.throw(_("Conversion Amount is no longer available in the eligible sources."))
			source, left = available[cursor]
			take = min(need, left)
			rows.append((source, take))
			available[cursor][1] = left - take
			need -= take
		allocations.append((target, rows))
	return allocations


def _unlocked_receipts(picture: BalanceSources, locked: set[str]) -> list[str]:
	return sorted({source.source.receipt for source in picture.eligible()} - locked)


def _lock_receipts(picture: BalanceSources, locked: set[str]) -> set[str]:
	"""Locks in name order, the same order every Balance Conversion uses."""
	for receipt in _unlocked_receipts(picture, locked):
		lock_source_receipt(receipt)
		locked.add(receipt)
	return locked
