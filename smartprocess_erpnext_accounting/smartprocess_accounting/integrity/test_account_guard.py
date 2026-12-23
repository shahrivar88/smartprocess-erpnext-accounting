"""Account master protection tests; every test rolls back its fixtures."""

from __future__ import annotations

import json
from unittest.mock import patch

import frappe

from .test_integrity_support import BASE, COMPANY, FOREIGN, IntegrityTestCase


class TestAccountMasterProtection(IntegrityTestCase):
	def test_unused_account_can_still_be_maintained(self):
		account = self.new_account("Unused", "Receivable")
		doc = frappe.get_doc("Account", account)
		doc.account_type = "Payable"
		doc.account_currency = FOREIGN
		doc.save()
		doc.reload()
		self.assertEqual((doc.account_type, doc.account_currency), ("Payable", FOREIGN))

	def test_active_history_blocks_account_type_change_through_normal_save(self):
		account = self.new_account("Active Receivable", "Receivable")
		customer = self.new_customer(account)
		self.submit_invoice(customer, account, 100)
		doc = frappe.get_doc("Account", account)
		doc.account_type = "Payable"
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.save()
		message = str(caught.exception)
		self.assertIn("Account Type", message)
		self.assertIn("نوع حساب", message)
		self.assertIn("accounting history", message)
		self.assertEqual(frappe.db.get_value("Account", account, "account_type"), "Receivable")

	def test_cancelled_history_blocks_account_type_change_and_currency_change(self):
		account = self.new_account("Cancelled History", "Receivable")
		customer = self.new_customer(account)
		invoice = self.submit_invoice(customer, account, 100)
		invoice.cancel()
		self.assertGreater(
			frappe.db.count("GL Entry", {"account": account, "is_cancelled": 1}),
			0,
		)
		doc = frappe.get_doc("Account", account)
		doc.account_type = "Payable"
		with self.assertRaisesRegex(frappe.ValidationError, "accounting history"):
			doc.save()
		doc = frappe.get_doc("Account", account)
		doc.account_currency = FOREIGN
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.save()
		self.assertIn("Account Currency", str(caught.exception))
		self.assertIn("ارز حساب", str(caught.exception))
		self.assertEqual(
			frappe.db.get_value("Account", account, ["account_type", "account_currency"]),
			("Receivable", BASE),
		)

	def test_incident_receivable_to_payable_change_is_blocked(self):
		account = self.new_account("Shareholder Incident", "Receivable")
		customer = self.new_customer(account)
		invoice = self.submit_invoice(customer, account, 100)
		invoice.cancel()
		doc = frappe.get_doc("Account", account)
		doc.account_type = "Payable"
		with self.assertRaisesRegex(frappe.ValidationError, "Account Type"):
			doc.save()
		self.assertEqual(frappe.db.get_value("Account", account, "account_type"), "Receivable")

	def test_api_and_ui_paths_share_the_same_guard(self):
		import frappe.desk.form.save as form_save

		account = self.new_account("API UI Guard", "Receivable")
		customer = self.new_customer(account)
		self.submit_invoice(customer, account, 50)
		with self.assertRaises(frappe.ValidationError):
			frappe.client.set_value("Account", account, "account_type", "Payable")
		account_doc = frappe.get_doc("Account", account)
		account_doc.account_type = "Payable"
		with (
			patch.object(form_save, "run_onload"),
			patch.object(form_save, "send_updated_docs"),
		):
			with self.assertRaises(frappe.ValidationError):
				form_save.savedocs(frappe.as_json(account_doc.as_dict()), "Save")
		self.assertEqual(frappe.db.get_value("Account", account, "account_type"), "Receivable")

	def test_company_change_is_blocked_without_role_or_admin_bypass(self):
		account = self.new_account("Company Guard", "Receivable")
		doc = frappe.get_doc("Account", account)
		doc.company = "SmartProcess"
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.save()
		message = str(caught.exception)
		self.assertIn("Company of Account", message)
		self.assertIn("شرکت حساب", message)
		self.assertEqual(frappe.db.get_value("Account", account, "company"), COMPANY)

	def test_root_type_change_of_group_with_descendant_history_is_blocked(self):
		asset_group = self.new_group("Asset Subgroup", root_type="Asset")
		account = self.new_account("Child Receivable", "Receivable", parent_account=asset_group)
		customer = self.new_customer(account)
		self.submit_invoice(customer, account, 75)
		liability_parent = frappe.db.get_value(
			"Account",
			{"company": COMPANY, "root_type": "Liability", "is_group": 1},
			"name",
			order_by="lft asc",
		)
		doc = frappe.get_doc("Account", asset_group)
		doc.parent_account = liability_parent
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.save()
		self.assertIn("Root/Report Type", str(caught.exception))
		self.assertEqual(
			frappe.db.get_value("Account", asset_group, "root_type"),
			"Asset",
		)
