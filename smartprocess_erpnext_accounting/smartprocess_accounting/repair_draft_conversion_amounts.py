"""Explicit operator-only repair; no patch, no hooks, no automatic execution."""
from decimal import Decimal, InvalidOperation

import frappe

from .receipt_conversion_api import preview_target_amounts

DOCTYPE = "SmartProcess Receipt Conversion"
BUSINESS = ("conversion_amount", "target_rate", "target_party_type", "target_party", "target_account")
HEADER = ("company", "posting_date", "conversion_mode", "source_receipt", "source_party_type",
          "source_party", "source_account", "target_currency", "off_balance_conversion", "off_balance_side",
          "use_common_rate", "common_target_rate")


def number(value):
	try:
		result = Decimal(str(value or 0))
		return result if result.is_finite() else None
	except (InvalidOperation, ValueError):
		return None


def rows(doc):
	if doc.conversion_mode == "Balance":
		return list(doc.get("balance_targets") or []) or ([doc] if doc.get("target_account") else [])
	return list(doc.get("payer_rows") or []) + list(doc.get("receiver_rows") or []) or list(doc.get("legs") or [])


def signature(row):
	return tuple(number(row.get(key)) if key in BUSINESS[:2] else row.get(key) or "" for key in BUSINESS)


def repair(apply=False):
	"""bench execute ...repair --kwargs '{"apply": false}' ; explicit true to save."""
	if frappe.local.site != "erp.local":
		frappe.throw("This repair is restricted to the PRE site erp.local.")
	if apply not in (True, False):
		frappe.throw("apply must be a boolean")
	report = {"mode": "apply" if apply else "preview", "candidates": [], "saved": [], "skipped": []}
	names = frappe.get_list(DOCTYPE, filters={"docstatus": 0}, pluck="name", limit_page_length=0)
	for name in names:
		doc = frappe.get_doc(DOCTYPE, name)
		if doc.docstatus != 0:
			continue
		inputs = rows(doc)
		missing = [row for row in inputs if number(row.get("target_amount")) == 0
		           and (number(row.get("conversion_amount")) or 0) > 0 and (number(row.get("target_rate")) or 0) > 0]
		if not missing:
			continue
		frappe.db.savepoint("sp_repair_conversion")
		try:
			doc.check_permission("write")
			values = preview_target_amounts(doc.company, doc.target_currency, [
				{"name": row.name, "conversion_amount": row.conversion_amount, "target_rate": row.target_rate}
				for row in missing
			])
			if any((number(values.get(row.name)) or 0) <= 0 for row in missing):
				raise ValueError("Missing or invalid server preview")
			planned = [{"row": row.name, "amount": values[row.name]} for row in missing]
			report["candidates"].append({"name": name, "rows": planned})
			if not apply:
				continue
			before = [signature(row) for row in inputs]
			header = tuple(doc.get(key) or "" for key in HEADER)
			expected = [number(values[row.name]) if row in missing else number(row.get("target_amount")) for row in inputs]
			for row in missing:
				row.target_amount = values[row.name]
			doc.save()
			saved = frappe.get_doc(DOCTYPE, name)
			actual = rows(saved)
			if (saved.docstatus != 0 or tuple(saved.get(key) or "" for key in HEADER) != header
				or [signature(row) for row in actual] != before
				or [number(row.get("target_amount")) for row in actual] != expected):
				raise ValueError("Unexpected change in source, rate, destination or existing amount")
			report["saved"].append(name)
		except Exception as exc:
			frappe.db.rollback(save_point="sp_repair_conversion")
			report["skipped"].append({"name": name, "reason": str(exc)})
	return report
