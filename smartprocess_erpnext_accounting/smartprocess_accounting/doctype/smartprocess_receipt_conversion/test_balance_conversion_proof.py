"""Run the existing Balance lifecycle suite against the isolated proof Company on Local."""

from __future__ import annotations

import frappe

from . import test_balance_conversion as _balance_suite


class TestBalanceConversionProof(_balance_suite.TestBalanceConversion):
	COMPANY = "SP V2 Proof Company"
	BASE = "XBA"

	def setUp(self):
		# The legacy assertions use two-decimal target amounts; make the local
		# site read currency precision from the Currency format for this test.
		frappe.db.set_value("System Settings", "System Settings", "use_number_format_from_currency", 1)
		frappe.db.set_default("currency_precision", "2")
		frappe.clear_cache()
		super().setUp()

	def foreign_currency(self):
		"""The proof Company's USD accounts use two decimals, matching the legacy assertions."""
		return "USD"

	def tearDown(self):
		super().tearDown()
		frappe.clear_cache()
