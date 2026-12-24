"""Inspect the real repository hooks.py without requiring a site."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent
_HOOKS_PY = _APP_DIR / "hooks.py"


def production_hooks_path() -> Path:
	return _HOOKS_PY


def load_production_hooks():
	spec = importlib.util.spec_from_file_location("sp_production_hooks", production_hooks_path())
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


class TestProductionHooksSource(unittest.TestCase):
	def test_production_hooks_do_not_wire_lab_guards(self):
		hooks = load_production_hooks()
		self.assertEqual(list(hooks.extend_doctype_class), ["Transaction Deletion Record"])
		self.assertNotIn("Payment Entry", hooks.extend_doctype_class)
		self.assertNotIn("Journal Entry", hooks.extend_doctype_class)
		self.assertNotIn("Sales Invoice", hooks.extend_doctype_class)
		self.assertNotIn("Purchase Invoice", hooks.extend_doctype_class)
		text = production_hooks_path().read_text(encoding="utf-8")
		self.assertNotIn("lab_standard_writer_guard", text)
		self.assertNotIn("company_deletion_lock", text)
