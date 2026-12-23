"""Run the existing Balance lifecycle suite against the isolated proof Company on Local."""

from __future__ import annotations

from smartprocess_erpnext_accounting.smartprocess_accounting.precision_test_support import (
	pin_currency_precision,
)

from . import test_balance_conversion as _balance_suite


class TestBalanceConversionProof(_balance_suite.TestBalanceConversion):
	COMPANY = "SP V2 Proof Company"
	BASE = "XBA"

	def setUp(self):
		self.enterContext(pin_currency_precision(2))
		super().setUp()

	def foreign_currency(self):
		"""The proof Company's USD accounts use two decimals, matching the legacy assertions."""
		return "USD"
