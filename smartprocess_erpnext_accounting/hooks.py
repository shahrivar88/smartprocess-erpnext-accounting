from __future__ import annotations

import hashlib
from pathlib import Path

app_name = "smartprocess_erpnext_accounting"

def app_asset_url(relative_path: str, app_dir: Path | None = None) -> str:
	"""Return an app asset URL with a stable content fingerprint.

	The fingerprint is computed from normalized text so Windows and Linux checkouts
	produce the same URL for identical CSS content.
	"""
	root = Path(app_dir) if app_dir is not None else Path(__file__).resolve().parent
	content = (root / "public" / relative_path).read_bytes().replace(b"\r\n", b"\n")
	fingerprint = hashlib.sha256(content).hexdigest()[:12]
	return f"/assets/smartprocess_erpnext_accounting/{relative_path}?v={fingerprint}"


app_title = "SmartProcess_ERPNext_Accounting"
app_publisher = "Smart Process"
app_description = "گردش حسابداری مستقل «تبدیل» برای ERPNext"
app_email = "info@smartprocess.local"
app_license = "mit"
app_icon = "octicon octicon-file-directory"
app_color = "#1F4E79"
app_home = "/desk/smartprocess-accounting"
required_apps = ["frappe", "erpnext"]

add_to_apps_screen = [
	{
		"name": app_name,
		"title": "حسابداری هوشمند",
		"route": app_home,
	}
]

after_migrate = "smartprocess_erpnext_accounting.install.after_migrate"
before_uninstall = "smartprocess_erpnext_accounting.uninstall_guard.before_uninstall"

company_data_to_be_ignored = [
	"SmartProcess Accounting Document",
	"SmartProcess Accounting Posting",
	"SmartProcess Receipt Conversion",
	"SmartProcess Currency Conversion",
]

# A standard Accounting Period closes only the voucher types listed in its own
# Closed Document table, and that table is built from this hook. Without these
# entries a closed period never reaches the app's General Ledger vouchers.
period_closing_doctypes = [
	"SmartProcess Accounting Document",
	"SmartProcess Accounting Posting",
	"SmartProcess Receipt Conversion",
]

extend_doctype_class = {
	"Transaction Deletion Record": [
		"smartprocess_erpnext_accounting.smartprocess_accounting.company_deletion_guard.SmartProcessTransactionDeletionGuard",
	],
}

app_include_css = [
	app_asset_url("css/party_account_explorer.css"),
	app_asset_url("css/operation_list.css"),
	app_asset_url("css/receipt_form.css"),
]

app_include_js = [
	app_asset_url("js/operation_list_common.js"),
	app_asset_url("js/smartprocess_numeric.js"),
	app_asset_url("js/native_rate_fields.js"),
	app_asset_url("js/accounting_grid_input.js"),
]

extend_bootinfo = [
	"smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_accounting_settings.smartprocess_accounting_settings.extend_bootinfo",
]

doctype_js = {
	"Sales Invoice": [
		"public/js/manual_invoice_conversion_rate.js",
		"public/js/invoice_default_account.js",
		"public/js/sales_invoice_default_account.js",
	],
	"Purchase Invoice": [
		"public/js/manual_invoice_conversion_rate.js",
		"public/js/invoice_default_account.js",
		"public/js/purchase_invoice_default_account.js",
	],
	# Frappe concatenates doctype_js files without a statement separator. Our
	# app sits between CRM (whose Quotation script ends without a semicolon) and
	# SmartProcess Logistics (whose Quotation script starts with an IIFE). Keep
	# an explicit statement boundary so the two never chain into form.on(...)(...).
	"Quotation": "public/js/doctype_script_boundary.js",
	"Shareholder": "public/js/shareholder.js",
}

_INTEGRITY = "smartprocess_erpnext_accounting.smartprocess_accounting.integrity"

doc_events = {
	"Account": {
		"before_validate": f"{_INTEGRITY}.account_guard.guard_account_before_validate",
		"validate": f"{_INTEGRITY}.account_guard.guard_account_validate",
		"on_trash": f"{_INTEGRITY}.account_guard.guard_account_trash",
	},
	"Sales Invoice": {
		"before_validate": "smartprocess_erpnext_accounting.smartprocess_accounting.sales_invoice_default_account.set_default_receivable_account",
		"validate": "smartprocess_erpnext_accounting.smartprocess_accounting.invoice_conversion_rate.validate_conversion_rate",
		"before_submit": [
			f"{_INTEGRITY}.posting_guard.before_submit_guard",
			"smartprocess_erpnext_accounting.smartprocess_accounting.receivable_account_currency.validate_receivable_account_currency",
		],
		"on_submit": f"{_INTEGRITY}.posting_guard.after_submit_guard",
		"before_cancel": f"{_INTEGRITY}.posting_guard.before_cancel_guard",
		"on_cancel": f"{_INTEGRITY}.posting_guard.after_cancel_guard",
	},
	"Purchase Invoice": {
		"before_validate": "smartprocess_erpnext_accounting.smartprocess_accounting.purchase_invoice_default_account.set_default_payable_account",
		"validate": "smartprocess_erpnext_accounting.smartprocess_accounting.invoice_conversion_rate.validate_conversion_rate",
		"before_submit": f"{_INTEGRITY}.posting_guard.before_submit_guard",
		"on_submit": f"{_INTEGRITY}.posting_guard.after_submit_guard",
		"before_cancel": f"{_INTEGRITY}.posting_guard.before_cancel_guard",
		"on_cancel": f"{_INTEGRITY}.posting_guard.after_cancel_guard",
	},
	"Journal Entry": {
		"before_validate": "smartprocess_erpnext_accounting.smartprocess_accounting.common_party_journal.align_common_party_rates",
		"validate": "smartprocess_erpnext_accounting.smartprocess_accounting.journal_entry_party.validate_disabled_parties",
		"before_insert": "smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_amend",
		"before_submit": f"{_INTEGRITY}.posting_guard.before_submit_guard",
		"on_submit": f"{_INTEGRITY}.posting_guard.after_submit_guard",
		"before_cancel": [
			"smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_cancel",
			f"{_INTEGRITY}.posting_guard.before_cancel_guard",
		],
		"on_cancel": f"{_INTEGRITY}.posting_guard.after_cancel_guard",
		"before_update_after_submit": [
			"smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_update",
			f"{_INTEGRITY}.posting_guard.before_reconciliation_update",
		],
		"on_trash": "smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_trash",
	},
	"Payment Entry": {
		"before_insert": "smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_amend",
		"before_submit": f"{_INTEGRITY}.posting_guard.before_submit_guard",
		"on_submit": f"{_INTEGRITY}.posting_guard.after_submit_guard",
		"before_cancel": [
			"smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_cancel",
			f"{_INTEGRITY}.posting_guard.before_cancel_guard",
		],
		"on_cancel": f"{_INTEGRITY}.posting_guard.after_cancel_guard",
		"before_update_after_submit": [
			"smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_update",
			f"{_INTEGRITY}.posting_guard.before_reconciliation_update",
		],
		"on_trash": "smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.guards.guard_native_trash",
	},
	"Unreconcile Payment": {
		"before_submit": f"{_INTEGRITY}.posting_guard.before_unreconcile_submit",
		"on_submit": f"{_INTEGRITY}.posting_guard.after_unreconcile_submit",
	},
	"Payment Reconciliation": {
		"reconcile": f"{_INTEGRITY}.posting_guard.after_payment_reconciliation",
	},
	"Shareholder": {
		"validate": "smartprocess_erpnext_accounting.smartprocess_accounting.shareholder_accounting.validate_shareholder",
	},
	"Transaction Deletion Record": {
		"validate": "smartprocess_erpnext_accounting.smartprocess_accounting.company_deletion_guard.validate_transaction_deletion_record",
		"before_submit": "smartprocess_erpnext_accounting.smartprocess_accounting.company_deletion_guard.validate_transaction_deletion_record",
	},
}

scheduler_events = {
	"daily": [
		f"{_INTEGRITY}.health.run_scheduled_accounting_health_check",
	],
}

