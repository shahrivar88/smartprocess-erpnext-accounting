from decimal import Decimal
from unittest import TestCase

from .netting_rules import OFFSET_BALANCE, TRANSFER_BALANCE, capacity, source_debit


class TestNettingRules(TestCase):
	def test_balance_transfer_can_move_either_sign(self):
		for value, expected_debit in (("100.25", False), ("-100.25", True)):
			source = Decimal(value)
			self.assertEqual(capacity(TRANSFER_BALANCE, source, Decimal(0)), Decimal("100.25"))
			self.assertEqual(source_debit(source), expected_debit)

	def test_offset_only_consumes_opposing_open_balances(self):
		for source, target in ((100, -70), (-70, 100)):
			self.assertEqual(capacity(OFFSET_BALANCE, Decimal(source), Decimal(target)), Decimal(70))
		for source, target in ((100, 70), (-100, -70), (100, 0), (0, 70)):
			self.assertEqual(capacity(OFFSET_BALANCE, Decimal(source), Decimal(target)), Decimal(0))
