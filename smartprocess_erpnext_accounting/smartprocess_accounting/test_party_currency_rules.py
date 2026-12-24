# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""One-account-per-currency and one-currency-per-party production rules.

Pure assertions with patched Frappe calls; no site writes.
"""

from __future__ import annotations

import inspect
import unittest
from pathlib import Path
from unittest.mock import patch

from smartprocess_erpnext_accounting.smartprocess_accounting import v2_validation
from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import (
	ACCOUNT_CURRENCY_MISMATCH,
	account_currency_mismatch_message,
	assert_account_matches_posted_currency,
	assert_one_currency_per_party,
	validate_party_ledger_currency,
)


class Blocked(Exception):
	pass


class TestPartyCurrencyRules(unittest.TestCase):
	def test_one_account_rejects_a_second_posted_currency(self):
		self.assertIn("حساب معین جداگانه‌ای", ACCOUNT_CURRENCY_MISMATCH)
		self.assertIn("USD", account_currency_mismatch_message("Bank USD", "USD", "IRR"))
		self.assertIn("IRR", account_currency_mismatch_message("Bank USD", "USD", "IRR"))
		assert_account_matches_posted_currency("Bank USD", "USD", "USD")
		assert_account_matches_posted_currency("Bank USD", "", "IRR")
		assert_account_matches_posted_currency("", "IRR")

		with patch.object(v2_validation.frappe, "throw", side_effect=Blocked) as thrown:
			with self.assertRaises(Blocked):
				assert_account_matches_posted_currency("Bank USD", "IRR", "USD")
		message = thrown.call_args.args[0]
		self.assertIn("Bank USD", message)
		self.assertIn("USD", message)
		self.assertIn("IRR", message)
		self.assertIn("حساب معین جداگانه‌ای", message)

	def test_account_master_currency_is_used_when_not_supplied(self):
		with patch.object(v2_validation.frappe, "get_cached_value", return_value="USD"):
			with patch.object(v2_validation.frappe, "throw", side_effect=Blocked):
				with self.assertRaises(Blocked):
					assert_account_matches_posted_currency("Bank USD", "IRR")
			assert_account_matches_posted_currency("Bank USD", "USD")

	def test_no_hardcoded_currency_pair(self):
		for account_currency, posted_currency in (("USD", "USD"), ("EUR", "EUR"), ("IRR", "IRR")):
			assert_account_matches_posted_currency("Any", posted_currency, account_currency)
			with patch.object(v2_validation.frappe, "throw", side_effect=Blocked):
				with self.assertRaises(Blocked):
					assert_account_matches_posted_currency("Any", posted_currency, account_currency + "X")

	def test_party_ledger_currency_rejects_a_different_account_currency(self):
		with patch.object(v2_validation, "resolve_party_currency", return_value="USD"):
			validate_party_ledger_currency("Customer", "CUST-1", "Co", "USD")
			with patch.object(v2_validation.frappe, "throw", side_effect=Blocked) as thrown:
				with self.assertRaises(Blocked):
					validate_party_ledger_currency("Customer", "CUST-1", "Co", "IRR")
		message = thrown.call_args.args[0]
		self.assertIn("CUST-1", message)
		self.assertIn("IRR", message)
		self.assertIn("USD", message)

	def test_party_ledger_currency_skips_missing_party_identity(self):
		with patch.object(v2_validation, "resolve_party_currency") as resolve:
			validate_party_ledger_currency(None, "CUST-1", "Co", "IRR")
			validate_party_ledger_currency("Customer", None, "Co", "IRR")
			resolve.assert_not_called()

	def test_one_document_cannot_mix_two_currencies_for_one_party(self):
		assert_one_currency_per_party(
			[
				("Customer", "C1", "USD", "row 1"),
				("Customer", "C1", "USD", "row 2"),
				("Customer", "C2", "IRR", "row 3"),
				(None, None, "USD", "cash"),
			]
		)
		with patch.object(v2_validation.frappe, "throw", side_effect=Blocked) as thrown:
			with self.assertRaises(Blocked):
				assert_one_currency_per_party(
					[
						("Customer", "C1", "USD", "row 1"),
						("Customer", "C1", "IRR", "row 2"),
					]
				)
		message = thrown.call_args.args[0]
		self.assertIn("C1", message)
		self.assertIn("USD", message)
		self.assertIn("IRR", message)

	def test_live_resolver_still_owns_the_documented_order(self):
		doc = v2_validation.resolve_party_currency.__doc__ or ""
		self.assertIn("get_party_gle_currency", doc)
		self.assertIn("Party Account", doc)
		self.assertIn("default_currency", doc)
		self.assertIn("Company.default_currency", doc)
		body = inspect.getsource(v2_validation.batch_party_currencies)
		self.assertLess(body.index("GL Entry"), body.index("_batch_mapping_currencies"))
		self.assertLess(body.index("_batch_mapping_currencies"), body.index("default_currency"))
		self.assertLess(body.index("default_currency"), body.index('get_cached_value("Company"'))

	def test_resolve_returns_batch_result_without_rewriting_order(self):
		with patch.object(v2_validation, "batch_party_currencies", return_value={"P": "USD"}) as batch:
			self.assertEqual(v2_validation.resolve_party_currency("Customer", "P", "Co"), "USD")
			batch.assert_called_once_with("Customer", "Co", ["P"])
		self.assertIsNone(v2_validation.resolve_party_currency("Customer", "", "Co"))

	def test_retired_pure_currency_prototype_module_is_removed(self):
		self.assertFalse((Path(__file__).with_name("party_currency_rules.py")).exists())
