"""Run without a site. Check real production inputs and exact arithmetic."""
import ast
import hashlib
import json
import unittest
from decimal import Decimal
from pathlib import Path

from smartprocess_erpnext_accounting import hooks
from smartprocess_erpnext_accounting.smartprocess_accounting.party_account.labels import balance_nature

ROOT = Path(__file__).resolve().parents[1]


class ReleaseControls(unittest.TestCase):
	def test_assets(self):
		self.assertFalse(getattr(hooks, "override_whitelisted_methods", {}))
		for url in hooks.app_include_css + hooks.app_include_js:
			path, version = url.split("?v=")
			content = (ROOT.parent / "public" / path.split("/", 3)[3]).read_bytes()
			self.assertEqual(version, hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()[:12])

	def test_open_account_default(self):
		data = json.loads((ROOT / "doctype/smartprocess_accounting_document/smartprocess_accounting_document.json").read_text())
		fields = {f["fieldname"]: f for f in data["fields"]}
		self.assertEqual(fields["settlement_mode"]["default"], "Open")
		self.assertTrue(fields["settlement_payment_entry"]["no_copy"])

	def test_decimal_closing(self):
		path = ROOT / "party_account/gl_period.py"
		tree = ast.parse(path.read_text())
		tree.body = [node for node in tree.body if getattr(node, "name", "") in ("exact", "balance_values")]
		ctx = dict(Decimal=Decimal, SIDES=[("", "", "")], balance_nature=balance_nature)
		exec(compile(tree, str(path), "exec"), ctx)
		values = ctx["balance_values"](dict(period_debit="5500130718760.0001", period_credit="5500130718760"))
		self.assertEqual(values["closing"], Decimal("0.0001"))
