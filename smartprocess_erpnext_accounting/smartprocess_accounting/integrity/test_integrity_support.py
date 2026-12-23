"""Isolated, rollback-only fixtures for accounting integrity tests."""

from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.utils import nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_accounting_document.v2_test_support import (
	AccountingFixtureTestCase,
	party_naming_series,
	pin_accounting_settings,
)

COMPANY = "SP V2 Proof Company"
BASE = "XBA"
FOREIGN = "XFA"
BANK = "Proof Bank Base - SPV2"
SETTINGS = "SmartProcess Accounting Settings"


class IntegrityTestCase(AccountingFixtureTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("Company", COMPANY):
			raise frappe.DoesNotExistError(f"Proof Company {COMPANY} is required")

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self._integrity_savepoint = f"sp_integrity_test_{frappe.generate_hash(length=8)}"
		frappe.db.savepoint(self._integrity_savepoint)
		pin_accounting_settings(enable_v2_posting=1, enable_payment_entry_settlement=0)
		self.company = COMPANY
		self.base = BASE

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point=self._integrity_savepoint)
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		super().tearDown()

	def new_account(
		self,
		label: str,
		account_type: str = "Receivable",
		currency: str = BASE,
		root_type: str = "Asset",
		parent_account: str | None = None,
		is_group: int = 0,
	) -> str:
		parent = parent_account or frappe.db.get_value(
			"Account",
			{"company": COMPANY, "root_type": root_type, "is_group": 1},
			"name",
			order_by="lft desc",
		)
		name = f"SP INT {label} {frappe.generate_hash(length=6)}"
		doc = frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": name,
				"parent_account": parent,
				"company": COMPANY,
				"root_type": root_type,
				"report_type": "Profit and Loss" if root_type in ("Expense", "Income") else "Balance Sheet",
				"account_currency": currency,
				"account_type": account_type,
				"is_group": is_group,
			}
		).insert()
		return doc.name

	def new_group(self, label: str, root_type: str = "Asset", parent_account: str | None = None) -> str:
		parent = parent_account or frappe.db.get_value(
			"Account",
			{"company": COMPANY, "root_type": root_type, "is_group": 1, "parent_account": ["is", "set"]},
			"name",
			order_by="lft desc",
		) or frappe.db.get_value(
			"Account",
			{"company": COMPANY, "root_type": root_type, "is_group": 1},
			"name",
			order_by="lft asc",
		)
		name = f"SP INT Group {label} {frappe.generate_hash(length=6)}"
		doc = frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": name,
				"parent_account": parent,
				"company": COMPANY,
				"root_type": root_type,
				"report_type": "Balance Sheet",
				"account_currency": BASE,
				"account_type": "",
				"is_group": 1,
			}
		).insert()
		return doc.name

	def new_customer(self, account: str, currency: str = BASE, label: str = "Cust") -> str:
		name = f"SP INT {label} {frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{
				"doctype": "Customer",
				"naming_series": party_naming_series("Customer"),
				"customer_name": name,
				"customer_type": "Company",
				"default_currency": currency,
				"accounts": [{"company": COMPANY, "account": account}],
			}
		).insert(set_name=name)
		return name

	def new_supplier(self, account: str, currency: str = BASE, label: str = "Supp") -> str:
		name = f"SP INT {label} {frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{
				"doctype": "Supplier",
				"naming_series": party_naming_series("Supplier"),
				"supplier_name": name,
				"supplier_type": "Company",
				"default_currency": currency,
				"accounts": [{"company": COMPANY, "account": account}],
			}
		).insert(set_name=name)
		return name

	def submit_invoice(
		self,
		customer: str,
		account: str,
		amount: float = 100,
		currency: str = BASE,
		conversion_rate: float = 1,
	):
		income, cost_center = frappe.db.get_value(
			"Company", COMPANY, ["default_income_account", "cost_center"]
		)
		doc = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": COMPANY,
				"customer": customer,
				"posting_date": nowdate(),
				"due_date": nowdate(),
				"set_posting_time": 1,
				"debit_to": account,
				"currency": currency,
				"conversion_rate": conversion_rate,
				"price_list_currency": currency,
				"plc_conversion_rate": conversion_rate,
				"ignore_pricing_rule": 1,
				"disable_rounded_total": 1,
				"items": [
					{
						"item_name": f"SP Integrity Service {frappe.generate_hash(length=5)}",
						"qty": 1,
						"rate": amount,
						"income_account": income,
						"cost_center": cost_center,
					}
				],
			}
		).insert()
		doc.submit()
		return doc

	def submit_receivable_payment(self, customer: str, account: str, amount: float = 100):
		payment = frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Receive",
				"company": COMPANY,
				"posting_date": nowdate(),
				"paid_from": account,
				"paid_to": BANK,
				"paid_amount": amount,
				"received_amount": amount,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
				"party_type": "Customer",
				"party": customer,
				"reference_no": f"SP-INT-{frappe.generate_hash(length=6)}",
				"reference_date": nowdate(),
			}
		).insert()
		payment.submit()
		return payment

	def submit_receivable_journal(self, customer: str, account: str, amount: float = 100):
		journal = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"voucher_type": "Journal Entry",
				"company": COMPANY,
				"posting_date": nowdate(),
				"multi_currency": 0,
				"accounts": [
					{"account": BANK, "debit_in_account_currency": amount},
					{
						"account": account,
						"party_type": "Customer",
						"party": customer,
						"credit_in_account_currency": amount,
					},
				],
			}
		).insert()
		journal.submit()
		return journal

	def legacy_type_change(self, account: str, new_type: str):
		self.legacy_account_update(account, {"account_type": new_type})

	def legacy_account_update(self, account: str, values: dict):
		"""Simulate a historical pre-guard master update inside the rolled-back fixture."""
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import account_guard

		doc = frappe.get_doc("Account", account)
		for fieldname, value in values.items():
			doc.set(fieldname, value)
		with (
			patch.object(account_guard, "guard_account_before_validate", lambda *a, **k: None),
			patch.object(account_guard, "guard_account_validate", lambda *a, **k: None),
		):
			doc.save()
		frappe.clear_document_cache("Account", account)

	def create_user(self, roles, *, companies=(COMPANY,)):
		email = f"integrity-{frappe.generate_hash(length=10)}@example.com"
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Integrity Test User",
				"enabled": 1,
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		).insert()
		for company in companies:
			frappe.get_doc(
				{
					"doctype": "User Permission",
					"user": email,
					"allow": "Company",
					"for_value": company,
					"apply_to_all_doctypes": 1,
				}
			).insert()
		frappe.clear_cache(user=email)
		return email

	def corrupted_cancelled_invoice_fixture(self):
		"""Create the confirmed Receivable->Payable cancellation incident fixture."""
		from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import posting_guard

		account = self.new_account("Mixed Receivable", "Receivable", root_type="Asset")
		customer = self.new_customer(account)
		invoice = self.submit_invoice(customer, account, 100)
		self.legacy_type_change(account, "Payable")
		with patch.object(posting_guard, "validate_native_document", lambda *a, **k: None):
			frappe.get_doc("Sales Invoice", invoice.name).cancel()
		return account, customer, frappe.get_doc("Sales Invoice", invoice.name)

	def active_ledger_counts(self, voucher_type: str, voucher_no: str) -> tuple[int, int, int]:
		return (
			frappe.db.count("GL Entry", {"voucher_type": voucher_type, "voucher_no": voucher_no, "is_cancelled": 0}),
			frappe.db.count("Payment Ledger Entry", {"voucher_type": voucher_type, "voucher_no": voucher_no, "delinked": 0}),
			frappe.db.count("Payment Ledger Entry", {"voucher_type": voucher_type, "voucher_no": voucher_no}),
		)
