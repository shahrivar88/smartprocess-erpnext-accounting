"""Health check, scheduler, permissions and conversion safety tests."""

from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.utils import nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.balance_conversion_sources import (
	balance_conversion_sources,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import health
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion import validate_target

from .test_integrity_support import BASE, COMPANY, FOREIGN, SETTINGS, IntegrityTestCase


class TestHealthCheck(IntegrityTestCase):
	def test_health_check_reports_confirmed_incident_categories_and_is_read_only(self):
		account, _customer, invoice = self.corrupted_cancelled_invoice_fixture()
		before = {
			table: frappe.db.count(table)
			for table in ("GL Entry", "Payment Ledger Entry", "SmartProcess Native Posting Link")
		}
		report = health.run_accounting_health_check(COMPANY)
		self.assertEqual(
			{table: frappe.db.count(table) for table in before},
			before,
		)
		self.assertFalse(report["ok"])
		self.assertTrue(report["read_only"])
		findings = report["findings"]
		self.assertTrue(
			any(
				row["voucher_no"] == invoice.name and row["account"] == account
				for row in findings["active_ple_on_cancelled_vouchers"]
			)
		)
		self.assertTrue(
			any(
				row["account"] == account
				and any(v["voucher_no"] == invoice.name for v in row["vouchers"])
				for row in findings["gl_ple_mismatches"]
			)
		)
		self.assertTrue(
			any(
				row["account"] == account
				and row["code"] == "historical_account_type_inconsistency"
				and row["master_account_type"] == "Payable"
				and "Receivable" in row["stored_account_types"]
				for row in findings["historical_account_inconsistencies"]
			)
		)

	def test_immutable_legitimate_cancellation_reversal_is_not_flagged(self):
		account = self.new_account("Immutable Healthy", "Receivable")
		customer = self.new_customer(account, label="Immutable")
		invoice = self.submit_invoice(customer, account, 100)
		frappe.db.set_single_value("Accounts Settings", "enable_immutable_ledger", 1)
		try:
			invoice.cancel()
			self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 2)
			active_gl, active_ple, _all_ple = self.active_ledger_counts("Sales Invoice", invoice.name)
			self.assertGreater(active_gl, 0)
			self.assertGreater(active_ple, 0)
			from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.voucher_invariants import (
				check_voucher,
			)

			self.assertEqual(check_voucher("Sales Invoice", invoice.name), [])
		finally:
			frappe.db.set_single_value("Accounts Settings", "enable_immutable_ledger", 0)

	def test_immutable_legitimate_foreign_cancellation_is_not_flagged(self):
		account = self.new_account("Immutable FX Healthy", "Receivable", currency=FOREIGN)
		customer = self.new_customer(account, currency=FOREIGN, label="Immutable FX")
		invoice = self.submit_invoice(customer, account, 100, currency=FOREIGN)
		frappe.db.set_single_value("Accounts Settings", "enable_immutable_ledger", 1)
		try:
			invoice.cancel()
			self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 2)
			from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.voucher_invariants import (
				check_voucher,
			)

			self.assertEqual(check_voucher("Sales Invoice", invoice.name), [])
		finally:
			frappe.db.set_single_value("Accounts Settings", "enable_immutable_ledger", 0)

	def test_health_check_permissions_and_company_restriction(self):
		user = self.create_user(["Accounts Manager"], companies=(COMPANY,))
		frappe.set_user(user)
		try:
			report = health.run_accounting_health_check()
			self.assertEqual(report["companies"], [COMPANY])
			with self.assertRaises(frappe.PermissionError):
				health.run_accounting_health_check("SmartProcess")
		finally:
			frappe.set_user("Administrator")
		blocked = self.create_user([], companies=(COMPANY,))
		frappe.set_user(blocked)
		try:
			with self.assertRaises(frappe.PermissionError):
				health.run_accounting_health_check(COMPANY)
		finally:
			frappe.set_user("Administrator")

	def test_periodic_check_is_configurable_and_never_repairs(self):
		frappe.db.set_single_value(SETTINGS, "enable_periodic_accounting_health_check", 0)
		self.assertEqual(health.run_scheduled_accounting_health_check()["status"], "disabled")
		frappe.db.set_single_value(SETTINGS, "enable_periodic_accounting_health_check", 1)
		frappe.db.set_single_value(SETTINGS, "accounting_health_check_frequency", "Daily")
		frappe.db.set_single_value(SETTINGS, "accounting_health_check_last_run", None)
		report = {"ok": True, "checked_at": "now", "summary": {"total": 0}, "findings": {}}
		with patch.object(health, "run_accounting_health_check", return_value=report) as run:
			result = health.run_scheduled_accounting_health_check()
			self.assertEqual(result["status"], "ran")
			run.assert_called_once_with()
		self.assertIsNotNone(frappe.db.get_single_value(SETTINGS, "accounting_health_check_last_run"))
		with patch.object(health, "run_accounting_health_check", return_value=report) as run:
			self.assertEqual(health.run_scheduled_accounting_health_check()["status"], "not_due")
			run.assert_not_called()

	def test_periodic_log_minimizes_financial_details_and_keeps_counts(self):
		frappe.db.set_single_value(SETTINGS, "enable_periodic_accounting_health_check", 1)
		frappe.db.set_single_value(SETTINGS, "accounting_health_check_frequency", "Daily")
		frappe.db.set_single_value(SETTINGS, "accounting_health_check_last_run", None)
		report = {
			"ok": False,
			"checked_at": "now",
			"summary": {"total": 2},
			"findings": {
				"active_ple_on_cancelled_vouchers": [
					{"voucher_no": "SECRET-INV-1", "party": "CONFIDENTIAL", "amount": 123456},
					{"voucher_no": "SECRET-INV-2", "party": "CONFIDENTIAL-2", "amount": 654321},
				],
				"gl_ple_mismatches": [{"voucher_no": "SECRET-JV-1"}],
				"broken_native_posting_links": [],
			},
		}
		with patch.object(health, "run_accounting_health_check", return_value=report), patch.object(
			frappe, "log_error"
		) as log:
			result = health.run_scheduled_accounting_health_check()
		self.assertEqual(result["status"], "ran")
		log.assert_called_once()
		message = log.call_args.kwargs.get("message") or log.call_args[0][1]
		self.assertIn("finding_groups", message)
		self.assertIn("active_ple_on_cancelled_vouchers", message)
		self.assertIn("gl_ple_mismatches", message)
		for secret in ("SECRET-INV-1", "SECRET-INV-2", "SECRET-JV-1", "CONFIDENTIAL", "123456", "654321"):
			self.assertNotIn(secret, message)
		self.assertIn("2", message)

	def test_historical_currency_inconsistency_is_reported(self):
		account = self.new_account("Currency History", "Receivable", currency=BASE)
		customer = self.new_customer(account)
		invoice = self.submit_invoice(customer, account, 60)
		invoice.cancel()
		self.legacy_account_update(account, {"account_currency": FOREIGN})
		report = health.run_accounting_health_check(COMPANY)
		self.assertTrue(
			any(
				row["account"] == account
				and row["code"] == "historical_account_currency_inconsistency"
				and "XBA" in row["stored_account_currencies"]
				and row["master_account_currency"] == FOREIGN
				for row in report["findings"]["historical_account_inconsistencies"]
			)
		)


class TestConversionSafety(IntegrityTestCase):
	def test_mixed_type_source_account_is_blocked_with_clear_message(self):
		account, customer, _invoice = self.corrupted_cancelled_invoice_fixture()
		before = (frappe.db.count("GL Entry"), frappe.db.count("Payment Ledger Entry"))
		with self.assertRaises(frappe.ValidationError) as caught:
			balance_conversion_sources(COMPANY, "Customer", customer, account, nowdate())
		message = str(caught.exception)
		self.assertIn("unsafe", message.lower())
		self.assertIn("historical_account_type_inconsistency", message)
		self.assertIn("Account", message)
		self.assertEqual((frappe.db.count("GL Entry"), frappe.db.count("Payment Ledger Entry")), before)

	def test_mixed_type_target_account_is_blocked_by_validate_target(self):
		account = self.new_account("Mixed Target", "Receivable", currency=FOREIGN)
		customer = self.new_customer(account, currency=FOREIGN)
		self.submit_invoice(customer, account, 100, currency=FOREIGN)
		self.legacy_type_change(account, "Payable")

		def fail(message):
			raise frappe.ValidationError(message)

		row = frappe._dict(
			target_account=account,
			target_party_type=None,
			target_party=None,
		)
		with self.assertRaises(frappe.ValidationError) as caught:
			validate_target(COMPANY, FOREIGN, row, fail)
		self.assertIn("historical_account_type_inconsistency", str(caught.exception))

	def test_receipt_conversion_validation_blocks_mixed_source_and_target(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion import (
			validate_target as receipt_validate_target,
		)

		account, customer, _invoice = self.corrupted_cancelled_invoice_fixture()

		def fail(message):
			raise frappe.ValidationError(message)

		row = frappe._dict(target_account=account, target_party_type=None, target_party=None)
		with self.assertRaises(frappe.ValidationError) as caught:
			receipt_validate_target(COMPANY, BASE, row, fail)
		self.assertIn("historical_account_type_inconsistency", str(caught.exception))
		self.assertTrue(customer)
