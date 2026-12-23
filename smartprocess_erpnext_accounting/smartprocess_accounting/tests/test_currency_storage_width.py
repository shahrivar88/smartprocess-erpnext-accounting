"""Metadata contract for large monetary values; no database writes."""
import json
from pathlib import Path
import unittest
from decimal import Decimal

DOCTYPES = {
    "smartprocess_accounting_document": 4,
    "smartprocess_accounting_pair": 5,
    "smartprocess_balance_conversion_target": 2,
    "smartprocess_conversion_row": 2,
    "smartprocess_currency_conversion": 3,
    "smartprocess_receipt_conversion": 7,
    "smartprocess_receipt_conversion_leg": 6,
    "smartprocess_settlement_allocation": 2,
    "smartprocess_native_posting_link": 1,
}

def monetary_fields():
    root = Path(__file__).resolve().parents[1] / "doctype"
    for name, count in DOCTYPES.items():
        meta = json.loads((root / name / (name + ".json")).read_text())
        fields = [f for f in meta["fields"] if f["fieldtype"] == "Currency"]
        yield meta["name"], fields, count


class TestCurrencyStorageWidth(unittest.TestCase):
    def test_all_owned_monetary_columns_have_native_width_24(self):
        for doctype, fields, count in monetary_fields():
            self.assertEqual(len(fields), count, doctype)
            for field in fields:
                self.assertEqual(field["length"], 24, (doctype, field["fieldname"]))
                self.assertIn(field.get("precision"), (None, "", "9", 9))

    def test_reported_overflow_is_representable_without_losing_scale(self):
        maximum = Decimal("999999999999999.999999999")
        for value in ("1056452893750", "1014482881000", "999999999999999.999999999"):
            amount = Decimal(value)
            self.assertLessEqual(abs(amount), maximum)
            self.assertEqual(amount.quantize(Decimal("0.000000001")), amount)

    def test_native_schema_definition_if_frappe_is_available(self):
        try:
            from frappe.database.schema import get_definition
            import frappe
        except ImportError:
            self.skipTest("Frappe not installed")
        if not getattr(frappe.local, "db", None):
            self.skipTest("No initialized Frappe site")
        for doctype, fields, _ in monetary_fields():
            for field in fields:
                definition = get_definition("Currency", precision=field.get("precision"), length=field["length"])
                self.assertEqual(definition.lower(), "decimal(24,9)", (doctype, field["fieldname"]))


    def test_installed_mariadb_columns_if_site_available(self):
        try:
            import frappe
        except ImportError:
            self.skipTest("Frappe not installed")
        if not getattr(frappe.local, "db", None):
            self.skipTest("No initialized Frappe site")
        if frappe.db.db_type != "mariadb":
            self.skipTest("MariaDB schema check")
        for doctype, fields, _ in monetary_fields():
            columns = frappe.db.sql(
                """select column_name, numeric_precision, numeric_scale
                   from information_schema.columns
                   where table_schema = database() and table_name = %s""",
                ("tab" + doctype,), as_dict=True,
            )
            actual = {row.column_name: (row.numeric_precision, row.numeric_scale) for row in columns}
            for field in fields:
                self.assertEqual(actual.get(field["fieldname"]), (24, 9), (doctype, field["fieldname"]))


if __name__ == "__main__":
    unittest.main()
