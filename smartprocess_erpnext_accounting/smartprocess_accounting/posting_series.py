"""Independent yearly numbering for SmartProcess Accounting Posting.

Frappe's ``format:SP-POST-{YYYY}-{#####}`` parses ``{#####}`` as a standalone
parameter and therefore uses the empty ``tabSeries`` key for every format-based
DocType. The posting DocType uses the standard dotted autoname instead, whose
series prefix is ``SP-POST-<year>-``. This module keeps that prefix ahead of
explicit import names without ever decreasing a counter.
"""

from __future__ import annotations

import re

import frappe
from frappe import _
from frappe.model.naming import make_autoname
from frappe.utils import now_datetime

POSTING_DOCTYPE = "SmartProcess Accounting Posting"
SERIES_PREFIX = "SP-POST-"
POSTING_NAME = re.compile(r"^SP-POST-(\d{4})-(\d+)$")
SERIES_KEY = re.compile(r"^SP-POST-(\d{4})-$")


def parse_posting_name(name: str) -> tuple[str, int] | None:
	"""Return ``(year, sequence)`` for a posting name, or ``None`` when it is not one."""
	match = POSTING_NAME.match(name or "")
	if not match:
		return None
	return match.group(1), int(match.group(2))


def series_key(year: str) -> str:
	return f"{SERIES_PREFIX}{year}-"


def plan_posting_series(names: list[str], existing_counters: dict | None = None) -> dict[str, int]:
	"""Plan the minimum safe counter per year from real names and existing counters.

	Existing counters are a floor, never a ceiling: a counter that is already ahead
	of the documents is preserved. The shared empty key is intentionally ignored.
	"""
	counters: dict[str, int] = {}
	for name in names:
		parsed = parse_posting_name(name)
		if parsed:
			year, number = parsed
			counters[year] = max(counters.get(year, 0), number)
	for key, current in (existing_counters or {}).items():
		match = SERIES_KEY.match(key or "")
		if not match:
			continue
		try:
			value = int(current or 0)
		except (TypeError, ValueError):
			continue
		year = match.group(1)
		counters[year] = max(counters.get(year, 0), value)
	return counters


def _existing_counters() -> dict[str, int]:
	rows = frappe.db.sql(
		"select name, `current` from `tabSeries` where name like %s",
		(f"{SERIES_PREFIX}%",),
		as_dict=True,
	)
	return {row.name: row.current for row in rows}


def set_counter(year: str, value: int) -> None:
	"""Atomically set a year counter, never decreasing it."""
	key = series_key(year)
	value = int(value)
	frappe.db.sql(
		"insert into `tabSeries` (`name`, `current`) values (%s, %s) "
		"on duplicate key update `current` = greatest(`current`, %s)",
		(key, value, value),
	)


def ensure_year_series(year: str | None = None) -> str:
	"""Create the current year's row before naming, avoiding first-use races.

	Frappe's ``getseries`` locks an existing row; creating the row here with
	``insert ignore`` keeps concurrent first inserts of a new year serialized.
	"""
	year = year or now_datetime().strftime("%Y")
	key = series_key(year)
	frappe.db.sql(
		"insert ignore into `tabSeries` (`name`, `current`) values (%s, 0)",
		(key,),
	)
	return key


def next_posting_name(year: str | None = None) -> str:
	"""Allocate the next posting name under a per-year MySQL advisory lock.

	Frappe's standard ``make_autoname`` still allocates from ``tabSeries``. The
	named lock covers the first-use gap where two requests would otherwise race
	on a missing series row and deadlock in ``SELECT ... FOR UPDATE``.
	"""
	year = year or now_datetime().strftime("%Y")
	lock_name = f"sp-post-series-{year}"
	acquired = frappe.db.sql("select get_lock(%s, 30)", (lock_name,))[0][0]
	if not acquired:
		frappe.throw(_("Could not acquire the Accounting Posting numbering lock."))
	try:
		ensure_year_series(year)
		return make_autoname(f"SP-POST-{year}-.#####")
	finally:
		frappe.db.sql("select release_lock(%s)", (lock_name,))


def sync_series_for_name(name: str) -> None:
	"""Advance the independent year counter for an explicit/imported posting name."""
	parsed = parse_posting_name(name)
	if parsed:
		set_counter(*parsed)


def sync_posting_series() -> dict[str, int]:
	"""Repair every yearly posting counter from actual names; safe to rerun."""
	if not frappe.db.exists("DocType", POSTING_DOCTYPE):
		return {}
	names = frappe.get_all(POSTING_DOCTYPE, pluck="name", limit_page_length=0)
	plan = plan_posting_series(names, _existing_counters())
	for year, value in plan.items():
		set_counter(year, value)
	return plan
