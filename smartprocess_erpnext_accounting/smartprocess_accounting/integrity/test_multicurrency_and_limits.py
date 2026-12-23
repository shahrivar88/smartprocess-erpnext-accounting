"""Multi-currency integrity and performance/lock-order regression tests."""

from __future__ import annotations

from unittest.mock import patch

import frappe

from smartprocess_erpnext_accounting.smartprocess_accounting.balance_conversion_sources import (
	balance_conversion_sources,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import locking, voucher_invariants

from .test_integrity_support import BASE, COMPANY, IntegrityTestCase


class TestMultiCurrencyIntegrity(IntegrityTestCase):
	def _ensure_currency(self, currency: str):
		if not frappe.db.exists("Currency", currency):
			frappe.get_doc(
				{
					"doctype": "Currency",
					"currency_name": currency,
					"symbol": currency,
					"enabled": 1,
					"number_format": "#,###.##",
				}
			).insert()
		elif not frappe.db.get_value("Currency", currency, "enabled"):
			frappe.db.set_value("Currency", currency, "enabled", 1)

	def test_irr_usd_eur_invoices_submit_and_cancel_with_clean_ledgers(self):
		for currency in ("IRR", "USD", "EUR"):
			with self.subTest(currency=currency):
				self._ensure_currency(currency)
				account = self.new_account(f"{currency} Receivable", "Receivable", currency=currency)
				customer = self.new_customer(account, currency=currency, label=currency)
				invoice = self.submit_invoice(
					customer,
					account,
					amount=1000,
					currency=currency,
					conversion_rate=2,
				)
				active_gl, active_ple, _ = self.active_ledger_counts("Sales Invoice", invoice.name)
				self.assertGreater(active_gl, 0)
				self.assertGreater(active_ple, 0)
				ple = frappe.get_all(
					"Payment Ledger Entry",
					filters={"voucher_type": "Sales Invoice", "voucher_no": invoice.name, "delinked": 0},
					fields=["account_currency", "account_type", "amount", "amount_in_account_currency"],
				)
				self.assertEqual(len(ple), 1)
				self.assertEqual((ple[0].account_currency, ple[0].account_type), (currency, "Receivable"))
				self.assertEqual(voucher_invariants.check_voucher("Sales Invoice", invoice.name), [])
				invoice.cancel()
				self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 2)
				self.assertEqual(self.active_ledger_counts("Sales Invoice", invoice.name)[:2], (0, 0))
				self.assertEqual(voucher_invariants.check_voucher("Sales Invoice", invoice.name), [])

	def test_incremental_submit_query_budget_stays_bounded(self):
		account = self.new_account("Perf Receivable", "Receivable")
		customer = self.new_customer(account, label="Perf")
		with self.assertQueryCount(260):
			invoice = self.submit_invoice(customer, account, 100)
		self.assertEqual(invoice.docstatus, 1)

	def test_lock_order_is_deterministic_and_deduplicated(self):
		calls = []

		def fake_get_value(doctype, name, fieldname, for_update=False):
			if for_update:
				calls.append((doctype, name))
			return name

		with patch.object(frappe.db, "get_value", side_effect=fake_get_value):
			locking.lock_accounts(["Z Account", "A Account", "Z Account", "", None])
		self.assertEqual(calls, [("Account", "A Account"), ("Account", "Z Account")])

	def test_concurrent_account_master_change_aborts_posting_lock(self):
		before = frappe._dict(
			name="A",
			account_type="Receivable",
			account_currency="XBA",
			company=COMPANY,
			root_type="Asset",
			report_type="Balance Sheet",
			is_group=0,
			disabled=0,
			parent_account="Parent",
		)
		locked = frappe._dict(**before)
		locked.account_type = "Payable"
		with patch.object(frappe.db, "sql", side_effect=[[before], [locked]]):
			with self.assertRaises(frappe.ValidationError) as caught:
				locking.lock_accounts_for_posting(["A"])
		self.assertIn("changed concurrently", str(caught.exception))
		self.assertIn("هم‌زمان", str(caught.exception))

	def test_account_document_lock_collects_existing_and_smartprocess_accounts(self):
		doc = frappe.get_doc(
			{
				"doctype": "SmartProcess Accounting Document",
				"operation_type": "Receipt",
				"company": COMPANY,
				"posting_date": frappe.utils.nowdate(),
				"operational_pairs": [
					{
						"debit_account": "Account B",
						"credit_account": "Account A",
					}
				],
			}
		)
		self.assertEqual(locking.accounts_for_document(doc), {"Account A", "Account B"})

	def test_health_check_and_submit_hooks_do_not_create_automatic_repairs(self):
		account, _customer, invoice = self.corrupted_cancelled_invoice_fixture()
		snapshot = {
			"GL": frappe.get_all(
				"GL Entry",
				filters={"voucher_type": "Sales Invoice", "voucher_no": invoice.name},
				fields=["name", "is_cancelled", "debit", "credit"],
				order_by="name",
			),
			"PLE": frappe.get_all(
				"Payment Ledger Entry",
				filters={"voucher_type": "Sales Invoice", "voucher_no": invoice.name},
				fields=["name", "delinked", "account_type", "amount"],
				order_by="name",
			),
			"Account": frappe.db.get_value(
				"Account", account, ["account_type", "account_currency"], as_dict=True
			),
		}
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.health import (
			run_accounting_health_check,
		)

		run_accounting_health_check(COMPANY)
		with self.assertRaises(frappe.ValidationError):
			balance_conversion_sources(COMPANY, "Customer", _customer, account, frappe.utils.nowdate())
		self.assertEqual(
			frappe.get_all(
				"GL Entry",
				filters={"voucher_type": "Sales Invoice", "voucher_no": invoice.name},
				fields=["name", "is_cancelled", "debit", "credit"],
				order_by="name",
			),
			snapshot["GL"],
		)
		self.assertEqual(
			frappe.get_all(
				"Payment Ledger Entry",
				filters={"voucher_type": "Sales Invoice", "voucher_no": invoice.name},
				fields=["name", "delinked", "account_type", "amount"],
				order_by="name",
			),
			snapshot["PLE"],
		)
		self.assertEqual(
			frappe.db.get_value("Account", account, ["account_type", "account_currency"], as_dict=True),
			snapshot["Account"],
		)
