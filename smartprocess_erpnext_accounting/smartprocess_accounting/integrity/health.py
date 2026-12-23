"""Read-only accounting health check, manual API and scheduled runner."""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now

from . import health_checks

SETTINGS = "SmartProcess Accounting Settings"
ENABLE_FIELD = "enable_periodic_accounting_health_check"
FREQUENCY_FIELD = "accounting_health_check_frequency"
LAST_RUN_FIELD = "accounting_health_check_last_run"
FREQUENCY_ALIASES = {
	"daily": "Daily",
	"day": "Daily",
	"روزانه": "Daily",
	"weekly": "Weekly",
	"week": "Weekly",
	"هفتگی": "Weekly",
	"monthly": "Monthly",
	"month": "Monthly",
	"ماهانه": "Monthly",
}


@frappe.whitelist(methods=["POST"])
def run_accounting_health_check(company: str | None = None) -> dict:
	"""Return a read-only integrity report scoped to permitted Companies."""
	companies = _allowed_companies(company)
	findings = {
		"active_ple_on_cancelled_vouchers": health_checks.active_ple_on_cancelled_vouchers(companies),
		"gl_ple_mismatches": health_checks.gl_ple_mismatches(companies),
		"historical_account_inconsistencies": health_checks.historical_account_inconsistencies(companies),
		"orphan_ledger_references": health_checks.orphan_ledger_references(companies),
		"broken_amendment_chains": health_checks.broken_amendment_chains(companies),
	}
	duplicate_postings, broken_links = health_checks.duplicate_postings_and_links(companies)
	findings["duplicate_postings"] = duplicate_postings
	findings["broken_native_posting_links"] = broken_links
	summary = {
		"active_ple_on_cancelled_vouchers": len(findings["active_ple_on_cancelled_vouchers"]),
		"gl_ple_mismatches": len(findings["gl_ple_mismatches"]),
		"historical_account_inconsistencies": len(findings["historical_account_inconsistencies"]),
		"orphan_ledger_references": len(findings["orphan_ledger_references"]),
		"broken_amendment_chains": len(findings["broken_amendment_chains"]),
		"duplicate_postings": len(findings["duplicate_postings"]),
		"broken_native_posting_links": len(findings["broken_native_posting_links"]),
	}
	summary["total"] = sum(summary.values())
	return {
		"checked_at": str(now()),
		"read_only": True,
		"companies": list(companies),
		"ok": summary["total"] == 0,
		"summary": summary,
		"findings": findings,
	}


def _allowed_companies(company: str | None = None) -> list[str]:
	for doctype in ("GL Entry", "Payment Ledger Entry", "Account"):
		if not frappe.has_permission(doctype, "read"):
			frappe.throw(
				_("You do not have permission to read accounting ledger data."),
				frappe.PermissionError,
			)
	if company:
		if not frappe.has_permission("Company", "read", doc=company):
			frappe.throw(_("You do not have permission to access this Company."), frappe.PermissionError)
		if not frappe.db.exists("Company", company):
			frappe.throw(_("Company {0} does not exist.").format(company))
		return [company]
	names = frappe.get_list("Company", pluck="name", limit_page_length=0, order_by="name")
	return [name for name in names if frappe.has_permission("Company", "read", doc=name)]


def run_scheduled_accounting_health_check() -> dict:
	"""Daily scheduler hook with configurable enable flag and frequency."""
	settings = frappe.db.get_singles_dict(SETTINGS, cast=False)
	if not cint(settings.get(ENABLE_FIELD, 0)):
		return {"status": "disabled"}
	if not _is_due(settings):
		return {"status": "not_due"}
	report = run_accounting_health_check()
	if not report["ok"]:
		message = json.dumps(
			{
				"checked_at": report["checked_at"],
				"summary": report["summary"],
				"findings": _bounded_findings(report["findings"]),
			},
			default=str,
			ensure_ascii=False,
		)
		frappe.log_error(title="SmartProcess Accounting Health Check Findings", message=message)
	if frappe.get_meta(SETTINGS).has_field(LAST_RUN_FIELD):
		frappe.db.set_single_value(SETTINGS, LAST_RUN_FIELD, now())
	return {"status": "ran", "ok": report["ok"], "summary": report["summary"]}


def _is_due(settings: dict) -> bool:
	frequency = _frequency(settings.get(FREQUENCY_FIELD))
	last_run = settings.get(LAST_RUN_FIELD)
	if not last_run:
		return True
	try:
		last = get_datetime(last_run)
	except Exception:
		return True
	current = get_datetime(now())
	if frequency == "Daily":
		return last.date() < current.date()
	if frequency == "Weekly":
		return (current - last).total_seconds() >= 7 * 24 * 3600
	return (current - last).total_seconds() >= 30 * 24 * 3600


def _frequency(value) -> str:
	text = str(value or "Weekly").strip()
	return FREQUENCY_ALIASES.get(text, FREQUENCY_ALIASES.get(text.lower(), "Weekly"))


def _bounded_findings(findings: dict, limit: int = 50) -> dict:
	return {
		key: rows[:limit] if isinstance(rows, list) else rows
		for key, rows in findings.items()
	}
