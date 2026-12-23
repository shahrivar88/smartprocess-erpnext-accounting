"""Read-only source picture of a Party balance for the Balance Conversion (phase 1).

Nothing posts here. The Party balance comes from GL, its open items from the
Payment Ledger. An open item can be consumed only when it is a SmartProcess Receipt, Payment or Transfer
posting unit on the net balance side whose open amount maps to exactly one source
key ``(source_posting, source_pair, source_side)``. Everything else still counts in
the balance but never in the maximum convertible amount.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import frappe
from frappe import _
from frappe.query_builder.functions import Min, Sum
from frappe.utils import getdate, today

from smartprocess_erpnext_accounting.smartprocess_accounting.conversion_consumption import (
	SourceConsumption,
	source_consumption,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.posting import FLOW_OPERATIONS
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	PAYER,
	POSTING_DOCTYPE,
	RECEIPT_DOCTYPE,
	RECEIVER,
	SourceLeg,
	load_source_leg,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_lookups import ReceiptLookups
from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import (
	get_company_currency,
	validate_account,
	validate_party,
	validate_party_ledger_currency,
)


@dataclass(frozen=True)
class LedgerKey:
	company: str
	account: str
	party_type: str
	party: str
	as_of: object
	lock: bool = False


@dataclass(frozen=True)
class OpenItem:
	voucher_type: str
	voucher_no: str
	posting_date: object
	amount: Decimal  # GL direction: debit minus credit


@dataclass(frozen=True)
class PostingRows:
	receipt: str
	rows: list


@dataclass(frozen=True)
class BalanceSource:
	item: OpenItem
	source: SourceLeg | None
	convertible: Decimal
	reason: str | None
	consumption: SourceConsumption | None = None


@dataclass(frozen=True)
class BalanceSources:
	as_of_balance: Decimal  # GL direction: debit minus credit
	max_convertible: Decimal
	sources: list[BalanceSource]

	@property
	def side(self) -> str | None:
		return _side(self.as_of_balance)

	@property
	def source_side(self) -> str | None:
		"""Source side of the consumable rows: a credit balance comes from Payer rows."""
		return {"credit": PAYER, "debit": RECEIVER}.get(self.side)

	def eligible(self) -> list[BalanceSource]:
		return [source for source in self.sources if source.convertible > 0]


def balance_conversion_sources(
	company: str, party_type: str, party: str, account: str, posting_date=None, *, lock: bool = False
) -> BalanceSources:
	"""Balance, maximum convertible amount and every open item with its eligibility.

	``lock`` turns every ledger read into a locking read, so a Submit sees the latest
	committed ledger after it has locked the source documents.
	"""
	key = LedgerKey(company, account, party_type, party, _phase_one_date(posting_date), lock)
	account_type, places = _validate_source(key)
	balance = _round(_gl_balance(key), places)
	items = _open_items(key, account_type, places)
	current = _open_items_now(key, account_type, places)
	if sum((item.amount for item in items), Decimal("0")) != balance:
		frappe.throw(_("Payment Ledger does not match General Ledger for this Party and Account. The ledger needs review."))
	postings = _posting_rows(key, [item.voucher_no for item in items if item.voucher_type == POSTING_DOCTYPE])
	sources = [
		_classify(key, item, balance, postings.get(item.voucher_no), current.get((item.voucher_type, item.voucher_no), Decimal("0")))
		for item in items
	]
	eligible = sum((source.convertible for source in sources), Decimal("0"))
	return BalanceSources(balance, min(abs(balance), eligible), sources)


def _phase_one_date(posting_date):
	"""A conversion may be backdated, but never post into the future.

	A historical conversion may only consume credit that is still open today;
	that is enforced by ``_open_items_now`` in ``_classify``.
	"""
	date = getdate(posting_date or today())
	if date > getdate(today()):
		frappe.throw(_("Balance Conversion cannot use a future posting date."))
	return date


def _validate_source(key: LedgerKey) -> tuple[str, int]:
	from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.conversion_guard import (
		assert_ledger_account_safe,
	)

	company_currency = get_company_currency(key.company)
	account = validate_account(key.account, key.company)
	if account.account_currency != company_currency:
		frappe.throw(_("Source Account must be in the Company currency {0}.").format(company_currency))
	assert_ledger_account_safe(
		key.company,
		key.account,
		party_type=key.party_type,
		party=key.party,
		currency=company_currency,
		master_type=account.account_type,
		label=_("Source Account"),
	)
	validate_party(key.party_type, key.party, account.account_type)
	validate_party_ledger_currency(key.party_type, key.party, key.company, company_currency)
	return account.account_type, ReceiptLookups().company_precision(company_currency)


def _gl_balance(key: LedgerKey) -> Decimal:
	gle = frappe.qb.DocType("GL Entry")
	query = (
		frappe.qb.from_(gle)
		.select(Sum(gle.debit - gle.credit))
		.where(gle.company == key.company)
		.where(gle.account == key.account)
		.where(gle.party_type == key.party_type)
		.where(gle.party == key.party)
		.where(gle.is_cancelled == 0)
		.where(gle.posting_date <= key.as_of)
	)
	if key.lock:
		query = query.for_update()
	return Decimal(str(query.run()[0][0] or 0))


def _open_items(key: LedgerKey, account_type: str, places: int) -> list[OpenItem]:
	"""Payment Ledger open amount per voucher, oldest first (GL debit-positive)."""
	ple = frappe.qb.DocType("Payment Ledger Entry")
	query = (
		frappe.qb.from_(ple)
		.select(
			ple.account_type,
			ple.against_voucher_type,
			ple.against_voucher_no,
			Sum(ple.amount).as_("amount"),
			Min(ple.posting_date).as_("posting_date"),
			Min(ple.creation).as_("creation"),
		)
		.where(ple.delinked == 0)
		.where(ple.company == key.company)
		.where(ple.account == key.account)
		.where(ple.party_type == key.party_type)
		.where(ple.party == key.party)
		.where(ple.posting_date <= key.as_of)
		.groupby(ple.account_type, ple.against_voucher_type, ple.against_voucher_no)
	)
	rows = (query.for_update() if key.lock else query).run(as_dict=True)
	grouped = {}
	for row in rows:
		canonical = _canonical_open_amount(row, account_type, key)
		group = grouped.setdefault(
			(row.against_voucher_type, row.against_voucher_no),
			{"amount": Decimal("0"), "posting_date": row.posting_date, "creation": row.creation},
		)
		group["amount"] += canonical
		if row.posting_date and (group["posting_date"] is None or row.posting_date < group["posting_date"]):
			group["posting_date"] = row.posting_date
		if row.creation and (group["creation"] is None or row.creation < group["creation"]):
			group["creation"] = row.creation
	ordered = sorted(
		grouped.items(), key=lambda item: (item[1]["posting_date"], item[1]["creation"], item[0][1])
	)
	items = [
		OpenItem(voucher_type, voucher_no, values["posting_date"], _round(values["amount"], places))
		for (voucher_type, voucher_no), values in ordered
	]
	return [item for item in items if item.amount]


def _open_items_now(key: LedgerKey, account_type: str, places: int) -> dict:
	"""Current open amount per source, so a source settled later is never reused historically."""
	ple = frappe.qb.DocType("Payment Ledger Entry")
	query = (
		frappe.qb.from_(ple)
		.select(
			ple.account_type,
			ple.against_voucher_type,
			ple.against_voucher_no,
			Sum(ple.amount).as_("amount"),
		)
		.where(ple.delinked == 0)
		.where(ple.company == key.company)
		.where(ple.account == key.account)
		.where(ple.party_type == key.party_type)
		.where(ple.party == key.party)
		.groupby(ple.account_type, ple.against_voucher_type, ple.against_voucher_no)
	)
	rows = (query.for_update() if key.lock else query).run(as_dict=True)
	amounts = {}
	for row in rows:
		canonical = _canonical_open_amount(row, account_type, key)
		target = (row.against_voucher_type, row.against_voucher_no)
		amounts[target] = amounts.get(target, Decimal("0")) + canonical
	return {target: _round(amount, places) for target, amount in amounts.items()}


def _canonical_open_amount(row, account_type: str, key: LedgerKey) -> Decimal:
	stored_type = row.account_type
	if stored_type not in ("Receivable", "Payable") or stored_type != account_type:
		frappe.throw(
			_(
				"حساب «{0}» سابقه دفتر پرداخت با نوع ذخیره‌شده «{1}» دارد که با نوع فعلی «{2}» سازگار نیست؛ "
				"تبدیل مانده ایمن نیست تا زمانی که گزارش سلامت حسابداری بررسی شود. "
				"Account {0} has stored Payment Ledger account type {1} inconsistent with current type {2}; "
				"balance conversion is blocked until the accounting health check is reviewed."
			).format(key.account, stored_type or "—", account_type or "—")
		)
	sign = Decimal("1") if stored_type == "Receivable" else Decimal("-1")
	return Decimal(str(row.amount or 0)) * sign


def _posting_rows(key: LedgerKey, postings: list[str]) -> dict[str, PostingRows]:
	"""Active Party lines of each submitted Receipt, Payment or Transfer posting unit."""
	if not postings:
		return {}
	receipts = dict(
		frappe.get_all(
			POSTING_DOCTYPE,
			filters={"name": ["in", postings], "docstatus": 1, "company": key.company},
			fields=["name", "source_document"],
			as_list=True,
		)
	)
	if receipts:
		kept = set(
			frappe.get_all(
				RECEIPT_DOCTYPE,
				filters={
					"name": ["in", list(set(receipts.values()))],
					"company": key.company,
					"operation_type": ["in", FLOW_OPERATIONS],
				},
				pluck="name",
			)
		)
		receipts = {posting: receipt for posting, receipt in receipts.items() if receipt in kept}
	if not receipts:
		return {}
	found = {name: PostingRows(receipt, []) for name, receipt in receipts.items()}
	for row in frappe.get_all(
		"GL Entry",
		filters=_gl_filters(key) | {"voucher_type": POSTING_DOCTYPE, "voucher_no": ["in", list(receipts)]},
		fields=["voucher_no", "voucher_detail_no", "debit", "credit"],
	):
		found[row.voucher_no].rows.append(row)
	return found


def _classify(
	key: LedgerKey, item: OpenItem, balance: Decimal, posting: PostingRows | None, current_amount: Decimal
) -> BalanceSource:
	from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import NATIVE_DOCTYPES

	if item.voucher_type == POSTING_DOCTYPE:
		if posting is None:
			return _not_eligible(item, _("Only SmartProcess Receipt, Payment and Transfer postings can be converted for now."))
		rows = posting.rows if posting else []
		if not rows:
			return _not_eligible(item, _("Source posting has no active row for this Party and Account."))
		if len(rows) > 1:
			return _not_eligible(
				item, _("Source posting contains multiple matching accounting rows and cannot yet be allocated safely.")
			)
		row = rows[0]
		row_side = _side(Decimal(str(row.debit)) - Decimal(str(row.credit)))
		if row_side != _side(item.amount):
			return _not_eligible(item, _("Open amount is on the opposite side of its source row."))
		source = load_source_leg(posting.receipt, row.voucher_detail_no, RECEIVER if row_side == "debit" else PAYER)
	elif item.voucher_type in NATIVE_DOCTYPES:
		source = _native_source(key, item)
		if source is None:
			return _not_eligible(item, _("Only SmartProcess Receipt, Payment and Transfer postings can be converted for now."))
	else:
		return _not_eligible(item, _("Only SmartProcess Receipt, Payment and Transfer postings can be converted for now."))
	if _side(item.amount) != _side(balance):
		return _not_eligible(item, _("Open amount is on the opposite side of the net balance."))
	consumption = source_consumption(source, lock=key.lock)
	available = min(abs(item.amount), abs(current_amount))
	if available <= 0:
		return _not_eligible(
			item, _("Source was settled after the conversion date; a historical conversion cannot consume it.")
		)
	convertible = min(available, consumption.remaining)
	if convertible <= 0:
		return BalanceSource(item, source, Decimal("0"), _("Source is already fully converted."), consumption)
	return BalanceSource(item, source, convertible, None, consumption)


def _native_source(key: LedgerKey, item: OpenItem) -> SourceLeg | None:
	"""Resolve a native PE/JE open item back to its SmartProcess Pair side."""
	from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import (
		LINK_DOCTYPE,
	)

	side = _side(item.amount)
	if not side:
		return None
	links = frappe.get_all(
		LINK_DOCTYPE,
		filters={
			"source_doctype": RECEIPT_DOCTYPE,
			"native_doctype": item.voucher_type,
			"native_name": item.voucher_no,
			"source_side": side,
		},
		fields=["source_name", "source_row", "source_side"],
		limit_page_length=0,
	)
	found = []
	for link in links:
		if not link.source_name or not link.source_row:
			continue
		source_doc = frappe.db.get_value(
			RECEIPT_DOCTYPE,
			link.source_name,
			["docstatus", "company", "operation_type"],
			as_dict=True,
		)
		if (
			not source_doc
			or source_doc.docstatus != 1
			or source_doc.company != key.company
			or source_doc.operation_type not in FLOW_OPERATIONS
		):
			continue
		try:
			source = load_source_leg(
				link.source_name,
				link.source_row,
				RECEIVER if link.source_side == "debit" else PAYER,
			)
		except frappe.ValidationError:
			continue
		if (
			source.account == key.account
			and (source.party_type or None) == (key.party_type or None)
			and (source.party or None) == (key.party or None)
			and source.company == key.company
		):
			found.append(source)
	if len(found) != 1:
		return None
	return found[0]


def _not_eligible(item: OpenItem, reason: str) -> BalanceSource:
	return BalanceSource(item, None, Decimal("0"), reason)


def _gl_filters(key: LedgerKey) -> dict:
	return {
		"company": key.company,
		"account": key.account,
		"party_type": key.party_type,
		"party": key.party,
		"is_cancelled": 0,
	}


def _side(amount: Decimal) -> str | None:
	if amount > 0:
		return "debit"
	if amount < 0:
		return "credit"
	return None


def _round(amount: Decimal, places: int) -> Decimal:
	return amount.quantize(Decimal("1").scaleb(-places))
