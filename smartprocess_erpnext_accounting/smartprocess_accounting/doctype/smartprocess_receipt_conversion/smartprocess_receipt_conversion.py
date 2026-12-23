from __future__ import annotations

import frappe
from frappe import _
from erpnext.controllers.accounts_controller import AccountsController

from smartprocess_erpnext_accounting.smartprocess_accounting.audit_trail import (
	assert_unused_deleted_name,
	keep_cancelled_history,
	reserve_deleted_name,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.balance_conversion import BalanceConversionService
from smartprocess_erpnext_accounting.smartprocess_accounting.posting import (
	assert_native_posting_contract,
	cancel_voucher,
	post_lines,
	require_posting_enabled,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion import ReceiptConversionService
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import BALANCE_MODE

SETTINGS_DOCTYPE = "SmartProcess Accounting Settings"
NAMING_SERIES_FIELD = "currency_conversion_naming_series"
DEFAULT_NAMING_SERIES = "SP-FX-.YYYY.-.#####"


class SmartProcessReceiptConversion(AccountsController):
	def autoname(self):
		reserve_deleted_name(self)

	def before_naming(self):
		self.naming_series = self._configured_series()

	def _configured_series(self):
		"""The Settings value, else the module default; existing names never change.

		A blank value, or one without a counter placeholder (``#``), cannot name
		a document reliably, so it falls back instead of failing at insert.
		"""
		value = (frappe.get_single_value(SETTINGS_DOCTYPE, NAMING_SERIES_FIELD) or "").strip()
		if not value or "#" not in value:
			return DEFAULT_NAMING_SERIES
		return value

	def validate(self):
		assert_unused_deleted_name(self)
		if self.conversion_mode == BALANCE_MODE:
			# Balance mode has one header rate; the common-rate option is Receipt-only.
			self.use_common_rate = 0
			self.common_target_rate = None
		self._service().validate()

	def before_submit(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.posting_guard import (
			begin_operation,
			rollback_operation,
		)

		begin_operation(self, "submit")
		try:
			require_posting_enabled()
			assert_native_posting_contract()
			service = self._service()
			service.validate(for_submit=True)
			self.flags.posting_lines = service.posting_lines()
			from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import (
				native_backend_enabled,
			)

			self.flags.use_native_journal_entry = bool(native_backend_enabled()) and self._can_use_native_journal_entry(service)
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
			if not self.flags.posting_lines:
				frappe.throw(_("Posting lines are required to submit a Receipt Conversion."))
			if self.flags.get("use_native_journal_entry"):
				from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.journal_entry import (
					post_lines_via_journal_entry,
				)

				post_lines_via_journal_entry(
					self,
					self.flags.posting_lines,
					source_doctype=self.doctype,
					source_name=self.name,
					link_role="Conversion",
					remark=f"SmartProcess Currency Conversion: {self.name}",
				)
			else:
				post_lines(self, self.flags.posting_lines)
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
			self._set_cancel_ignore_doctypes()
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
			self._set_cancel_ignore_doctypes()
			from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.links import (
				cancel_linked_documents,
			)

			if not cancel_linked_documents(self):
				cancel_voucher(self)
			validate_source_document(self, "cancel")
		except Exception:
			rollback_operation(self)
			raise
		finish_operation(self)

	def _set_cancel_ignore_doctypes(self):
		self.ignore_linked_doctypes = (
			"GL Entry",
			"SmartProcess Native Posting Link",
			"Payment Ledger Entry",
			"Repost Payment Ledger",
			"Repost Payment Ledger Items",
			"Repost Accounting Ledger",
			"Repost Accounting Ledger Items",
		)

	def _can_use_native_journal_entry(self, service) -> bool:
		from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
			POSTING_DOCTYPE,
		)

		postings = service.postings
		if not postings:
			return False
		for posting in postings:
			source = posting.source
			if source.posting and source.voucher_type == POSTING_DOCTYPE:
				return False
		return True

	def on_trash(self):
		keep_cancelled_history(self)
		super().on_trash()

	def validate_account_currency(self, account, account_currency=None):
		from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import (
			assert_account_matches_posted_currency,
		)

		assert_account_matches_posted_currency(account, account_currency)

	def get_value_in_transaction_currency(self, account_currency, gl_dict, field):
		return gl_dict.get(f"{field}_in_account_currency")

	def _service(self):
		if self.conversion_mode == BALANCE_MODE:
			return BalanceConversionService(self)
		return ReceiptConversionService(self)
