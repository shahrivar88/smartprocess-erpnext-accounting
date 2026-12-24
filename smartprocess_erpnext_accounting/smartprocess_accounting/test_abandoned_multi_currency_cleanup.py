# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Regression proof for the retired multi-currency-per-account/party design.

Pure tests with patched Frappe calls; no site writes. The active model is one
accounting currency per Account and one currency per Party/Company, with
separate ledger accounts and Party records for other currencies.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smartprocess_erpnext_accounting.smartprocess_accounting import posting, v2_validation


class Blocked(Exception):
	pass


class Row(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value

	def set(self, key, value):
		self[key] = value


class TestAccountCurrencyModel(unittest.TestCase):
	def test_account_cannot_accept_an_incompatible_accounting_currency(self):
		accounts = {"Bank USD": "USD", "Bank EUR": "EUR"}
		doc = SimpleNamespace(company="Co", company_currency="IRR", general_description="")

		def validate_account(name, company, details=None):
			del company, details
			from frappe import _dict

			return _dict(name=name, account_currency=accounts[name], account_type="Bank")

		def check(account, posted_currency):
			row = Row(
				debit_account=account,
				debit_account_currency=posted_currency,
				debit_amount="10",
				debit_exchange_rate="2",
			)
			return posting._validate_side(doc, row, 1, "debit", {}, 2, [], "2026-12-24")

		with patch.object(posting, "validate_account", side_effect=validate_account), patch.object(
			posting, "validate_party"
		), patch.object(posting, "validate_party_ledger_currency"):
			self.assertEqual(check("Bank USD", "USD").account_currency, "USD")
			self.assertEqual(check("Bank EUR", "EUR").account_currency, "EUR")
			with patch.object(posting.frappe, "throw", side_effect=Blocked) as thrown:
				with self.assertRaises(Blocked):
					check("Bank USD", "IRR")
			message = thrown.call_args.args[0]
			self.assertIn("Bank USD", message)
			self.assertIn("USD", message)
			self.assertIn("IRR", message)

	def test_separate_currency_accounts_are_both_valid(self):
		for currency in ("IRR", "USD", "EUR"):
			v2_validation.assert_account_matches_posted_currency(f"Bank {currency}", currency, currency)
		with patch.object(v2_validation.frappe, "throw", side_effect=Blocked):
			with self.assertRaises(Blocked):
				v2_validation.assert_account_matches_posted_currency("Bank USD", "IRR", "USD")

	def test_legitimate_cross_currency_transaction_is_preserved(self):
		debit = SimpleNamespace(account_currency="USD", exchange_rate=2, amount=10)
		credit = SimpleNamespace(account_currency="EUR", exchange_rate=3, amount=7)
		self.assertTrue(posting._conserves_currency(debit, credit))
		same = SimpleNamespace(account_currency="USD", exchange_rate=2, amount=10)
		self.assertTrue(posting._conserves_currency(debit, same))
		wrong = SimpleNamespace(account_currency="USD", exchange_rate=2.5, amount=10)
		self.assertFalse(posting._conserves_currency(debit, wrong))

	def test_party_currency_restrictions_remain_enforced(self):
		with patch.object(v2_validation, "resolve_party_currency", return_value="USD"):
			v2_validation.validate_party_ledger_currency("Customer", "C1", "Co", "USD")
			with patch.object(v2_validation.frappe, "throw", side_effect=Blocked) as thrown:
				with self.assertRaises(Blocked):
					v2_validation.validate_party_ledger_currency("Customer", "C1", "Co", "EUR")
			self.assertIn("C1", thrown.call_args.args[0])
		with patch.object(v2_validation.frappe, "throw", side_effect=Blocked) as thrown:
			with self.assertRaises(Blocked):
				v2_validation.assert_one_currency_per_party(
					[("Customer", "C1", "USD", "row 1"), ("Customer", "C1", "EUR", "row 2")]
				)
		self.assertIn("C1", thrown.call_args.args[0])

	def test_retired_compatibility_flag_cannot_bypass_currency_validation(self):
		retired = {"enable_multi_currency_party_compatibility": "1"}
		with patch.object(
			v2_validation.frappe.db, "get_singles_dict", return_value=retired
		), patch.object(v2_validation, "resolve_party_currency", return_value="USD"):
			with patch.object(v2_validation.frappe, "throw", side_effect=Blocked):
				with self.assertRaises(Blocked):
					v2_validation.validate_party_ledger_currency("Customer", "C1", "Co", "IRR")
			with patch.object(v2_validation.frappe, "throw", side_effect=Blocked):
				with self.assertRaises(Blocked):
					v2_validation.assert_account_matches_posted_currency("Bank USD", "IRR", "USD")


class TestRetiredArchitectureCleanup(unittest.TestCase):
	APP = Path(__file__).resolve().parent.parent

	def test_obsolete_experimental_runtime_files_are_removed(self):
		root = self.APP / "smartprocess_accounting"
		for relative in (
			"party_currency_rules.py",
			"lab_standard_writer_guard.py",
			"company_deletion_lock.py",
			"company_deletion_lock_rules.py",
			"repair_draft_conversion_amounts.py",
			"doctype/smartprocess_party_currency_account/smartprocess_party_currency_account_list.js",
			"doctype/smartprocess_currency_conversion/smartprocess_currency_conversion_list.js",
		):
			self.assertFalse((root / relative).exists(), relative)
		self.assertFalse((self.APP.parent / "docs" / "phase6-isolated-lab").exists())
		self.assertFalse((self.APP / "smartprocess_accounting" / "compatibility").exists())

	def test_production_code_never_reads_the_retired_flag(self):
		flag = "enable_multi_currency_party_compatibility"
		for path in list(self.APP.rglob("*.py")) + list(self.APP.rglob("*.js")):
			if "__pycache__" in path.parts or "tests" in path.parts or path.name.startswith("test_"):
				continue
			if path.name == "smartprocess_accounting_settings.json":
				continue
			self.assertNotIn(flag, path.read_text(encoding="utf-8"), path.name)

	def test_retired_doctypes_stay_as_read_only_history(self):
		doctypes = self.APP / "smartprocess_accounting" / "doctype"
		for folder, message in (
			("smartprocess_party_currency_account", "منسوخ"),
			("smartprocess_currency_conversion", "منسوخ"),
		):
			json_path = doctypes / folder / f"{folder}.json"
			self.assertTrue(json_path.is_file())
			data = json.loads(json_path.read_text(encoding="utf-8"))
			for perm in data["permissions"]:
				self.assertTrue(perm.get("read"), folder)
				self.assertFalse(perm.get("create"), folder)
				self.assertFalse(perm.get("write"), folder)
				self.assertFalse(perm.get("delete"), folder)
			controller = (doctypes / folder / f"{folder}.py").read_text(encoding="utf-8")
			self.assertIn("frappe.throw", controller)
			self.assertIn(message, controller)
		self.assertTrue((doctypes / "smartprocess_conversion_row" / "smartprocess_conversion_row.py").is_file())

	def test_active_guard_modules_are_kept(self):
		root = self.APP / "smartprocess_accounting"
		self.assertTrue((root / "company_deletion_guard.py").is_file())
		self.assertTrue((root / "company_deletion_rules.py").is_file())
		self.assertTrue((self.APP / "uninstall_guard.py").is_file())
		self.assertTrue((root / "integrity" / "account_guard.py").is_file())
		self.assertTrue((root / "integrity" / "posting_guard.py").is_file())
