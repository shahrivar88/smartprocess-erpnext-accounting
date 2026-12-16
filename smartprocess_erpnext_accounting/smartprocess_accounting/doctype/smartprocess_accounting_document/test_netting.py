from decimal import Decimal

import frappe

from smartprocess_erpnext_accounting.smartprocess_accounting.netting import preview_balances

from .v2_test_support import (
	BASE,
	BASE_BANK,
	COMPANY,
	CUSTOMER_BASE,
	PAYABLE_BASE,
	RECEIVABLE_BASE,
	SUPPLIER_BASE,
	V2IntegrationTestCase,
)


class TestNetting(V2IntegrationTestCase):
	def netting(self, mode, amount):
		doc = self.document([], operation_type="Netting")
		doc.update(
			{
				"general_description": "Netting regression",
				"netting_mode": mode,
				"netting_currency": BASE,
				"netting_amount": amount,
				"netting_source_party_type": "Customer",
				"netting_source_party": CUSTOMER_BASE,
				"netting_source_account": RECEIVABLE_BASE,
				"netting_target_party_type": "Supplier",
				"netting_target_party": SUPPLIER_BASE,
				"netting_target_account": PAYABLE_BASE,
			}
		)

		return doc

	def balances(self, doc):
		result = preview_balances(
			COMPANY, doc.posting_date, BASE,
			{
				side: {key: doc.get(f"netting_{side}_{key}") for key in ("account", "party_type", "party")}
				for side in ("source", "target")
			},
		)
		return tuple(Decimal(result[side]["amount"]) for side in ("source", "target"))

	def test_transfer_posts_both_party_ledgers_and_reverses(self):
		self.submit_base_transfer()
		doc = self.netting("Transfer Balance", 25)
		before = self.balances(doc)
		doc.insert().submit()
		self.assertEqual(self.balances(doc), (before[0] - 25, before[1] + 25))
		pair = doc.operational_pairs[0]
		self.assertEqual((pair.debit_party, pair.credit_party), (SUPPLIER_BASE, CUSTOMER_BASE))
		posting = frappe.db.get_value("SmartProcess Accounting Posting", {"source_document": doc.name}, "name")
		self.assertTrue(posting)
		gl = frappe.get_all("GL Entry", filters={"voucher_no": posting, "is_cancelled": 0}, pluck="account")
		self.assertCountEqual(gl, [PAYABLE_BASE, RECEIVABLE_BASE])
		ple = frappe.get_all("Payment Ledger Entry", filters={"voucher_no": posting, "delinked": 0}, pluck="party")
		self.assertCountEqual(ple, [SUPPLIER_BASE, CUSTOMER_BASE])
		self.assertNotIn(BASE_BANK, gl)
		doc.cancel()
		self.assertEqual(self.balances(doc), before)

	def test_overdraw_cannot_save(self):
		self.submit_base_transfer()
		doc = self.netting("Transfer Balance", 1)
		doc.netting_amount = abs(self.balances(doc)[0]) + 1
		with self.assertRaises(frappe.ValidationError):
			doc.insert()
