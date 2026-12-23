"""Lifecycle hooks that validate affected ledger vouchers atomically."""

from __future__ import annotations

import frappe

from .locking import lock_document_accounts
from .voucher_invariants import check_amendment, check_voucher

SAVEPOINT_KEY = "_sp_integrity_savepoint"
OLD_STATUS_KEY = "_sp_integrity_old_docstatus"
RECONCILE_SAVEPOINT_FLAG = "_sp_reconcile_savepoint"
LINK_DOCTYPE = "SmartProcess Native Posting Link"
POSTING_DOCTYPE = "SmartProcess Accounting Posting"
DOCUMENT_DOCTYPE = "SmartProcess Accounting Document"
CONVERSION_DOCTYPE = "SmartProcess Receipt Conversion"
NATIVE_DOCTYPES = (
	"Payment Entry",
	"Journal Entry",
	"Sales Invoice",
	"Purchase Invoice",
)
SOURCE_DOCTYPES = (DOCUMENT_DOCTYPE, CONVERSION_DOCTYPE, POSTING_DOCTYPE)


def begin_operation(doc, action: str = "submit") -> None:
	if getattr(doc.flags, SAVEPOINT_KEY, None):
		return
	point = f"sp_integrity_{frappe.generate_hash(length=12)}"
	frappe.db.savepoint(point)
	setattr(doc.flags, SAVEPOINT_KEY, point)
	setattr(doc.flags, OLD_STATUS_KEY, 0 if action == "submit" else 1)
	try:
		# Accounts are locked first (sorted) to match the Account guard and
		# reconciliation lock order. The source document row is then locked so
		# two submit/cancel requests for the same document serialize; the second
		# sees the committed docstatus under the row lock and aborts.
		lock_document_accounts(doc)
		_lock_source_status(doc, action)
	except Exception:
		rollback_operation(doc)
		raise


def _lock_source_status(doc, action: str) -> None:
	name = doc.get("name") if hasattr(doc, "get") else getattr(doc, "name", None)
	doctype = doc.get("doctype") if hasattr(doc, "get") else getattr(doc, "doctype", None)
	if not (name and doctype) or str(name).startswith("new-"):
		return
	stored = frappe.db.get_value(doctype, name, "docstatus", for_update=True)
	if stored is None:
		return
	expected = 0 if action == "submit" else 1
	if int(stored) != expected:
		frappe.throw(
			"وضعیت سند «{0}» هم‌زمان توسط درخواست دیگری تغییر کرده است؛ عملیات دوباره انجام نشد. "
			"Document {0} changed status concurrently; the duplicate {1} was rejected.".format(name, action),
			frappe.ValidationError,
		)


def finish_operation(doc) -> None:
	point = getattr(doc.flags, SAVEPOINT_KEY, None)
	if not point:
		return
	try:
		frappe.db.release_savepoint(point)
	except Exception:
		pass
	setattr(doc.flags, SAVEPOINT_KEY, None)
	setattr(doc.flags, OLD_STATUS_KEY, None)


def rollback_operation(doc) -> None:
	point = getattr(doc.flags, SAVEPOINT_KEY, None)
	old_status = getattr(doc.flags, OLD_STATUS_KEY, None)
	if point:
		try:
			frappe.db.rollback(save_point=point)
			frappe.db.release_savepoint(point)
		except Exception:
			pass
		setattr(doc.flags, SAVEPOINT_KEY, None)
		setattr(doc.flags, OLD_STATUS_KEY, None)
	if old_status is not None and hasattr(doc, "docstatus"):
		try:
			doc.docstatus = old_status
		except Exception:
			pass


def before_submit_guard(doc, method=None):
	begin_operation(doc, "submit")


def after_submit_guard(doc, method=None):
	try:
		validate_native_document(doc, "submit")
	except Exception:
		rollback_operation(doc)
		raise
	finish_operation(doc)


def before_cancel_guard(doc, method=None):
	begin_operation(doc, "cancel")


def after_cancel_guard(doc, method=None):
	try:
		validate_native_document(doc, "cancel")
	except Exception:
		rollback_operation(doc)
		raise
	finish_operation(doc)


def validate_native_document(doc, operation: str) -> None:
	pairs = [(doc.doctype, doc.name)]
	amendment_pairs = []
	amended_from = doc.get("amended_from") if doc.meta.has_field("amended_from") else None
	if amended_from and operation == "submit":
		pairs.append((doc.doctype, amended_from))
		amendment_pairs.append((doc.doctype, doc.name))
	validate_and_raise(pairs, operation, amendment_pairs=amendment_pairs)


def validate_source_document(doc, operation: str) -> None:
	pairs = source_ledger_pairs(doc.doctype, doc.name)
	amendment_pairs = []
	if (
		doc.doctype == DOCUMENT_DOCTYPE
		and operation == "submit"
		and doc.meta.has_field("amended_from")
		and doc.get("amended_from")
	):
		pairs.append((doc.doctype, doc.get("amended_from")))
		amendment_pairs.append((doc.doctype, doc.name))
	validate_and_raise(pairs, operation, amendment_pairs=amendment_pairs)


def source_ledger_pairs(source_doctype: str, source_name: str) -> list[tuple[str, str]]:
	pairs = [(source_doctype, source_name)]
	links = frappe.get_all(
		LINK_DOCTYPE,
		filters={"source_doctype": source_doctype, "source_name": source_name},
		fields=["native_doctype", "native_name"],
		limit_page_length=0,
	)
	for row in links:
		if row.native_doctype and row.native_name:
			pairs.append((row.native_doctype, row.native_name))
	if source_doctype == DOCUMENT_DOCTYPE:
		posted = frappe.get_all(
			POSTING_DOCTYPE,
			filters={"source_document": source_name},
			fields=["name"],
			limit_page_length=0,
		)
		for row in posted:
			pairs.append((POSTING_DOCTYPE, row.name))
	return _unique_pairs(pairs)


def validate_and_raise(
	voucher_pairs,
	operation: str,
	*,
	amendment_pairs=None,
	extra_issues=None,
) -> None:
	issues = []
	status_cache: dict = {}
	for voucher_type, voucher_no in _unique_pairs(voucher_pairs):
		if not voucher_type or not voucher_no:
			continue
		issues.extend(check_voucher(voucher_type, voucher_no, status_cache=status_cache))
	for voucher_type, voucher_no in _unique_pairs(amendment_pairs or []):
		issues.extend(check_amendment(voucher_type, voucher_no))
	if extra_issues:
		issues.extend(extra_issues)
	if issues:
		raise_integrity_error(issues, operation)


def raise_integrity_error(issues, operation: str) -> None:
	lines = []
	for issue in issues:
		lines.append(_format_issue(issue))
	message = (
		f"بررسی یکپارچگی حسابداری SmartProcess پس از {operation} ناموفق بود؛ "
		"تغییرات به‌صورت اتمیک برگشت داده شدند.\n"
		f"SmartProcess accounting integrity validation failed after {operation}; "
		"the changes were rolled back atomically.\n" + "\n".join(lines)
	)
	frappe.throw(message, exc=frappe.ValidationError, title="SmartProcess Accounting Integrity")


def _format_issue(issue: dict) -> str:
	code = issue.get("code") or "integrity_issue"
	voucher = f"{issue.get('voucher_type') or ''} {issue.get('voucher_no') or ''}".strip()
	parts = [f"[{code}] {voucher}"]
	for key in (
		"company",
		"account",
		"party_type",
		"party",
		"account_currency",
		"stored_account_type",
		"master_account_type",
		"stored_account_types",
		"gl_amount",
		"ple_amount",
		"difference",
		"reference_type",
		"reference_no",
		"amended_from",
	):
		value = issue.get(key)
		if value not in (None, "", []):
			parts.append(f"{key}={value}")
	if issue.get("message"):
		parts.append(str(issue["message"]))
	return " | ".join(parts)


def _unique_pairs(pairs):
	seen = set()
	result = []
	for pair in pairs:
		if pair in seen:
			continue
		seen.add(pair)
		result.append(pair)
	return result


def validate_unreconcile_document(doc, operation: str = "submit") -> None:
	pairs = [(doc.doctype, doc.name)]
	if doc.get("voucher_type") and doc.get("voucher_no"):
		pairs.append((doc.voucher_type, doc.voucher_no))
	for row in doc.get("allocations") or []:
		reference_type = row.get("reference_doctype")
		reference_name = row.get("reference_name")
		if reference_type and reference_name:
			pairs.append((reference_type, reference_name))
	validate_and_raise(pairs, operation)


def before_unreconcile_submit(doc, method=None):
	begin_operation(doc, "submit")


def after_unreconcile_submit(doc, method=None):
	try:
		validate_unreconcile_document(doc, "submit")
	except Exception:
		rollback_operation(doc)
		raise
	finish_operation(doc)


def before_reconciliation_update(doc, method=None):
	"""Create one savepoint before Payment Reconciliation rewrites references/PLE."""
	if not getattr(doc.flags, "ignore_reposting_on_reconciliation", False):
		return
	if getattr(frappe.flags, RECONCILE_SAVEPOINT_FLAG, None):
		return
	point = f"sp_reconcile_std_{frappe.generate_hash(length=10)}"
	frappe.db.savepoint(point)
	setattr(frappe.flags, RECONCILE_SAVEPOINT_FLAG, point)


def release_reconciliation_savepoint() -> None:
	point = getattr(frappe.flags, RECONCILE_SAVEPOINT_FLAG, None)
	if not point:
		return
	try:
		frappe.db.release_savepoint(point)
	except Exception:
		pass
	setattr(frappe.flags, RECONCILE_SAVEPOINT_FLAG, None)


def clear_reconciliation_savepoint() -> None:
	setattr(frappe.flags, RECONCILE_SAVEPOINT_FLAG, None)


def after_payment_reconciliation(doc, method=None):
	pairs = []
	for row in doc.get("allocation") or []:
		reference_type = row.get("reference_type")
		reference_name = row.get("reference_name")
		if reference_type and reference_name:
			pairs.append((reference_type, reference_name))
		invoice_type = row.get("invoice_type")
		invoice_number = row.get("invoice_number")
		if invoice_type and invoice_number:
			pairs.append((invoice_type, invoice_number))
	extra = _reconciliation_account_issues(doc)
	try:
		validate_and_raise(pairs, "reconciliation", extra_issues=extra)
	except Exception:
		point = getattr(frappe.flags, RECONCILE_SAVEPOINT_FLAG, None)
		if point:
			try:
				frappe.db.rollback(save_point=point)
				frappe.db.release_savepoint(point)
			except Exception:
				pass
			setattr(frappe.flags, RECONCILE_SAVEPOINT_FLAG, None)
		raise
	release_reconciliation_savepoint()


def validate_reconciliation_pairs(company: str, allocations, account: str | None = None):
	from .conversion_guard import account_type_consistency_issues

	pairs = []
	for row in allocations:
		for type_field, no_field in (
			("reference_type", "reference_name"),
			("invoice_type", "invoice_number"),
		):
			voucher_type = _value(row, type_field)
			voucher_no = _value(row, no_field)
			if voucher_type and voucher_no:
				pairs.append((voucher_type, voucher_no))
	extra = []
	if account:
		extra.extend(account_type_consistency_issues(company, account))
	if extra or pairs:
		validate_and_raise(pairs, "reconciliation", extra_issues=extra)


def _reconciliation_account_issues(doc):
	from .conversion_guard import account_type_consistency_issues

	account = doc.get("receivable_payable_account")
	company = doc.get("company")
	if not (account and company):
		return []
	return account_type_consistency_issues(company, account)


def _value(row, fieldname):
	if isinstance(row, dict):
		return row.get(fieldname)
	return getattr(row, fieldname, None)
