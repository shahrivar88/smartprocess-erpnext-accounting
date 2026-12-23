"""One remaining amount per conversion source, shared by every Conversion mode.

A source is one posted Receipt, Payment or Transfer Pair side, keyed by
``(source_posting, source_pair, source_side)``. Every Conversion stores that key
on its Leg rows: a source-linked Conversion has one Leg per offered side, and a
Balance Conversion has one Leg per allocated source. One source key may appear on
several Legs when its amount is split across several target rows. Consumption is counted per key from the posted ledger,
never from the Conversion header, so a source drawn by both modes has one remaining
amount and can never be converted twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import frappe
from frappe import _
from frappe.query_builder.functions import Sum

from smartprocess_erpnext_accounting.smartprocess_accounting.decimal_utils import decimal_text
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	CONVERSION_DOCTYPE,
	LEG_DOCTYPE,
	POSTING_DOCTYPE,
	SourceLeg,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import (
	JOURNAL_ENTRY_DOCTYPE,
	LINK_DOCTYPE,
	PAYMENT_ENTRY_DOCTYPE,
)


@dataclass(frozen=True)
class SourceConsumption:
	original: Decimal
	converted: Decimal

	@property
	def remaining(self) -> Decimal:
		return self.original - self.converted


def source_consumption(source: SourceLeg, *, lock: bool = False) -> SourceConsumption:
	"""Original, converted and remaining base amount of one source key."""
	consumption = SourceConsumption(source.original_amount, converted_amount(source, lock=lock))
	if consumption.converted < 0 or consumption.remaining < 0:
		frappe.throw(
			_("Source row {0} {1}: converted amount {2} is outside the source amount {3}. The ledger needs review.").format(
				source.pair_index, _(source.side), decimal_text(consumption.converted), decimal_text(consumption.original)
			)
		)
	return consumption


def converted_amount(source: SourceLeg, *, lock: bool = False) -> Decimal:
	"""Net base amount reversed from this source key by every submitted Conversion.

	Cancelled Conversions add nothing: their GL is ``is_cancelled``. ``lock`` makes
	it a locking read, so it sees the latest committed Conversion even when this
	transaction's snapshot is older. Both legacy Posting-unit conversions and native
	Journal Entry conversions are counted by the same source key.
	"""
	if not source.posting:
		return Decimal("0")
	gle = frappe.qb.DocType("GL Entry")
	leg = frappe.qb.DocType(LEG_DOCTYPE)
	legacy = (
		frappe.qb.from_(gle)
		.join(leg)
		.on((gle.voucher_detail_no == leg.name) & (gle.voucher_no == leg.parent))
		.select(Sum(_gl_column(gle, source.reversal_side) - _gl_column(gle, source.gl_side)))
		.where(gle.voucher_type == CONVERSION_DOCTYPE)
		.where(leg.parenttype == CONVERSION_DOCTYPE)
		.where(gle.against_voucher_type == source.voucher_type)
		.where(gle.against_voucher == source.posting)
		.where(gle.account == source.account)
		.where(gle.is_cancelled == 0)
		.where(leg.source_posting == source.posting)
		.where(leg.source_pair == source.pair)
		.where(leg.source_side == source.side)
	)
	link = frappe.qb.DocType(LINK_DOCTYPE)
	native = (
		frappe.qb.from_(gle)
		.join(link)
		.on(
			(gle.voucher_type == link.native_doctype)
			& (gle.voucher_no == link.native_name)
			& (gle.voucher_detail_no == link.native_detail_no)
		)
		.join(leg)
		.on(
			(link.source_doctype == CONVERSION_DOCTYPE)
			& (link.source_name == leg.parent)
			& (link.source_row == leg.name)
		)
		.select(Sum(_gl_column(gle, source.reversal_side) - _gl_column(gle, source.gl_side)))
		.where(link.native_doctype.isin([JOURNAL_ENTRY_DOCTYPE, PAYMENT_ENTRY_DOCTYPE]))
		.where(link.source_side == source.reversal_side)
		.where(leg.parenttype == CONVERSION_DOCTYPE)
		.where(gle.account == source.account)
		.where(gle.is_cancelled == 0)
		.where(leg.source_posting == source.posting)
		.where(leg.source_pair == source.pair)
		.where(leg.source_side == source.side)
	)
	if lock:
		legacy = legacy.for_update()
		native = native.for_update()
	legacy_amount = Decimal(str(legacy.run()[0][0] or 0))
	native_amount = Decimal(str(native.run()[0][0] or 0))
	return legacy_amount + native_amount


def _gl_column(gle, side: str):
	return gle.debit if side == "debit" else gle.credit
