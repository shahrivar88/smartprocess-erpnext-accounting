"""Unit-level integrity rule checks for detector edge cases and normalization."""

from __future__ import annotations

import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import now

from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import (
	conversion_guard,
	health,
	health_checks,
	voucher_invariants,
)


class TestStoredLedgerSemantics(unittest.TestCase):
	def test_receivable_and_payable_use_opposite_stored_signs(self):
		self.assertEqual(voucher_invariants.canonical_ple_amount("Receivable", 100), Decimal("100"))
		self.assertEqual(voucher_invariants.canonical_ple_amount("Payable", 100), Decimal("-100"))
		self.assertIsNone(voucher_invariants.canonical_ple_amount("", 100))

	def test_mixed_stored_type_reversal_normalizes_to_zero_against_gl(self):
		gl_rows = [
			frappe._dict(company="C", account="A", party_type="Customer", party="P", account_currency="USD", debit=100, credit=0),
			frappe._dict(company="C", account="A", party_type="Customer", party="P", account_currency="USD", debit=0, credit=100),
		]
		ple_rows = [
			frappe._dict(account="A", account_type="Receivable", amount=100, amount_in_account_currency=100),
			frappe._dict(account="A", account_type="Payable", amount=100, amount_in_account_currency=100),
		]
		account_map = {"A": frappe._dict(account_type="Payable")}
		with patch.object(voucher_invariants, "currency_precision", return_value=2), patch.object(
			voucher_invariants, "account_currency_precision", return_value=2
		), patch.object(voucher_invariants, "company_currency", return_value="USD"):
			issues = voucher_invariants._gl_ple_mismatch_issues(
				"Journal Entry", "JV-1", gl_rows, ple_rows, account_map
			)
		self.assertEqual(issues, [])

	def test_cancelled_voucher_active_ple_rules_differ_by_ledger_mode(self):
		gl_rows = []
		ple_rows = [
			frappe._dict(
				company="C",
				account="A",
				account_type="Receivable",
				party_type="Customer",
				party="P",
				account_currency="USD",
				amount=100,
				amount_in_account_currency=100,
			)
		]
		with patch.object(voucher_invariants, "is_immutable_ledger_enabled", return_value=False):
			issues = voucher_invariants._cancelled_voucher_issues("Sales Invoice", "SI-1", gl_rows, ple_rows)
			self.assertEqual([issue["code"] for issue in issues], ["active_ple_on_cancelled_voucher"])
		reversal = frappe._dict(**ple_rows[0])
		reversal.amount = -100
		reversal.amount_in_account_currency = -100
		with patch.object(voucher_invariants, "is_immutable_ledger_enabled", return_value=True), patch.object(
			voucher_invariants, "currency_precision", return_value=2
		), patch.object(
			voucher_invariants, "account_currency_precision", return_value=2
		), patch.object(voucher_invariants, "company_currency", return_value="USD"):
			self.assertEqual(
				voucher_invariants._cancelled_voucher_issues("Sales Invoice", "SI-1", gl_rows, [ple_rows[0], reversal]),
				[],
			)
			residual = frappe._dict(**reversal)
			residual.amount_in_account_currency = -99
			issues = voucher_invariants._cancelled_voucher_issues(
				"Sales Invoice", "SI-1", gl_rows, [ple_rows[0], residual]
			)
			self.assertEqual([issue["code"] for issue in issues], ["active_ple_on_cancelled_voucher"])
			mixed = frappe._dict(**ple_rows[0])
			mixed.account_type = "Payable"
			issues = voucher_invariants._cancelled_voucher_issues("Sales Invoice", "SI-1", gl_rows, [ple_rows[0], mixed])
			self.assertEqual([issue["code"] for issue in issues], ["active_ple_on_cancelled_voucher"])

	def test_health_cancelled_immutable_detects_account_currency_residual(self):
		base = frappe._dict(
			name="PLE-1", company="C", voucher_type="Sales Invoice", voucher_no="SI-1", account="A",
			account_type="Receivable", party_type="Customer", party="P", account_currency="USD",
			amount=100, amount_in_account_currency=100,
		)
		reversal = frappe._dict(**base)
		reversal.name = "PLE-2"
		reversal.amount = -100
		reversal.amount_in_account_currency = -99
		with patch.object(health_checks.frappe.db, "sql", return_value=[base, reversal]), patch.object(
			health_checks, "voucher_docstatus_map", return_value={("Sales Invoice", "SI-1"): 2}
		), patch.object(health_checks, "is_immutable_ledger_enabled", return_value=True), patch.object(
			health_checks, "company_currency", return_value="USD"
		), patch.object(health_checks, "currency_precision", return_value=2), patch.object(
			health_checks, "account_currency_precision", return_value=2
		):
			issues = health_checks.active_ple_on_cancelled_vouchers(["C"])
		self.assertEqual([issue["voucher_no"] for issue in issues], ["SI-1"])
		reversal.amount_in_account_currency = -100
		with patch.object(health_checks.frappe.db, "sql", return_value=[base, reversal]), patch.object(
			health_checks, "voucher_docstatus_map", return_value={("Sales Invoice", "SI-1"): 2}
		), patch.object(health_checks, "is_immutable_ledger_enabled", return_value=True), patch.object(
			health_checks, "company_currency", return_value="USD"
		), patch.object(health_checks, "currency_precision", return_value=2), patch.object(
			health_checks, "account_currency_precision", return_value=2
		):
			self.assertEqual(health_checks.active_ple_on_cancelled_vouchers(["C"]), [])

	def test_health_gl_ple_mismatch_uses_account_currency_precision(self):
		ple_rows = [
			frappe._dict(
				voucher_type="Journal Entry", voucher_no="JV-1", company="C", account="A",
				party_type="", party="", account_currency="USD", ple_amount=Decimal("10.000"),
				ple_account_amount=Decimal("10.000"), ple_rows=1,
			)
		]
		gl_rows = [
			frappe._dict(
				voucher_type="Journal Entry", voucher_no="JV-1", company="C", account="A",
				party_type="", party="", account_currency="USD", gl_amount=Decimal("10.000"),
				gl_account_amount=Decimal("10.001"), gl_rows=1,
			)
		]
		with patch.object(health_checks.frappe.db, "sql", side_effect=[ple_rows, gl_rows]), patch.object(
			health_checks, "company_currency", return_value="USD"
		), patch.object(health_checks, "currency_precision", return_value=2), patch.object(
			health_checks, "account_currency_precision", return_value=3
		):
			issues = health_checks.gl_ple_mismatches(["C"])
		self.assertEqual([issue["voucher_count"] for issue in issues], [1])

	def test_conversion_guard_cancelled_immutable_detects_account_currency_residual(self):
		base = frappe._dict(
			name="PLE-1", company="C", voucher_type="Sales Invoice", voucher_no="SI-1", account="A",
			account_type="Receivable", party_type="Customer", party="P", account_currency="USD",
			amount=100, amount_in_account_currency=100,
		)
		reversal = frappe._dict(**base)
		reversal.name = "PLE-2"
		reversal.amount = -100
		reversal.amount_in_account_currency = -99
		with patch.object(conversion_guard.frappe.db, "sql", return_value=[base, reversal]), patch.object(
			conversion_guard, "voucher_docstatus_map", return_value={("Sales Invoice", "SI-1"): 2}
		), patch.object(conversion_guard, "is_immutable_ledger_enabled", return_value=True), patch.object(
			conversion_guard.frappe, "get_cached_value", return_value="USD"
		), patch.object(conversion_guard, "currency_precision", return_value=2), patch.object(
			conversion_guard, "account_currency_precision", return_value=2
		):
			issues = conversion_guard.cancelled_ple_issues("C", "A")
		self.assertEqual([issue["voucher_no"] for issue in issues], ["SI-1"])
		reversal.amount_in_account_currency = -100
		with patch.object(conversion_guard.frappe.db, "sql", return_value=[base, reversal]), patch.object(
			conversion_guard, "voucher_docstatus_map", return_value={("Sales Invoice", "SI-1"): 2}
		), patch.object(conversion_guard, "is_immutable_ledger_enabled", return_value=True), patch.object(
			conversion_guard.frappe, "get_cached_value", return_value="USD"
		), patch.object(conversion_guard, "currency_precision", return_value=2), patch.object(
			conversion_guard, "account_currency_precision", return_value=2
		):
			self.assertEqual(conversion_guard.cancelled_ple_issues("C", "A"), [])

	def test_orphan_reference_helper_detects_missing_or_partial_reference(self):
		rows = [
			frappe._dict(against_voucher_type="Sales Invoice", against_voucher_no="MISSING"),
			frappe._dict(against_voucher_type="Sales Invoice", against_voucher_no=None),
		]
		with patch.object(voucher_invariants, "voucher_exists_map", return_value={("Sales Invoice", "MISSING"): False}):
			issues = voucher_invariants._orphan_reference_issues("Payment Entry", "PE-1", [], rows)
		self.assertEqual(len(issues), 2)
		self.assertTrue(all(issue["code"] == "orphan_ledger_reference" for issue in issues))

	def test_effective_exchange_rate_rejects_zero_or_non_reproducing_rate(self):
		share = SimpleNamespace(amount=Decimal("100"), rate=Decimal("0"))
		with self.assertRaises(frappe.ValidationError):
			conversion_guard.assert_effective_exchange_rate(100, share, 2)
		share = SimpleNamespace(amount=Decimal("100"), rate=Decimal("2"))
		with self.assertRaises(frappe.ValidationError):
			conversion_guard.assert_effective_exchange_rate(100, share, 2)
		conversion_guard.assert_effective_exchange_rate(200, share, 2)

	def test_frequency_aliases_and_monthly_due_rule(self):
		self.assertEqual(health._frequency("daily"), "Daily")
		self.assertEqual(health._frequency("روزانه"), "Daily")
		self.assertEqual(health._frequency("monthly"), "Monthly")
		self.assertEqual(health._frequency("unknown"), "Weekly")
		self.assertTrue(health._is_due({}))
		self.assertTrue(health._is_due({"accounting_health_check_frequency": "Monthly"}))
		self.assertTrue(
			health._is_due(
				{
					"accounting_health_check_frequency": "Daily",
					"accounting_health_check_last_run": "2000-01-01 00:00:00",
				}
			)
		)


class TestDetectorEdgeCases(unittest.TestCase):
	def test_amendment_chain_reports_missing_not_cancelled_and_company_mismatch(self):
		meta = SimpleNamespace(has_field=lambda field: field in {"amended_from", "company"})
		responses = {
			"SI-2": {"name": "SI-2", "docstatus": 0, "amended_from": "SI-1", "company": "A"},
			"SI-1": {"name": "SI-1", "docstatus": 1, "amended_from": None, "company": "B"},
		}

		def fake_get_value(doctype, name, fields, as_dict=False):
			return frappe._dict(responses.get(name))

		with patch.object(frappe, "get_meta", return_value=meta), patch.object(
			frappe.db, "get_value", side_effect=fake_get_value
		):
			issues = voucher_invariants.check_amendment("Sales Invoice", "SI-2")
		codes = {issue["code"] for issue in issues}
		self.assertIn("amendment_source_not_cancelled", codes)
		self.assertIn("amendment_company_mismatch", codes)
		missing = {
			"SI-2": {"name": "SI-2", "docstatus": 0, "amended_from": "SI-MISSING", "company": "A"},
		}

		def fake_missing(doctype, name, fields, as_dict=False):
			row = missing.get(name)
			return frappe._dict(row) if row else None

		with patch.object(frappe, "get_meta", return_value=meta), patch.object(
			frappe.db, "get_value", side_effect=fake_missing
		):
			issues = voucher_invariants.check_amendment("Sales Invoice", "SI-2")
		self.assertIn("amendment_source_missing", {issue["code"] for issue in issues})

	def test_link_integrity_reports_duplicate_missing_mismatched_and_multi_source(self):
		rows = [
			frappe._dict(
				name="L1",
				source_doctype="SmartProcess Accounting Document",
				source_name="DOC-1",
				source_row="row-1",
				source_side="debit",
				link_role="Document",
				native_doctype="Payment Entry",
				native_name="PE-1",
				native_detail_no=None,
				company="C",
			),
			frappe._dict(
				name="L2",
				source_doctype="SmartProcess Accounting Document",
				source_name="DOC-1",
				source_row="row-1",
				source_side="debit",
				link_role="Document",
				native_doctype="Payment Entry",
				native_name="PE-1",
				native_detail_no=None,
				company="C",
			),
			frappe._dict(
				name="L3",
				source_doctype="SmartProcess Accounting Document",
				source_name="DOC-2",
				source_row="row-2",
				source_side="credit",
				link_role="Document",
				native_doctype="Journal Entry",
				native_name="JE-2",
				native_detail_no=None,
				company="C",
			),
		]
		source_pairs = {
			("SmartProcess Accounting Document", "DOC-1"),
			("SmartProcess Accounting Document", "DOC-2"),
		}
		native_pairs = {("Payment Entry", "PE-1"), ("Journal Entry", "JE-2")}
		with (
			patch.object(
				health_checks,
				"voucher_exists_map",
				side_effect=lambda pairs: {pair: pair in source_pairs | native_pairs for pair in pairs},
			),
			patch.object(
				health_checks,
				"voucher_docstatus_map",
				side_effect=lambda pairs: {
					("SmartProcess Accounting Document", "DOC-1"): 1,
					("SmartProcess Accounting Document", "DOC-2"): 1,
					("Payment Entry", "PE-1"): 2,
					("Journal Entry", "JE-2"): 1,
				},
			),
			patch.object(frappe.db, "exists", return_value=False),
		):
			issues = health_checks._link_integrity_issues(rows)
		codes = {issue["code"] for issue in issues}
		self.assertIn("duplicate_native_posting_link", codes)
		self.assertIn("active_source_without_active_native_voucher", codes)

	def test_posting_unit_duplicates_are_reported(self):
		def fake_sql(sql, params=None, as_dict=False):
			if "posting_date" in sql:
				return [frappe._dict(source_document="DOC-1", company="C", posting_date="2026-01-01", row_count=2)]
			return [frappe._dict(source_document="DOC-1", company="C", group_identity="g", row_count=2)]

		with patch.object(frappe.db, "sql", side_effect=fake_sql):
			issues = health_checks._posting_unit_duplicates(["C"])
		self.assertEqual(len(issues), 1)
		self.assertEqual(issues[0]["code"], "duplicate_active_posting_unit")

	def test_link_detector_reports_missing_native_and_active_cancelled_source(self):
		rows = [
			frappe._dict(
				name="L1",
				source_doctype="SmartProcess Accounting Document",
				source_name="DOC-1",
				source_row="row-1",
				source_side="debit",
				link_role="Document",
				native_doctype="Payment Entry",
				native_name="PE-1",
				native_detail_no=None,
				company="C",
			)
		]
		with (
			patch.object(
				health_checks,
				"voucher_exists_map",
				side_effect=lambda pairs: {
					("SmartProcess Accounting Document", "DOC-1"): True,
					("Payment Entry", "PE-1"): False,
				},
			),
			patch.object(
				health_checks,
				"voucher_docstatus_map",
				side_effect=lambda pairs: {
					("SmartProcess Accounting Document", "DOC-1"): 2,
					("Payment Entry", "PE-1"): 1,
				},
			),
		):
			issues = health_checks._link_integrity_issues(rows)
		codes = {issue["code"] for issue in issues}
		self.assertIn("native_link_target_missing", codes)
		self.assertIn("native_link_active_for_cancelled_source", codes)
