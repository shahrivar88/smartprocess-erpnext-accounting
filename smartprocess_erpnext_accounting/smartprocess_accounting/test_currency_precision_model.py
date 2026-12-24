"""Per-currency precision, rounding and company-currency balancing proofs.

Site precision settings are never modified. The tests patch only the resolver
inside the test process to model independent IRR/USD/EUR places, then post real
documents inside one rolled-back transaction on the isolated proof Company.
"""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.model.meta import get_field_precision
from frappe.utils import nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_accounting_document.v2_test_support import (
	BASE,
	BASE_BANK,
	COMPANY,
	party_naming_series,
	pin_accounting_settings,
	V2IntegrationTestCase,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt import ReceiptValidationError
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_contract import BANK_RECEIVER

DOCTYPE = "SmartProcess Accounting Document"
POSTING = "SmartProcess Accounting Posting"
FEE_ACCOUNT = "Bank Charges - SPV2"
PRECISION = {"XBA": 0, "IRR": 0, "USD": 2, "EUR": 2, "JPY": 0}


@contextmanager
def independent_currency_precision():
	with (
		patch("frappe.model.meta.get_currency_precision", return_value=None),
		patch(
			"frappe.model.meta.get_precision_from_currency_format",
			side_effect=lambda currency: PRECISION.get(currency, 2),
		),
	):
		yield


class TestCurrencyPrecisionModel(V2IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self._savepoint = f"sp_precision_model_{frappe.generate_hash(length=8)}"
		frappe.db.savepoint(self._savepoint)
		pin_accounting_settings(
			enable_v2_posting=1,
			enable_payment_entry_settlement=0,
			payment_fee_account=FEE_ACCOUNT,
		)
		for currency in ("IRR", "USD", "EUR", "JPY"):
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

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point=self._savepoint)
		super().tearDown()

	def bank_account(self):
		existing = frappe.db.get_value(
			"Bank Account", {"account": BASE_BANK, "company": COMPANY, "is_company_account": 1}, "name"
		)
		if existing:
			return existing
		if not frappe.db.exists("Bank", "Proof Bank"):
			frappe.get_doc({"doctype": "Bank", "bank_name": "Proof Bank"}).insert()
		return frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": "Proof Bank Base",
				"bank": "Proof Bank",
				"account": BASE_BANK,
				"company": COMPANY,
				"is_company_account": 1,
			}
		).insert().name

	def new_account(self, currency):
		parent = frappe.db.get_value(
			"Account", {"company": COMPANY, "root_type": "Asset", "is_group": 1}, "name", order_by="lft desc"
		)
		name = f"SP Precision {currency} Receivable {frappe.generate_hash(length=6)}"
		return frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": name,
				"parent_account": parent,
				"company": COMPANY,
				"root_type": "Asset",
				"report_type": "Balance Sheet",
				"account_currency": currency,
				"account_type": "Receivable",
				"is_group": 0,
			}
		).insert().name

	def new_customer(self, account, currency):
		name = f"SP Precision Customer {currency} {frappe.generate_hash(length=6)}"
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

	def receipt(self, customer, account, currency, amount, rate):
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"operation_type": "Receipt",
				"company": COMPANY,
				"posting_date": nowdate(),
				"general_reference": f"SP Precision {frappe.generate_hash(length=8)}",
				"settlement_mode": "Open",
				"receipt_receiver_kind": BANK_RECEIVER,
				"receipt_bank_account": self.bank_account(),
				"receipt_payer_currency": BASE,
				"receipt_payer_exchange_rate": 1,
				"receipt_credit_currency": currency,
				"operational_pairs": [
					{
						"receipt_recipient_type": "Customer",
						"receipt_recipient": customer,
						"receipt_currency": currency,
						"credit_account": account,
						"credit_amount": amount,
						"credit_exchange_rate": rate,
					}
				],
			}
		)

	def gl(self, doc):
		postings = frappe.get_all(POSTING, filters={"source_document": doc.name}, pluck="name")
		return frappe.get_all(
			"GL Entry",
			filters={"voucher_type": POSTING, "voucher_no": ["in", postings], "is_cancelled": 0},
			fields=[
				"account",
				"account_currency",
				"debit",
				"credit",
				"debit_in_account_currency",
				"credit_in_account_currency",
				"transaction_exchange_rate",
			],
		)

	def test_precision_resolver_is_independent_per_currency_without_changing_settings(self):
		field = frappe.get_meta("GL Entry").get_field("debit_in_account_currency")
		base_field = frappe.get_meta("GL Entry").get_field("debit")
		before = (
			frappe.db.get_single_value("System Settings", "currency_precision"),
			frappe.db.get_single_value("System Settings", "use_number_format_from_currency"),
		)
		with independent_currency_precision():
			for currency, expected in PRECISION.items():
				with self.subTest(currency=currency):
					self.assertEqual(get_field_precision(field, currency=currency), expected)
					self.assertEqual(get_field_precision(base_field, currency=currency), expected)
		self.assertEqual(
			(
				frappe.db.get_single_value("System Settings", "currency_precision"),
				frappe.db.get_single_value("System Settings", "use_number_format_from_currency"),
			),
			before,
		)

	def test_per_currency_rounding_balance_and_storage_display_separation(self):
		cases = (
			("USD", "10.25", "90.5", Decimal("928"), Decimal("10.25")),
			("EUR", "10.25", "90.5", Decimal("928"), Decimal("10.25")),
			("IRR", "100", "90.5", Decimal("9050"), Decimal("100")),
		)
		with independent_currency_precision():
			for currency, amount, rate, expected_base, expected_account_amount in cases:
				with self.subTest(currency=currency):
					account = self.new_account(currency)
					customer = self.new_customer(account, currency)
					doc = self.receipt(customer, account, currency, amount, rate).insert()
					doc.submit()
					rows = self.gl(doc)
					by_account = {row.account: row for row in rows}
					bank_row = by_account[BASE_BANK]
					party_row = by_account[account]
					self.assertEqual(Decimal(str(bank_row.debit)), expected_base)
					self.assertEqual(Decimal(str(bank_row.credit)), Decimal("0"))
					self.assertEqual(Decimal(str(party_row.credit)), expected_base)
					self.assertEqual(Decimal(str(party_row.debit)), Decimal("0"))
					self.assertEqual(
						(party_row.account_currency, Decimal(str(party_row.credit_in_account_currency))),
						(currency, expected_account_amount),
					)
					self.assertEqual(
						sum(Decimal(str(row.debit)) for row in rows),
						sum(Decimal(str(row.credit)) for row in rows),
						"company-currency balance",
					)
					# Storage retains the business rate; display totals stay separated by currency.
					self.assertEqual(Decimal(str(party_row.transaction_exchange_rate)), Decimal(rate))
					self.assertEqual(doc.payer_currency, currency)
					self.assertEqual(Decimal(str(doc.payer_total_amount)), expected_account_amount)
					self.assertEqual(Decimal(str(doc.payer_exchange_rate)), Decimal(rate))
					self.assertEqual(doc.receiver_currency, BASE)
					self.assertEqual(Decimal(str(doc.receiver_total_amount)), expected_base)
					self.assertNotEqual(doc.payer_currency, doc.receiver_currency)
					doc.cancel()
					self.assertEqual(self.gl(doc), [])

	def test_extra_decimal_beyond_currency_places_is_rejected(self):
		with independent_currency_precision():
			for currency, amount in (("IRR", "100.5"), ("USD", "10.255"), ("USD", "10.25")):
				with self.subTest(currency=currency, amount=amount):
					account = self.new_account(currency)
					customer = self.new_customer(account, currency)
					doc = self.receipt(customer, account, currency, amount, "90.5")
					if amount in ("100.5", "10.255"):
						with self.assertRaises(ReceiptValidationError):
							doc.insert()
					else:
						doc.insert()
						self.assertEqual(frappe.db.count(POSTING, {"source_document": doc.name}), 0)
