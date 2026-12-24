"""Party Type account compatibility matches ERPNext core.

Shareholder current accounts are Payable and intermediary current accounts are
Receivable, per currency. Both debit and credit movements stay valid on the
compatible account; a differently classified account is rejected by the app
before posting and by core Journal Entry / Payment Entry validation.
"""

from __future__ import annotations

import frappe

from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_accounting_document.v2_test_support import (
    AccountingFixtureTestCase,
    party_naming_series,
    pin_accounting_settings,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.v2_validation import validate_party

INTERMEDIARY = "SmartProcess Financial Intermediary"
SHAREHOLDER = "Shareholder"


class TestPartyAccountDirection(AccountingFixtureTestCase):
    def setUp(self):
        super().setUp()
        frappe.set_user("Administrator")
        self.company = frappe.defaults.get_global_default("company")
        pin_accounting_settings(
            enable_shareholder_accounting=1,
            show_shareholder_in_smart_document=1,
        )
        self.intermediary = frappe.get_doc(
            {
                "doctype": INTERMEDIARY,
                "naming_series": "SP-FI-.YYYY.-.#####",
                "intermediary_name": "SP UAT Direction Intermediary",
                "default_company": self.company,
            }
        ).insert()
        self.shareholder = frappe.get_doc(
            {
                "doctype": SHAREHOLDER,
                "naming_series": "ACC-SH-.YYYY.-",
                "title": "SP UAT Direction Shareholder",
                "company": self.company,
            }
        ).insert()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.clear_document_cache("SmartProcess Accounting Settings", "SmartProcess Accounting Settings")
        frappe.db.rollback()
        super().tearDown()

    def assert_rejected(self, party_type, party, account_type, required):
        with self.assertRaises(frappe.ValidationError) as caught:
            validate_party(party_type, party, account_type)
        message = str(caught.exception)
        self.assertIn("سازگار نیست", message)
        self.assertIn(f"requires an Account of type {required}", message)
        self.assertIn(account_type, message)

    def test_intermediary_requires_receivable_and_rejects_payable(self):
        validate_party(INTERMEDIARY, self.intermediary.name, "Receivable")
        self.assert_rejected(INTERMEDIARY, self.intermediary.name, "Payable", "Receivable")
        self.assert_rejected(INTERMEDIARY, self.intermediary.name, "Bank", "Receivable")

    def test_shareholder_requires_payable_and_rejects_receivable(self):
        validate_party(SHAREHOLDER, self.shareholder.name, "Payable")
        self.assert_rejected(SHAREHOLDER, self.shareholder.name, "Receivable", "Payable")
        self.assert_rejected(SHAREHOLDER, self.shareholder.name, "Equity", "Payable")

    def test_customer_and_supplier_still_require_their_own_direction(self):
        customer = frappe.get_all("Customer", pluck="name", limit=1)[0]
        supplier = frappe.db.get_value("Supplier", {}, "name")
        if not supplier:
            supplier = frappe.get_doc(
                {
                    "doctype": "Supplier",
                    "naming_series": party_naming_series("Supplier"),
                    "supplier_name": "SP UAT Direction Supplier",
                    "supplier_type": "Company",
                }
            ).insert().name
        self.assert_rejected("Customer", customer, "Payable", "Receivable")
        self.assert_rejected("Supplier", supplier, "Receivable", "Payable")
