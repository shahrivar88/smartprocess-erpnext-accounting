from __future__ import annotations

import frappe
from frappe import _
from erpnext.controllers.accounts_controller import AccountsController

from smartprocess_erpnext_accounting.smartprocess_accounting.posting_series import (
	next_posting_name,
	sync_series_for_name,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.posting_units import (
	cancel_posting_unit,
	post_posting_unit,
	validate_posting_unit,
)


class SmartProcessAccountingPosting(AccountsController):
	@property
	def company_currency(self):
		return frappe.get_cached_value("Company", self.company, "default_currency")

	def autoname(self):
		self.name = next_posting_name()

	def validate(self):
		validate_posting_unit(self)

	def before_insert(self):
		# Imported names can be ahead of the counter. Advance the yearly counter
		# before the row insert so the series row lock is taken first. Taking it in
		# after_insert (document row, then counter) can deadlock with concurrent
		# automatic naming, which locks the series row and then inserts its document.
		# The name is empty for an automatic name, so this is a no-op on that path.
		sync_series_for_name(self.name)

	def before_submit(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.posting_guard import (
			begin_operation,
			rollback_operation,
		)

		begin_operation(self, "submit")
		try:
			if not self.flags.submitted_from_parent:
				frappe.throw(_("Posting units can only be submitted from their source document."))
			if not self.flags.posting_lines:
				frappe.throw(_("Posting lines are required for generated posting units."))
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
			post_posting_unit(self)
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
			if not self.flags.cancelled_from_parent:
				frappe.throw(_("Posting units can only be cancelled from their source document."))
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
			self.ignore_linked_doctypes = (
				"GL Entry",
				"Payment Ledger Entry",
				"Repost Payment Ledger",
				"Repost Payment Ledger Items",
				"Repost Accounting Ledger",
				"Repost Accounting Ledger Items",
			)
			cancel_posting_unit(self)
			validate_source_document(self, "cancel")
		except Exception:
			rollback_operation(self)
			raise
		finish_operation(self)

	def on_trash(self):
		frappe.throw(_("Posting units are permanent accounting audit records."))

	def validate_account_currency(self, account, account_currency=None):
		from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import (
			assert_account_matches_posted_currency,
		)

		assert_account_matches_posted_currency(account, account_currency)

	def get_value_in_transaction_currency(self, account_currency, gl_dict, field):
		return gl_dict.get(f"{field}_in_account_currency")
