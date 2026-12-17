"""Direction and capacity of a transfer or reciprocal set-off."""

from __future__ import annotations

from decimal import Decimal

TRANSFER_BALANCE = "Transfer Balance"
OFFSET_BALANCE = "Offset Balances"


def capacity(mode: str, source: Decimal, target: Decimal) -> Decimal:
	if mode == TRANSFER_BALANCE:
		return abs(source)
	if mode == OFFSET_BALANCE:
		return min(abs(source), abs(target)) if source * target < 0 else Decimal(0)
	raise ValueError("Unknown netting mode")


def source_debit(balance: Decimal) -> bool:
	"""Clear a credit with a debit and clear a debit with a credit."""
	return balance < 0
