"""Read-only Receipt client contract: metadata, the modular form script and CSS.

Reads metadata and app files only; never writes.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import frappe
from frappe.model.utils import render_include

DOCTYPE = "SmartProcess Accounting Document"
PAIR = "SmartProcess Accounting Pair"
FORM_DIR = Path(__file__).parent
FORM_SCRIPT = FORM_DIR / "smartprocess_accounting_document.js"
CSS = FORM_DIR.parents[2] / "public" / "css" / "receipt_form.css"
# The site's manual layout, shipped in the DocType JSON since 0.7.2.
HEADER_ORDER = (
	"naming_series",
	"operation_type",
	"receipt_receiver_kind",
	"receipt_payer_account",
	"header_column",
	"company",
	"receipt_payer_type",
	"receipt_bank_account",
	"receipt_payer",
	"receipt_payer_currency",
	"receipt_payer_exchange_rate",
	"header_column_2",
	"company_currency",
	"posting_date",
	"payer_party",
	"payer_account",
	"payer_total_amount",
	"payer_currency",
	"payer_exchange_rate",
	"payer_rate_is_weighted",
	"payer_is_mixed_currency",
	"receiver_party",
	"receiver_account",
	"receiver_total_amount",
	"receiver_currency",
	"receiver_exchange_rate",
	"receiver_rate_is_weighted",
	"receiver_is_mixed_currency",
	"payment_fee_total",
	"general_description",
	"row_meta_section",
	"receipt_row_party_type",
	"row_meta_column_1",
	"receipt_credit_currency",
	"row_meta_column_2",
	"pairs_section",
	"operational_pairs",
)
APP = "smartprocess_erpnext_accounting"
APP_DIR = FORM_DIR.parents[2]
# Anything that can write DocType layout metadata (field order, breaks, Custom Fields, Property Setters).
LAYOUT_WRITERS = re.compile(
	r"make_property_setter|create_custom_fields?\(|[\"'](?:Property Setter|Custom Field|Customize Form)[\"']"
	r"|reset_to_defaults|frappe\.client\.(?:set_value|save|insert)"
)
# Every such reference in the app, and why it cannot move the user's Receipt layout.
LAYOUT_WRITER_ALLOWLIST = {
	# Applied once; deletes only a stale field_order setter that lists a field removed from the DocType.
	"patches/v0_1/remove_abandoned_conversion_metadata.py",
	# Applied once; removes the absorbed field_order setter and its Column Break. It never writes layout.
	"patches/v0_2/absorb_receipt_header_layout.py",
	# Sets only the party Link display title (show_title_field_in_link) on the four
	# party DocTypes; the later assertions below prove it never names Receipt or Pair.
	"install.py",
	# Custom Field on Shareholder only. It never writes Receipt or Pair layout.
	"smartprocess_accounting/shareholder_accounting.py",
}
ABANDONED_PATCH = "smartprocess_erpnext_accounting.patches.v0_1.remove_abandoned_conversion_metadata"
GRID_COLUMNS = (
	"receipt_recipient_type",
	"receipt_recipient",
	"credit_account",
	"credit_amount",
	"credit_exchange_rate",
	"credit_company_amount",
)


class TestReceiptClientContract(unittest.TestCase):
	def setUp(self):
		self.writes = frappe.db.transaction_writes

	def tearDown(self):
		self.assertEqual(frappe.db.transaction_writes, self.writes)

	def test_operation_list_exposes_the_role_totals(self):
		meta = frappe.get_meta(DOCTYPE)
		visible = (
			"payer_party",
			"payer_account",
			"payer_total_amount",
			"payer_currency",
			"payer_exchange_rate",
			"receiver_party",
			"receiver_account",
			"receiver_total_amount",
			"receiver_currency",
			"receiver_exchange_rate",
			"payment_fee_total",
		)
		for fieldname in visible:
			df = meta.get_field(fieldname)
			self.assertIsNotNone(df, fieldname)
			self.assertEqual(df.in_list_view, 1, fieldname)
			expected_filter = 1 if fieldname in ("payer_party", "receiver_party") else 0
			self.assertEqual(df.in_standard_filter, expected_filter, fieldname)
			self.assertEqual(df.read_only, 1, fieldname)
		for fieldname in (
			"payer_rate_is_weighted",
			"receiver_rate_is_weighted",
			"payer_is_mixed_currency",
			"receiver_is_mixed_currency",
		):
			df = meta.get_field(fieldname)
			self.assertEqual((df.fieldtype, df.hidden), ("Check", 1), fieldname)
		self.assertIn("payment_fee_total", FORM_DIR.joinpath("smartprocess_accounting_document_list.js").read_text(encoding="utf-8"))

	def test_header_keeps_the_layout_order(self):
		definition = json.loads((FORM_DIR / "smartprocess_accounting_document.json").read_text(encoding="utf-8"))
		self.assertEqual(tuple(definition["field_order"][: len(HEADER_ORDER)]), HEADER_ORDER)
		# The row-side currency lives in its own section, directly above the rows.
		order = definition["field_order"]
		self.assertEqual(order[order.index("row_meta_section") + 1], "receipt_row_party_type")
		self.assertEqual(order[order.index("receipt_row_party_type") + 1], "row_meta_column_1")
		self.assertEqual(order[order.index("row_meta_column_1") + 1], "receipt_credit_currency")
		self.assertEqual(order[order.index("receipt_credit_currency") + 1], "row_meta_column_2")
		self.assertEqual(order[order.index("row_meta_column_2") + 1], "pairs_section")
		meta = frappe.get_meta(DOCTYPE)
		self.assertEqual(meta.get_field("receipt_payer_currency").label, "ارز دریافت‌کننده")
		self.assertEqual(meta.get_field("receipt_payer_exchange_rate").label, "نرخ ارز دریافت‌کننده")
		self.assertEqual(meta.get_field("receipt_receiver_kind").default, "بانک")
		self.assertEqual(meta.get_field("receipt_credit_currency").label, "ارز پرداخت‌کننده")
		# The shipped JSON is the contract; the site copy is a migration artifact.
		company_currency = next(
			field for field in definition["fields"] if field["fieldname"] == "company_currency"
		)
		self.assertEqual(
			company_currency["depends_on"],
			"eval:!['Receipt', 'Transfer', 'Payment'].includes(doc.operation_type)",
		)

	def test_transfer_header_shares_the_receipt_visibility_rules(self):
		"""Transfer must render the Receipt header, so every flow condition names it."""
		definition = json.loads((FORM_DIR / "smartprocess_accounting_document.json").read_text(encoding="utf-8"))
		flow_conditions = [
			(fieldname, attribute, value)
			for field in definition["fields"]
			for fieldname, attribute, value in (
				(field.get("fieldname"), "depends_on", field.get("depends_on")),
				(field.get("fieldname"), "mandatory_depends_on", field.get("mandatory_depends_on")),
				(field.get("fieldname"), "read_only_depends_on", field.get("read_only_depends_on")),
			)
			if value and "'Receipt'" in value and "doc.operation_type" in value
		]
		self.assertTrue(flow_conditions)
		for fieldname, attribute, value in flow_conditions:
			with self.subTest(field=fieldname, attribute=attribute):
				self.assertIn("'Transfer'", value)

	def test_app_never_rewrites_the_site_receipt_layout(self):
		"""The user arranges the Receipt in Customize Form; the app must not reorder or rewrite it."""
		writers = {
			path.relative_to(APP_DIR).as_posix()
			for path in APP_DIR.rglob("*")
			if path.suffix in (".py", ".js")
			and "tests" not in path.parts
			and not path.name.startswith("test_")
			and LAYOUT_WRITERS.search(path.read_text(encoding="utf-8", errors="replace"))
		}
		self.assertEqual(writers, LAYOUT_WRITER_ALLOWLIST)

		install = (APP_DIR / "install.py").read_text(encoding="utf-8")
		self.assertNotIn(DOCTYPE, install)
		self.assertNotIn(PAIR, install)
		self.assertTrue(frappe.db.exists("Patch Log", {"patch": ABANDONED_PATCH}), "the cleanup patch never runs again")
		self.assertIsNone(frappe.get_meta(DOCTYPE).get_field("receipt_receiver_currency"))

		fixtures = json.dumps(frappe.get_hooks("fixtures", app_name=APP))
		for doctype in ("Property Setter", "Custom Field", DOCTYPE, PAIR):
			self.assertNotIn(doctype, fixtures)

		for name in ("smartprocess_accounting_document", "smartprocess_accounting_pair"):
			definition = json.loads((FORM_DIR.parent / name / f"{name}.json").read_text(encoding="utf-8"))
			self.assertFalse([field for field in definition["field_order"] if field.startswith("custom_")], name)

	def test_row_currency_is_a_read_only_mirror_outside_the_grid(self):
		meta = frappe.get_meta(PAIR)
		currency = meta.get_field("receipt_currency")
		self.assertEqual((currency.hidden, currency.read_only, currency.in_list_view), (0, 1, 0))
		self.assertFalse(meta.get_field("credit_exchange_rate").hidden)
		self.assertTrue(meta.get_field("credit_company_amount").read_only)
		positions = [meta.get_field(fieldname).idx for fieldname in GRID_COLUMNS]
		self.assertEqual(positions, sorted(positions))

	def test_form_script_includes_every_receipt_module(self):
		script = render_include(FORM_SCRIPT.read_text(encoding="utf-8"))
		self.assertNotIn("{% include", script)
		for name in (
			"spReceiptConfig",
			"spReceiptNumbers",
			"spReceiptForm",
			"spReceiptOperation",
			"spReceiptHeader",
			"spReceiptPayerHeader",
			"spReceiptRowQueries",
			"spReceiptRowEvents",
			"spReceiptValidation",
			"spReceiptSummary",
			"spReceiptSettlement",
			"spReceiptConversionStatus",
		):
			self.assertIn(f"const {name} = {{", script)
		self.assertIn("receipt_api.preview_receipt", script)
		self.assertIn('frm.ignore_doctypes_on_cancel_all = ["SmartProcess Accounting Posting", "Payment Entry"]', script)
		for legacy in ("smartprocess_receipt_stage", "get_receipt_receiver_total", "frappe.client.set_value"):
			self.assertNotIn(legacy, script)

	def test_receipt_css_keeps_grid_inside_the_form(self):
		css = CSS.read_text(encoding="utf-8")
		self.assertIn("overflow-x: auto", css)
		self.assertIn("max-width: 100%", css)
		self.assertNotIn("100vw", css)
		for fieldname in GRID_COLUMNS:
			self.assertIn(f'data-fieldname="{fieldname}"', css)
		for fieldname in ("debit_account", "debit_amount", "debit_exchange_rate", "debit_company_amount"):
			self.assertIn(f'data-fieldname="{fieldname}"', css)
		self.assertNotIn('data-fieldname="receipt_currency"', css)
		self.assertIn("[dir=\"rtl\"] .sp-receipt-wide-grid .awesomplete > ul", css)
		self.assertIn("[role=\"listbox\"].awesomplete-align-right", css)
		self.assertIn("left: auto", css)
		self.assertIn("right: 0", css)
		self.assertNotIn("position: static", css)
