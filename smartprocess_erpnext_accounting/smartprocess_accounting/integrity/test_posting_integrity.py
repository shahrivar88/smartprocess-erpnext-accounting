"""Post-submit/cancel integrity validation and atomic rollback tests."""

from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.utils import flt, nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.reconciliation import (
	apply_allocations,
	suggest_fifo,
)

from .test_integrity_support import BASE, COMPANY, IntegrityTestCase


class TestPostingIntegrity(IntegrityTestCase):
	def test_healthy_native_invoice_payment_and_journal_ledgers_stay_clean(self):
		account = self.new_account("Healthy Receivable", "Receivable")
		customer = self.new_customer(account)
		invoice = self.submit_invoice(customer, account, 100)
		payment = self.submit_receivable_payment(customer, account, 40)
		journal = self.submit_receivable_journal(customer, account, 25)
		invoice.cancel()
		payment.cancel()
		journal.cancel()
		for doctype, name in (
			("Sales Invoice", invoice.name),
			("Payment Entry", payment.name),
			("Journal Entry", journal.name),
		):
			self.assertEqual(frappe.db.get_value(doctype, name, "docstatus"), 2)
			active_gl, active_ple, all_ple = self.active_ledger_counts(doctype, name)
			self.assertEqual(active_gl, 0, (doctype, name))
			self.assertEqual(active_ple, 0, (doctype, name))

	def test_corrupted_invoice_cancel_fails_and_rolls_back_atomically(self):
		account = self.new_account("Mixed Guard", "Receivable")
		customer = self.new_customer(account)
		invoice = self.submit_invoice(customer, account, 100)
		self.legacy_type_change(account, "Payable")
		before = self.active_ledger_counts("Sales Invoice", invoice.name)
		with self.assertRaises(frappe.ValidationError) as caught:
			frappe.get_doc("Sales Invoice", invoice.name).cancel()
		message = str(caught.exception)
		self.assertIn("integrity", message.lower())
		self.assertIn("active_ple_on_cancelled_voucher", message)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 1)
		self.assertEqual(self.active_ledger_counts("Sales Invoice", invoice.name), before)

	def test_corrupted_payment_entry_cancel_fails_and_rolls_back_atomically(self):
		account = self.new_account("Mixed PE Guard", "Receivable")
		customer = self.new_customer(account)
		payment = self.submit_receivable_payment(customer, account, 80)
		self.legacy_type_change(account, "Payable")
		before = self.active_ledger_counts("Payment Entry", payment.name)
		with self.assertRaises(frappe.ValidationError) as caught:
			frappe.get_doc("Payment Entry", payment.name).cancel()
		self.assertIn("active_ple_on_cancelled_voucher", str(caught.exception))
		self.assertEqual(frappe.db.get_value("Payment Entry", payment.name, "docstatus"), 1)
		self.assertEqual(self.active_ledger_counts("Payment Entry", payment.name), before)

	def test_unrelated_valid_transaction_is_not_blocked_by_historical_discrepancy(self):
		self.corrupted_cancelled_invoice_fixture()
		healthy_account = self.new_account("Healthy Unrelated", "Receivable")
		customer = self.new_customer(healthy_account, label="Healthy")
		invoice = self.submit_invoice(customer, healthy_account, 90)
		invoice.cancel()
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 2)
		self.assertEqual(self.active_ledger_counts("Sales Invoice", invoice.name)[1], 0)

	def test_reconciliation_validates_and_rolls_back_on_failure(self):
		account = self.new_account("Reconcile Account", "Receivable")
		customer = self.new_customer(account, label="Reconcile")
		invoice = self.submit_invoice(customer, account, 100)
		payment = self.submit_receivable_payment(customer, account, 100)
		filters = {
			"company": COMPANY,
			"party_type": "Customer",
			"party": customer,
			"account": account,
			"currency": BASE,
		}
		allocations = suggest_fifo(filters)
		self.assertEqual(len(allocations), 1)
		before_ple = frappe.get_all(
			"Payment Ledger Entry",
			filters={"voucher_type": "Payment Entry", "voucher_no": payment.name},
			fields=["name", "against_voucher_no", "delinked", "amount"],
			order_by="name",
		)
		with patch(
			"smartprocess_erpnext_accounting.smartprocess_accounting.integrity.posting_guard.validate_reconciliation_pairs",
			side_effect=RuntimeError("forced reconciliation validation failure"),
		):
			with self.assertRaisesRegex(RuntimeError, "forced reconciliation validation failure"):
				apply_allocations(filters, allocations)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 100)
		self.assertEqual(
			frappe.get_all(
				"Payment Ledger Entry",
				filters={"voucher_type": "Payment Entry", "voucher_no": payment.name},
				fields=["name", "against_voucher_no", "delinked", "amount"],
				order_by="name",
			),
			before_ple,
		)
		apply_allocations(filters, allocations)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 0)

	def test_standard_payment_reconciliation_method_runs_validation_hook(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import posting_guard

		account = self.new_account("Standard Reconcile", "Receivable")
		customer = self.new_customer(account, label="StdRec")
		invoice = self.submit_invoice(customer, account, 100)
		payment = self.submit_receivable_payment(customer, account, 100)
		from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.reconciliation import (
			load_open_entries,
		)

		filters = {
			"company": COMPANY,
			"party_type": "Customer",
			"party": customer,
			"account": account,
			"currency": BASE,
		}
		entries = load_open_entries(filters)
		tool = frappe.new_doc("Payment Reconciliation")
		tool.company = COMPANY
		tool.party_type = "Customer"
		tool.party = customer
		tool.receivable_payable_account = account
		tool.from_invoice_date = nowdate()
		tool.to_invoice_date = nowdate()
		for row in entries["invoices"]:
			tool.append("invoices", row)
		for row in entries["payments"]:
			tool.append("payments", row)
		tool.allocate_entries(frappe._dict(invoices=list(entries["invoices"]), payments=list(entries["payments"])))
		original = posting_guard.validate_and_raise
		calls = []

		def wrapped(*args, **kwargs):
			calls.append((args[0] if args else [], kwargs.get("operation") or (args[1] if len(args) > 1 else None)))
			return original(*args, **kwargs)

		with patch.object(posting_guard, "validate_and_raise", side_effect=wrapped):
			tool.run_method("reconcile")
		self.assertTrue(any(operation == "reconciliation" and pairs for pairs, operation in calls))
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 0)
		self.assertFalse(
			frappe.db.exists(
				"Payment Ledger Entry",
				{
					"voucher_type": "Payment Entry",
					"voucher_no": payment.name,
					"delinked": 0,
					"against_voucher_no": payment.name,
				},
			)
		)

	def test_standard_payment_reconciliation_failure_rolls_back_all_references(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import posting_guard
		from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.reconciliation import (
			load_open_entries,
		)

		account = self.new_account("Standard Rollback", "Receivable")
		customer = self.new_customer(account, label="StdFail")
		invoice = self.submit_invoice(customer, account, 100)
		payment = self.submit_receivable_payment(customer, account, 100)
		filters = {
			"company": COMPANY,
			"party_type": "Customer",
			"party": customer,
			"account": account,
			"currency": BASE,
		}
		entries = load_open_entries(filters)
		tool = frappe.new_doc("Payment Reconciliation")
		tool.company = COMPANY
		tool.party_type = "Customer"
		tool.party = customer
		tool.receivable_payable_account = account
		tool.from_invoice_date = nowdate()
		tool.to_invoice_date = nowdate()
		for row in entries["invoices"]:
			tool.append("invoices", row)
		for row in entries["payments"]:
			tool.append("payments", row)
		tool.allocate_entries(frappe._dict(invoices=list(entries["invoices"]), payments=list(entries["payments"])))
		before_ple = frappe.get_all(
			"Payment Ledger Entry",
			filters={"voucher_type": "Payment Entry", "voucher_no": payment.name},
			fields=["name", "against_voucher_no", "delinked", "amount"],
			order_by="name",
		)
		with patch.object(
			posting_guard,
			"validate_and_raise",
			side_effect=RuntimeError("forced standard reconcile failure"),
		):
			with self.assertRaisesRegex(RuntimeError, "forced standard reconcile failure"):
				tool.run_method("reconcile")
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 100)
		self.assertEqual(
			frappe.get_all(
				"Payment Ledger Entry",
				filters={"voucher_type": "Payment Entry", "voucher_no": payment.name},
				fields=["name", "against_voucher_no", "delinked", "amount"],
				order_by="name",
			),
			before_ple,
		)
