"""Permission-aware display titles for stored party type + ID pairs.

Stored documents always keep the internal party ID. Display layers resolve the
title from the *stored* type and ID; an untyped ID is never looked up across
party tables because the same ID can belong to different party types.
"""

from __future__ import annotations

import frappe

# Known display fields. The DocType meta title_field remains the fallback for
# any other supported Party Type (for example a site-defined party DocType).
PARTY_TITLE_FIELDS = {
	"Customer": "customer_name",
	"Supplier": "supplier_name",
	"Employee": "employee_name",
	"SmartProcess Financial Intermediary": "intermediary_name",
	"Shareholder": "title",
}

_CHUNK_SIZE = 500


def _party_type_cache() -> dict:
	cache = getattr(frappe.local, "_sp_party_title_cache", None)
	if cache is None:
		cache = {"known": {}, "fields": {}}
		frappe.local._sp_party_title_cache = cache
	return cache


def _is_known_party_type(party_type: str) -> bool:
	if not isinstance(party_type, str) or not party_type.strip():
		return False
	party_type = party_type.strip()
	if party_type in PARTY_TITLE_FIELDS:
		return True
	cache = _party_type_cache()["known"]
	if party_type not in cache:
		try:
			cache[party_type] = bool(
				frappe.db.exists("DocType", "Party Type")
				and frappe.db.exists("Party Type", party_type)
				and frappe.db.exists("DocType", party_type)
			)
		except Exception:
			cache[party_type] = False
	return cache[party_type]


def supported_party_type(party_type: str) -> bool:
	"""Whether the stored type is a real, title-capable party type."""
	return bool(_title_field(party_type))


def _title_field(party_type: str) -> str | None:
	if not _is_known_party_type(party_type):
		return None
	party_type = party_type.strip()
	cache = _party_type_cache()["fields"]
	if party_type in cache:
		return cache[party_type]
	field = PARTY_TITLE_FIELDS.get(party_type)
	try:
		meta = frappe.get_meta(party_type)
	except Exception:
		meta = None
	if meta is not None:
		# Prefer the explicit field when it exists; otherwise use the DocType's
		# configured title field.
		if field and not meta.get_field(field):
			field = None
		field = field or (meta.title_field if meta.title_field and meta.get_field(meta.title_field) else None)
	cache[party_type] = field
	return field


def party_titles(pairs) -> dict:
	"""Resolve ``(party_type, party) -> title`` in batched, permission-aware reads.

	Rows the user cannot read, or types that cannot be resolved unambiguously,
	are omitted so callers keep showing the stored ID.
	"""
	groups: dict[str, set[str]] = {}
	for pair in pairs or []:
		if not pair:
			continue
		party_type, party = pair
		if not (isinstance(party_type, str) and isinstance(party, str)):
			continue
		party_type, party = party_type.strip(), party.strip()
		if not party_type or not party:
			continue
		groups.setdefault(party_type, set()).add(party)
	result: dict[tuple[str, str], str] = {}
	for party_type, names in groups.items():
		field = _title_field(party_type)
		if not field:
			continue
		try:
			if not frappe.has_permission(party_type, "read"):
				continue
		except Exception:
			continue
		values = sorted(names)
		for start in range(0, len(values), _CHUNK_SIZE):
			chunk = values[start : start + _CHUNK_SIZE]
			fields = ["name"] if field == "name" else ["name", field]
			try:
				rows = frappe.get_list(
					party_type,
					filters={"name": ["in", chunk]},
					fields=fields,
					limit_page_length=len(chunk),
				)
			except frappe.PermissionError:
				continue
			for row in rows or []:
				name = row.get("name") if hasattr(row, "get") else None
				if not name:
					continue
				title = name if field == "name" else row.get(field)
				if title not in (None, ""):
					result[(party_type, name)] = str(title)
	return result


def party_title(party_type: str, party: str) -> str:
	"""Single pair convenience wrapper; falls back to the stored ID."""
	if not (isinstance(party_type, str) and isinstance(party, str)) or not party_type.strip():
		return party
	key = (party_type.strip(), party.strip())
	return party_titles([key]).get(key, party)
