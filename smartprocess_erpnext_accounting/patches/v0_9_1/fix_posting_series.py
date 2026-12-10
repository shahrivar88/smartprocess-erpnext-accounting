"""Move SmartProcess Accounting Posting to independent yearly series counters.

The old ``format:SP-POST-{YYYY}-{#####}`` autoname used Frappe's empty
``tabSeries`` key, shared with unrelated DocTypes. Existing Posting names are
valid; this patch only advances the new ``SP-POST-<year>-`` counters to the
highest real number and never lowers an existing counter.
"""

from __future__ import annotations

from smartprocess_erpnext_accounting.smartprocess_accounting.posting_series import sync_posting_series


def execute() -> None:
	sync_posting_series()
