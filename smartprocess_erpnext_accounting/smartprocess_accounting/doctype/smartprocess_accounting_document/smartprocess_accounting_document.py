from __future__ import annotations

import frappe
from erpnext.controllers.accounts_controller import AccountsController
from frappe import _

from smartprocess_erpnext_accounting.smartprocess_accounting.audit_trail import (
	assert_unused_deleted_name,
	keep_cancelled_history,
	reserve_deleted_name,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.correction import (
	start_correction as create_correction,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.display_totals import apply_display_totals
from smartprocess_erpnext_accounting.smartprocess_accounting.incomplete_operation_rules import (
	submit_block_reason,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.netting import canonicalize_netting
from smartprocess_erpnext_accounting.smartprocess_accounting.payment import canonicalize_payment
from smartprocess_erpnext_accounting.smartprocess_accounting.posting import (
	FLOW_OPERATIONS,
	cancel_document,
	post_document,
	posted_by_units,
	require_posting_enabled,
	validate_document,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt import canonicalize_receipt
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	assert_no_active_conversions,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.transfer import canonicalize_transfer

SERIES_FIELDS = {
	"Receipt": "receipt_naming_series",
	"Payment": "payment_naming_series",
	"Transfer": "transfer_naming_series",
	"Netting": "netting_naming_series",
	"Currency Conversion": "currency_conversion_naming_series",
}
SERIES_DEFAULTS = {
	"Receipt": "SP-REC-.YYYY.-.#####",
	"Payment": "SP-PAY-.YYYY.-.#####",
	"Transfer": "SP-TRF-.YYYY.-.#####",
	"Netting": "SP-NET-.YYYY.-.#####",
	"Currency Conversion": "SP-FX-.YYYY.-.#####",
}


class SmartProcessAccountingDocument(AccountsController):
	@property
	def company_currency(self):
		return self.__dict__.get("company_currency") or frappe.get_cached_value(
			"Company", self.company, "default_currency"
		)

	@company_currency.setter
	def company_currency(self, value):
		self.__dict__["company_currency"] = value

	def autoname(self):
		reserve_deleted_name(self)

	def before_naming(self):
		self.naming_series = self._configured_series()

	def validate(self):
		if self.docstatus == 0 and self.get("settlement_payment_entry"):
			frappe.throw(_("ارتباط پرداخت فقط هنگام ثبت نهایی ساخته می‌شود."))
		assert_unused_deleted_name(self)
		self._guard_lab_writer()
		self._validate_accounting()
		apply_display_totals(self)

	def before_submit(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.posting_guard import (
			begin_operation,
			rollback_operation,
		)

		begin_operation(self, "submit")
		try:
			self._reject_incomplete_submit()
			require_posting_enabled()
			self._validate_accounting(lock_netting=True)
			apply_display_totals(self)
			if self.operation_type in FLOW_OPERATIONS:
				post_document(self)
		except Exception:
			rollback_operation(self)
			raise

	def on_submit(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.posting_guard import (
			finish_operation,
			rollback_operation,
			validate_source_document,
		)

		try:
			self._reject_incomplete_submit()
			if self.operation_type not in FLOW_OPERATIONS:
				post_document(self)
			validate_source_document(self, "submit")
		except Exception:
			rollback_operation(self)
			raise
		finish_operation(self)

	def before_cancel(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.posting_guard import (
			begin_operation,
			rollback_operation,
		)

		begin_operation(self, "cancel")
		try:
			if self.operation_type in FLOW_OPERATIONS:
				assert_no_active_conversions(self.name)
			from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.engine import (
				cancel_settlement_if_present,
			)

			if cancel_settlement_if_present(self):
				self._set_cancel_link_exceptions()
				return
			from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import (
				cancel_linked_documents,
			)

			if cancel_linked_documents(self):
				self._set_cancel_link_exceptions()
				return
			if posted_by_units(self):
				self._set_cancel_link_exceptions()
				cancel_document(self)
		except Exception:
			rollback_operation(self)
			raise

	def on_cancel(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.posting_guard import (
			finish_operation,
			rollback_operation,
			validate_source_document,
		)

		try:
			self._set_cancel_link_exceptions()
			from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.engine import (
				settlement_used,
			)

			if not settlement_used(self) and not posted_by_units(self):
				cancel_document(self)
			validate_source_document(self, "cancel")
		except Exception:
			rollback_operation(self)
			raise
		finish_operation(self)

	def on_trash(self):
		keep_cancelled_history(self)
		super().on_trash()

	def _set_cancel_link_exceptions(self):
		self.ignore_linked_doctypes = (
			"SmartProcess Accounting Posting",
			"SmartProcess Native Posting Link",
			"Payment Entry",
			"GL Entry",
			"Payment Ledger Entry",
			"Repost Payment Ledger",
			"Repost Payment Ledger Items",
			"Repost Accounting Ledger",
			"Repost Accounting Ledger Items",
		)

	def before_update_after_submit(self):
		if self.operation_type in FLOW_OPERATIONS:
			assert_no_active_conversions(self.name)
		if self.has_value_changed("correction_reason") and not self.flags.in_correction:
			frappe.throw(_("Correction Reason can only be set through the Correction action."))

	@frappe.whitelist(methods=["POST"])
	def start_correction(self, correction_reason: str):
		return create_correction(self.name, correction_reason)

	def validate_account_currency(self, account, account_currency=None):
		from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import (
			assert_account_matches_posted_currency,
		)

		assert_account_matches_posted_currency(account, account_currency)

	def get_value_in_transaction_currency(self, account_currency, gl_dict, field):
		return gl_dict.get(f"{field}_in_account_currency")

	def _configured_series(self):
		fieldname = SERIES_FIELDS.get(self.operation_type)
		if not fieldname:
			frappe.throw(_("Operation Type {0} is not supported.").format(self.operation_type))
		series = frappe.get_single_value("SmartProcess Accounting Settings", fieldname) or SERIES_DEFAULTS.get(
			self.operation_type
		)
		if not series:
			frappe.throw(_("Naming Series is not configured for {0}.").format(self.operation_type))
		return series

	def _reject_incomplete_submit(self):
		reason = submit_block_reason(self.operation_type)
		if reason:
			frappe.throw(_(reason))

	def _guard_lab_writer(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.company_deletion_lock import (
			acquire_lab_writer_lock,
		)

		acquire_lab_writer_lock(self)

	def _release_lab_writer_lock(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.company_deletion_lock import (
			release_lab_writer_lock,
		)

		release_lab_writer_lock(self)

	def _validate_accounting(self, *, lock_netting=False):
		canonicalize_netting(self, lock=lock_netting)
		canonicalize_receipt(self)
		canonicalize_transfer(self)
		canonicalize_payment(self)
		return validate_document(self)
