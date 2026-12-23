"""Server entry points for Conversion drafts and target suggestions."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import frappe
from frappe import _
from frappe.query_builder import Order

from smartprocess_erpnext_accounting.smartprocess_accounting.conversion_consumption import source_consumption
from smartprocess_erpnext_accounting.smartprocess_accounting.decimal_utils import decimal_text
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion import (
	has_company_places,
	target_share,
	validate_target,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	CONVERSION_DOCTYPE,
	LEG_DOCTYPE,
	PAYER,
	RECEIVER,
	SOURCE_SKIP_ROOT_TYPES,
	load_source_leg,
	load_source_receipt,
	receipt_pair_names,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_lookups import ReceiptLookups
from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import (
	get_company_currency,
	resolve_party_currency,
)

SUGGESTION_SCAN_LIMIT = 1000
PREVIEW_LEG_LIMIT = 500
NOT_CONVERTED = "Not Converted"
PARTIALLY_CONVERTED = "Partially Converted"
FULLY_CONVERTED = "Fully Converted"


def make_receipt_conversion(source_receipt: str, target_currency: str | None = None):
	"""Unsaved Conversion with one zero-amount leg per Company-currency source row side."""
	receipt = load_source_receipt(source_receipt)
	frappe.has_permission(CONVERSION_DOCTYPE, "create", throw=True)
	company_currency = get_company_currency(receipt.company)
	sources = [source for source, reason in _source_legs(receipt) if reason is None]
	if not sources:
		counts = source_side_counts(receipt.name, company_currency)
		if counts["expense"]:
			frappe.throw(
				_("Document {0} has only Expense or Income sides; those accounts are not convertible.").format(
					receipt.name
				)
			)
		frappe.throw(
			_("Document {0} has no Company-currency ({1}) side to convert.").format(receipt.name, company_currency)
		)
	return _draft_document(receipt, company_currency, sources, target_currency)


def _draft_document(receipt, company_currency: str, sources: list, target_currency: str | None):
	doc = frappe.new_doc(CONVERSION_DOCTYPE)
	doc.update(
		{
			"source_receipt": receipt.name,
			"company": receipt.company,
			"target_currency": target_currency,
		}
	)
	suggestions = _target_suggestion_map(receipt.company, target_currency, sources)
	for source in sources:
		doc.append("legs", _draft_leg(source, company_currency, target_currency, suggestions.get(_source_key(source))))
	return doc


@frappe.whitelist(methods=["POST"])
def get_receipt_conversion_status(source_receipt: str) -> dict:
	"""Read-only status derived from the posted ledger on every call; nothing is stored.

	Every Company-currency source side counts on its own, so one fully converted side
	next to an unconverted one is a partial conversion. Form load must not raise: a
	source posted through Payment Entry has no posting-unit GL for this lookup.
	"""
	receipt = load_source_receipt(source_receipt)
	related = related_conversions(receipt.name)
	try:
		company_currency = get_company_currency(receipt.company)
		balances = [
			(consumption.original, consumption.converted)
			for consumption in map(source_consumption, _company_currency_sources(receipt.name, company_currency))
		]
	except frappe.ValidationError:
		frappe.clear_messages()
		return {"status": None, **related}
	return {
		"status": conversion_status(balances),
		**related,
	}


def conversion_status(balances: list[tuple]) -> str | None:
	"""``balances`` holds ``(original, already_converted)`` per side; ``None`` when nothing is convertible."""
	if not balances:
		return None
	if all(already == 0 for _original, already in balances):
		return NOT_CONVERTED
	if all(original - already == 0 for original, already in balances):
		return FULLY_CONVERTED
	return PARTIALLY_CONVERTED


@frappe.whitelist(methods=["POST"])
def get_conversion_legs(source_receipt: str, target_currency: str | None = None) -> dict:
	"""Draft legs, two side grids and the independent source summary.

	An ineligible source document returns ``error`` instead of raising, so choosing
	it in the form shows one inline message and loads no rows. The summary still
	lists every source side, including the rows left out and their reason.
	"""
	try:
		receipt = load_source_receipt(source_receipt)
		company_currency = get_company_currency(receipt.company)
		summary = _source_summary(receipt, company_currency)
		sources = [source for source, reason in _source_legs(receipt) if reason is None]
		if not sources:
			counts = source_side_counts(receipt.name, company_currency)
			if counts["expense"]:
				frappe.throw(
					_("Document {0} has only Expense or Income sides; those accounts are not convertible.").format(
						receipt.name
					)
				)
			frappe.throw(
				_("Document {0} has no Company-currency ({1}) side to convert.").format(receipt.name, company_currency)
			)
		doc = _draft_document(receipt, company_currency, sources, target_currency)
	except frappe.ValidationError as error:
		frappe.clear_messages()
		summary = _safe_source_summary(source_receipt)
		return {
			"error": str(error),
			"legs": [],
			"payer_legs": [],
			"receiver_legs": [],
			"summary": summary,
			"titles": _party_titles(summary),
		}
	legs = [
		leg.as_dict(no_default_fields=True, no_child_table_fields=True, no_private_properties=True)
		for leg in doc.legs
	]
	counts = source_side_counts(doc.source_receipt, company_currency)
	return {
		"company": doc.company,
		"legs": legs,
		"payer_legs": [leg for leg in legs if leg.get("source_side") == PAYER],
		"receiver_legs": [leg for leg in legs if leg.get("source_side") == RECEIVER],
		"summary": summary,
		"titles": _party_titles(legs + summary),
		"foreign_sides": counts["foreign"],
		"expense_sides": counts["expense"],
	}


@frappe.whitelist(methods=["POST"])
def get_foreign_side_count(source_receipt: str) -> int:
	"""Source sides left out of Conversion because they are not in the Company currency.

	Read-only, for the form note on any saved Conversion. A document that can no
	longer be read as a source (for example, cancelled later) counts zero.
	"""
	try:
		receipt = load_source_receipt(source_receipt)
		company_currency = get_company_currency(receipt.company)
		return source_side_counts(receipt.name, company_currency)["foreign"]
	except frappe.ValidationError:
		frappe.clear_messages()
		return 0


@frappe.whitelist(methods=["POST"])
def get_side_skip_counts(source_receipt: str) -> dict:
	"""Foreign-currency and Profit-and-Loss sides left out of Conversion."""
	try:
		receipt = load_source_receipt(source_receipt)
		company_currency = get_company_currency(receipt.company)
		counts = source_side_counts(receipt.name, company_currency)
		return {"foreign_sides": counts["foreign"], "expense_sides": counts["expense"]}
	except frappe.ValidationError:
		frappe.clear_messages()
		return {"foreign_sides": 0, "expense_sides": 0}


@frappe.whitelist(methods=["POST"])
def preview_target_amounts(company: str, target_currency: str, legs: str | list) -> dict:
	"""Target Amount per leg name with the submit rounding rule; ``None`` where a leg cannot post yet."""
	company_currency = get_company_currency(company)
	frappe.has_permission(CONVERSION_DOCTYPE, "read", throw=True)
	lookups = ReceiptLookups()
	if not target_currency or target_currency == company_currency or not lookups.is_enabled_currency(target_currency):
		return {}
	company_places = lookups.company_precision(company_currency)
	target_places = lookups.amount_precision(target_currency)
	return {
		leg.get("name"): _preview_amount(leg, target_places, company_places)
		for leg in (frappe.parse_json(legs) or [])[:PREVIEW_LEG_LIMIT]
	}


def get_target_suggestion(
	company: str,
	source_account: str,
	source_side: str,
	target_currency: str,
	source_party_type: str | None = None,
	source_party: str | None = None,
) -> dict | None:
	"""Most recent still-valid target of a submitted Conversion of the same source; a prefill only."""
	source = frappe._dict(
		account=source_account,
		side=source_side,
		party_type=source_party_type or None,
		party=source_party or None,
	)
	return _target_suggestion_map(company, target_currency, [source]).get(_source_key(source))


def _target_suggestion_map(company: str, target_currency: str | None, sources: list) -> dict:
	"""One batched lookup for every source key in a document.

	The first submitted, permission-readable, still-valid target wins per key.
	``Draft`` and ``Cancelled`` documents never enter the memory. Destination type is independent; each candidate is checked for validity.
	"""
	if not target_currency or not sources:
		return {}
	get_company_currency(company)
	frappe.has_permission(CONVERSION_DOCTYPE, "read", throw=True)
	wanted = {_source_key(source): source for source in sources}
	if not wanted:
		return {}
	conversion = frappe.qb.DocType(CONVERSION_DOCTYPE)
	leg = frappe.qb.DocType(LEG_DOCTYPE)
	rows = (
		frappe.qb.from_(leg)
		.join(conversion)
		.on(leg.parent == conversion.name)
		.select(
			conversion.name.as_("conversion_name"),
			leg.source_account,
			leg.source_side,
			leg.source_party_type,
			leg.source_party,
			leg.target_party_type,
			leg.target_party,
			leg.target_account,
		)
		.where(leg.parenttype == CONVERSION_DOCTYPE)
		.where(conversion.docstatus == 1)
		.where(conversion.company == company)
		.where(conversion.target_currency == target_currency)
		.where(leg.conversion_amount > 0)
		.orderby(conversion.posting_date, order=Order.desc)
		.orderby(conversion.creation, order=Order.desc)
		.limit(SUGGESTION_SCAN_LIMIT)
		.run(as_dict=True)
	)
	found: dict = {}
	for row in rows:
		key = _source_key(row)
		source = wanted.get(key)
		if not source or key in found:
			continue
		if not _suggestion_matches(source, row):
			continue
		if not frappe.has_permission(CONVERSION_DOCTYPE, "read", doc=row.conversion_name):
			continue
		if _usable_target(row, company, target_currency):
			found[key] = {
				"target_party_type": row.target_party_type or None,
				"target_party": row.target_party or None,
				"target_account": row.target_account,
			}
	return found


def _source_key(source) -> tuple:
	return (
		_value(source, "source_account") or _value(source, "account"),
		_value(source, "source_side") or _value(source, "side"),
		_value(source, "source_party_type") or _value(source, "party_type") or None,
		_value(source, "source_party") or _value(source, "party") or None,
	)


def _value(source, name):
	if hasattr(source, "get"):
		return source.get(name)
	return getattr(source, name, None)


def _suggestion_matches(source, row) -> bool:
	source_type = _value(source, "source_party_type") or _value(source, "party_type") or None
	target_type = row.get("target_party_type") or None
	if source_type:
		if not row.get("target_party"):
			return target_type is None
		return bool(target_type)
	return target_type is None and not row.get("target_party")


@frappe.whitelist(methods=["POST"])
def get_conversion_party_titles(conversion_name: str) -> dict:
	"""Display titles for the parties of a saved Conversion; one small read-only call."""
	doc = frappe.get_doc(CONVERSION_DOCTYPE, conversion_name)
	frappe.has_permission(CONVERSION_DOCTYPE, "read", doc=doc.name, throw=True)
	rows = [doc.as_dict()]
	for table in ("payer_rows", "receiver_rows", "legs", "balance_targets"):
		rows.extend(row.as_dict() for row in (doc.get(table) or []))
	return _party_titles(rows)


def source_side_counts(receipt: str, company_currency: str) -> dict[str, int]:
	counts = {"foreign": 0, "expense": 0}
	for pair in receipt_pair_names(receipt):
		for side in (RECEIVER, PAYER):
			source = load_source_leg(receipt, pair, side)
			if source.account_currency != company_currency:
				counts["foreign"] += 1
			elif source.account_root_type in SOURCE_SKIP_ROOT_TYPES:
				counts["expense"] += 1
	return counts


def _company_currency_sources(receipt: str, company_currency: str):
	for pair in receipt_pair_names(receipt):
		for side in (RECEIVER, PAYER):
			source = load_source_leg(receipt, pair, side)
			if source.account_currency == company_currency and source.account_root_type not in SOURCE_SKIP_ROOT_TYPES:
				yield source


def related_conversions(receipt: str) -> dict:
	"""Readable Conversions of any state that name this document or consume one of its rows.

	Receipt mode links through the header; Balance mode only through Legs whose
	source row belongs to the document. ``names`` lets the form open one list of both.
	"""
	if not frappe.has_permission(CONVERSION_DOCTYPE, "read"):
		return {"linked_count": 0, "active_count": 0, "names": []}
	fields = ["name", "docstatus"]
	rows = frappe.get_list(CONVERSION_DOCTYPE, filters={"source_receipt": receipt}, fields=fields, limit_page_length=0)
	pairs = receipt_pair_names(receipt)
	if pairs:
		conversion = frappe.qb.DocType(CONVERSION_DOCTYPE)
		leg = frappe.qb.DocType(LEG_DOCTYPE)
		child_rows = (
			frappe.qb.from_(leg)
			.join(conversion)
			.on(leg.parent == conversion.name)
			.select(conversion.name, conversion.docstatus)
			.where(leg.parenttype == CONVERSION_DOCTYPE)
			.where(leg.parentfield == "legs")
			.where(leg.source_pair.isin(pairs))
			.distinct()
			.run(as_dict=True)
		)
		for row in child_rows:
			if frappe.has_permission(CONVERSION_DOCTYPE, "read", doc=row.name):
				rows.append(row)
	docstatus = {row.name: row.docstatus for row in rows}
	return {
		"linked_count": len(docstatus),
		"active_count": sum(1 for state in docstatus.values() if state == 1),
		"names": sorted(docstatus),
	}


def _source_legs(receipt, company_currency: str | None = None):
	"""Every Pair side with its eligibility reason; fee lines never become a source."""
	company_currency = company_currency or get_company_currency(receipt.company)
	rows = []
	for pair in receipt_pair_names(receipt.name):
		for side in (RECEIVER, PAYER):
			source = load_source_leg(receipt.name, pair, side)
			reason = None
			if source.account_currency != company_currency:
				reason = _("Source side is not in the Company currency {0}.").format(company_currency)
			elif source.account_root_type in SOURCE_SKIP_ROOT_TYPES:
				reason = _("Expense and Income sides are not convertible.")
			rows.append((source, reason))
	return rows


def _source_summary(receipt, company_currency: str) -> list[dict]:
	rows = []
	for source, reason in _source_legs(receipt, company_currency):
		consumption = None
		if reason is None:
			consumption = source_consumption(source)
		remaining = consumption.remaining if consumption else Decimal("0")
		row_reason = reason
		if row_reason is None and remaining <= 0:
			row_reason = _("The convertible capacity of this row is already used.")
		rows.append(
			{
				"source_pair": source.pair,
				"source_posting": source.posting,
				"pair_index": source.pair_index,
				"source_side": source.side,
				"source_party_type": source.party_type or None,
				"source_party": source.party or None,
				"source_party_title": _party_title(source.party_type, source.party)
				if source.party_type and source.party
				else (source.party or None),
				"source_account": source.account,
				"source_currency": source.account_currency,
				"original_amount": decimal_text(consumption.original if consumption else source.original_amount),
				"already_converted": decimal_text(consumption.converted if consumption else Decimal("0")),
				"remaining_amount": decimal_text(remaining),
				"eligible": reason is None and remaining > 0,
				"reason": row_reason,
			}
		)
	return rows


def _safe_source_summary(source_receipt: str) -> list[dict]:
	try:
		receipt = load_source_receipt(source_receipt)
		return _source_summary(receipt, get_company_currency(receipt.company))
	except frappe.ValidationError:
		return []


def _draft_leg(source, company_currency: str, target_currency: str | None, suggestion: dict | None = None) -> dict:
	consumption = source_consumption(source)
	leg = {
		"source_pair": source.pair,
		"source_side": source.side,
		"source_posting": source.posting,
		"source_voucher_type": source.voucher_type,
		"source_account": source.account,
		"source_party_type": source.party_type,
		"source_party": source.party,
		"company_currency": company_currency,
		"original_amount": decimal_text(consumption.original),
		"already_converted": decimal_text(consumption.converted),
		"remaining_amount": decimal_text(consumption.remaining),
		"conversion_amount": 0,
		"target_currency": target_currency,
	}
	if target_currency and target_currency != company_currency and suggestion:
		leg.update(suggestion)
	if not leg.get("target_party"):
		leg["target_party_type"] = None
	return leg


@frappe.whitelist(methods=["POST"])
def preview_conversion_sides(company: str, target_currency: str, legs: str | list) -> dict:
	"""Validate each row with the submit rules and summarize the two independent sides.

	The response is read-only. A side is balanced only when every positive row has
	a valid target in the Target Currency; the two sides never have to match.
	"""
	company_currency = get_company_currency(company)
	frappe.has_permission(CONVERSION_DOCTYPE, "read", throw=True)
	lookups = ReceiptLookups()
	if not target_currency or target_currency == company_currency or not lookups.is_enabled_currency(target_currency):
		return {"amounts": {}, "sides": {PAYER: _side_result(), RECEIVER: _side_result()}}
	company_places = lookups.company_precision(company_currency)
	target_places = lookups.amount_precision(target_currency)
	amounts: dict = {}
	sides = {
		PAYER: _side_result(),
		RECEIVER: _side_result(),
	}
	for leg in (frappe.parse_json(legs) or [])[:PREVIEW_LEG_LIMIT]:
		side = leg.get("source_side")
		if side not in sides:
			continue
		name = leg.get("name")
		amount = _optional_decimal(leg.get("conversion_amount"))
		rate = _optional_decimal(leg.get("target_rate"))
		if amount == 0:
			amounts[name] = "0"
			continue
		issues = []
		row = frappe._dict(leg)
		source_type = row.get("source_party_type") or None
		target_type = row.get("target_party_type") or None
		if source_type and row.get("target_party"):
			row.target_party_type = target_type or source_type
		elif not source_type and (target_type or row.get("target_party")):
			issues.append(_("A row without a source Party cannot set a target Party."))
		elif not row.get("target_party"):
			row.target_party_type = None
		if amount is None or amount < 0 or not has_company_places(amount, company_places):
			issues.append(_("Conversion Amount is not valid in the Company currency."))
		if rate is None or rate <= 0:
			issues.append(_("Target Rate must be greater than zero."))
		if not issues:
			try:
				validate_target(company, target_currency, row, _preview_fail(issues))
			except _PreviewIssue:
				pass
			except frappe.ValidationError as error:
				issues.append(str(error))
		share = None
		if not issues:
			share = target_share(amount, rate, target_places, company_places)
			if share.amount <= 0 or share.rate is None:
				issues.append(_("No exchange rate can reproduce the exact Company-currency amount."))
		if issues:
			amounts[name] = None
			sides[side]["has_rows"] = True
			for issue in issues:
				if issue not in sides[side]["issues"]:
					sides[side]["issues"].append(issue)
			continue
		amounts[name] = decimal_text(share.amount)
		sides[side]["has_rows"] = True
		sides[side]["positive_rows"] += 1
		sides[side]["base_total"] += amount
		sides[side]["target_total"] += share.amount
	for side in sides.values():
		if side["target_total"] > 0:
			weighted = (side["base_total"] / side["target_total"]).quantize(Decimal("0.000001"))
			side["weighted_rate"] = decimal_text(weighted)
		side["balanced"] = side["has_rows"] and side["positive_rows"] > 0 and not side["issues"]
		side["base_total"] = decimal_text(side["base_total"])
		side["target_total"] = decimal_text(side["target_total"])
	return {"amounts": amounts, "sides": sides}


class _PreviewIssue(Exception):
	pass


def _preview_fail(issues: list):
	def fail(message: str) -> None:
		issues.append(message)
		raise _PreviewIssue

	return fail


def _side_result() -> dict:
	return {
		"has_rows": False,
		"positive_rows": 0,
		"base_total": Decimal("0"),
		"target_total": Decimal("0"),
		"weighted_rate": None,
		"balanced": False,
		"issues": [],
	}


def _preview_amount(leg: dict, target_places: int, company_places: int) -> str | None:
	amount = _optional_decimal(leg.get("conversion_amount"))
	rate = _optional_decimal(leg.get("target_rate"))
	if amount == 0:
		return "0"
	if amount is None or amount < 0 or rate is None or rate <= 0 or not has_company_places(amount, company_places):
		return None
	share = target_share(amount, rate, target_places, company_places)
	if share.amount <= 0 or share.rate is None:
		return None
	return decimal_text(share.amount)


def _optional_decimal(value) -> Decimal | None:
	if value in (None, ""):
		return None
	try:
		number = Decimal(str(value))
	except InvalidOperation:
		return None
	return number if number.is_finite() else None


def _party_titles(legs: list[dict]) -> dict:
	"""``{party_type: {party: title}}`` for the parties the grid shows."""
	pairs = []
	shape: dict = {}
	for prefix in ("source", "target"):
		for leg in legs:
			party_type, party = leg.get(f"{prefix}_party_type"), leg.get(f"{prefix}_party")
			if party_type and party and party not in shape.get(party_type, {}):
				shape.setdefault(party_type, set()).add(party)
				pairs.append((party_type, party))
	from smartprocess_erpnext_accounting.smartprocess_accounting.party_titles import party_titles

	resolved = party_titles(pairs)
	titles: dict = {}
	for party_type, party in pairs:
		titles.setdefault(party_type, {})[party] = resolved.get((party_type, party), party)
	return titles


def _party_title(party_type: str, party: str) -> str:
	from smartprocess_erpnext_accounting.smartprocess_accounting.party_titles import party_title

	return party_title(party_type, party)


def _usable_target(row, company: str, target_currency: str) -> bool:
	"""Non-throwing re-check, so a stale suggestion never adds error messages."""
	account = frappe.get_cached_value(
		"Account", row.target_account, ["company", "account_currency", "disabled", "is_group"], as_dict=True
	)
	if not account or account.company != company or account.account_currency != target_currency:
		return False
	if account.disabled or account.is_group or not frappe.has_permission("Account", "read", doc=row.target_account):
		return False
	if not (row.target_party_type and row.target_party):
		return True
	if not frappe.db.exists(row.target_party_type, row.target_party):
		return False
	if frappe.get_meta(row.target_party_type).has_field("disabled") and frappe.db.get_value(
		row.target_party_type, row.target_party, "disabled"
	):
		return False
	if not frappe.has_permission(row.target_party_type, "read", doc=row.target_party):
		return False
	return resolve_party_currency(row.target_party_type, row.target_party, company) == target_currency
