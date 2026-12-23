"""Test-only currency precision isolation; never writes site settings."""

from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
from unittest.mock import patch


@contextmanager
def pin_currency_precision(precision: int):
	"""Pin Frappe's effective currency precision for the current test block."""
	with patch("frappe.model.meta.get_currency_precision", return_value=int(precision)):
		yield


def with_currency_precision(precision: int):
	"""Decorate a test method with :func:`pin_currency_precision`."""

	def decorate(func):
		@wraps(func)
		def wrapper(*args, **kwargs):
			with pin_currency_precision(precision):
				return func(*args, **kwargs)

		return wrapper

	return decorate
