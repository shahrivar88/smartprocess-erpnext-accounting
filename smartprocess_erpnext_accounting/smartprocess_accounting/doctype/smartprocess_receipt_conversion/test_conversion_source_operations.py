"""Conversion sources: submitted Receipt, Payment and Transfer documents.

Also covers one source row split across several target rows and the two direct
(non-party) operations that the document grid already supports. Every test
rolls back, and the fixtures reuse the proof Company masters.
"""

from __future__ import annotations

from decimal import Decimal

import frappe
from frappe.utils import nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_api import (
	get_conversion_legs,
	make_receipt_conversion,
)

from .conversion_test_support import CONVERSION, HUNDRED_M, ConversionFixtures

DOCUMENT = "SmartProcess Accounting Document"
EXPENSE = "Administrative Expenses - SPV2"


class TestConversionSourceOperations(ConversionFixtures):
	COMPANY = "SP V2 Proof Company"
	BASE = "XBA"

	def setUp(self):
		frappe.set_user("Administrator")
		if not frappe.get_single_value("SmartProcess Accounting Settings", "enable_v2_posting"):
			self.skipTest("V2 posting is disabled on this site.")
		from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_accounting_document.v2_test_support import (
			pin_accounting_settings,
		)

		pin_accounting_settings(enable_payment_entry_settlement=0)
		self.target = self.foreign_currency()
		self.customer, self.receivable = self.customer_with_account(self.base)
		self.target_customer, self.target_receivable = self.customer_with_account(self.target)
		self.target_receiver = self.generic_account(self.target)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.clear_document_cache("SmartProcess Accounting Settings", "SmartProcess Accounting Settings")

	def gl(self, conversion):
		return frappe.get_all(
			"GL Entry",
			filters={"voucher_type": CONVERSION, "voucher_no": conversion.name, "is_cancelled": 0},
			fields=[
				"voucher_detail_no",
				"account",
				"account_currency",
				"party_type",
				"party",
				"debit",
				"credit",
				"debit_in_account_currency",
				"credit_in_account_currency",
				"against_voucher_type",
				"against_voucher",
				"remarks",
			],
		)

	def legs(self, doc):
		return sorted(doc.legs, key=lambda leg: leg.source_side != "Receiver")

	def amount(self, row, side):
		self.assertTrue(row[side], f"{row.account} is not on the {side} side")
		return Decimal(str(row[f"{side}_in_account_currency"])), Decimal(str(row[side]))

	def assertPair(self, conversion, leg, reversal, target):
		rows = [row for row in self.gl(conversion) if row.voucher_detail_no == leg.name]
		self.assertEqual(len(rows), 2)
		by_account = {row.account: row for row in rows}
		base = Decimal(str(leg.conversion_amount))
		source_row, target_row = by_account[reversal[0]], by_account[target[0]]
		self.assertEqual(self.amount(source_row, reversal[1]), (Decimal(reversal[2]), base))
		self.assertEqual(self.amount(target_row, target[1]), (Decimal(target[2]), base))
		self.assertEqual(source_row.account_currency, self.base)
		self.assertEqual(target_row.account_currency, self.target)
		self.assertEqual(
			(source_row.against_voucher_type, source_row.against_voucher),
			("SmartProcess Accounting Posting", leg.source_posting),
		)

	def transfer(self):
		return (
			frappe.get_doc(
				{
					"doctype": DOCUMENT,
					"operation_type": "Transfer",
					"company": self.company,
					"posting_date": nowdate(),
					"general_reference": frappe.generate_hash(length=10),
					"receipt_payer_currency": self.base,
					"receipt_credit_currency": self.base,
					"receipt_receiver_kind": "سایر حساب‌ها",
					"receipt_payer_account": self.generic_account(self.base),
					"operational_pairs": [
						{
							"receipt_recipient_type": "Customer",
							"receipt_recipient": self.customer,
							"credit_account": self.receivable,
							"credit_amount": str(HUNDRED_M),
						}
					],
				}
			)
			.insert()
			.submit()
		)

	def payment(self):
		doc = frappe.get_doc(
			{
				"doctype": DOCUMENT,
				"operation_type": "Payment",
				"company": self.company,
				"posting_date": nowdate(),
				"general_reference": frappe.generate_hash(length=10),
				"receipt_payer_currency": self.base,
				"receipt_credit_currency": self.base,
				"receipt_receiver_kind": "سایر حساب‌ها",
				"receipt_payer_account": "Earnest Money - SPV2",
				"operational_pairs": [
					{
						"receipt_recipient_type": "Customer",
						"receipt_recipient": self.customer,
						"debit_account": self.receivable,
						"debit_amount": str(HUNDRED_M),
					}
				],
			}
		)
		doc.insert()
		doc.submit()
		return doc

	def convert_payer(self, document, amount, *, submit=True):
		leg = next(
			leg
			for leg in make_receipt_conversion(document.name, self.target).legs
			if leg.source_side == "Payer"
		)
		leg.update(
			{
				"conversion_amount": amount,
				"target_rate": "90000",
				"target_party_type": "Customer",
				"target_party": self.target_customer,
				"target_account": self.target_receivable,
			}
		)
		doc = make_receipt_conversion(document.name, self.target)
		doc.legs = []
		doc.append("legs", leg)
		doc.insert()
		if submit:
			doc.submit()
		return doc

	def test_payment_is_a_source_and_its_payer_and_receiver_have_their_real_sides(self):
		payment = self.payment()
		draft = make_receipt_conversion(payment.name, self.target)
		legs = {leg.source_side: leg for leg in draft.legs}
		self.assertEqual(set(legs), {"Receiver", "Payer"})
		self.assertEqual(
			(legs["Receiver"].source_account, legs["Receiver"].source_party), (self.receivable, self.customer)
		)
		self.assertEqual(legs["Payer"].source_account, "Earnest Money - SPV2")
		self.assertEqual(legs["Payer"].source_party, None)

		conversion = self.convert_payer(payment, "50000000")
		payer = next(leg for leg in self.legs(conversion) if leg.source_side == "Payer")
		self.assertPair(
			conversion,
			payer,
			("Earnest Money - SPV2", "debit", "50000000"),
			(self.target_receivable, "credit", "556"),
		)
		remaining = {
			leg.source_side: Decimal(str(leg.remaining_amount))
			for leg in make_receipt_conversion(payment.name, self.target).legs
		}
		self.assertEqual(remaining["Payer"], HUNDRED_M - Decimal("50000000"))
		self.assertEqual(remaining["Receiver"], HUNDRED_M)

	def test_payment_fee_row_is_never_a_separate_conversion_source(self):
		settings = frappe.get_single("SmartProcess Accounting Settings")
		settings.payment_fee_account = "Bank Charges - SPV2"
		settings.save()
		frappe.clear_document_cache("SmartProcess Accounting Settings", "SmartProcess Accounting Settings")
		doc = frappe.get_doc(
			{
				"doctype": DOCUMENT,
				"operation_type": "Payment",
				"company": self.company,
				"posting_date": nowdate(),
				"general_reference": frappe.generate_hash(length=10),
				"receipt_payer_currency": self.base,
				"receipt_credit_currency": self.base,
				"receipt_receiver_kind": "سایر حساب‌ها",
				"receipt_payer_account": "Earnest Money - SPV2",
				"operational_pairs": [
					{
						"receipt_recipient_type": "Customer",
						"receipt_recipient": self.customer,
						"debit_account": self.receivable,
						"debit_amount": str(HUNDRED_M),
						"payment_fee": "5",
					}
				],
			}
		)
		doc.insert()
		doc.submit()
		draft = make_receipt_conversion(doc.name, self.target)
		legs = {leg.source_side: leg for leg in draft.legs}
		self.assertEqual(Decimal(str(legs["Receiver"].original_amount)), HUNDRED_M)
		self.assertEqual(Decimal(str(legs["Payer"].original_amount)), HUNDRED_M + Decimal("5"))
		self.assertNotIn("Bank Charges - SPV2", {leg.source_account for leg in draft.legs})
		receiver = legs["Receiver"]
		receiver.update(
			{
				"conversion_amount": str(HUNDRED_M),
				"target_rate": "90000",
				"target_party_type": "Customer",
				"target_party": self.target_customer,
				"target_account": self.target_receivable,
			}
		)
		conversion = make_receipt_conversion(doc.name, self.target)
		conversion.legs = []
		conversion.append("legs", receiver)
		conversion.insert()
		conversion.submit()
		self.assertPair(
			conversion,
			next(leg for leg in self.legs(conversion) if leg.source_side == "Receiver"),
			(self.receivable, "credit", str(HUNDRED_M)),
			(self.target_receivable, "debit", "1111"),
		)

	def test_payment_receiver_side_reverses_the_row_debit(self):
		payment = self.payment()
		draft = make_receipt_conversion(payment.name, self.target)
		receiver = next(leg for leg in draft.legs if leg.source_side == "Receiver")
		receiver.update(
			{
				"conversion_amount": "40000000",
				"target_rate": "90000",
				"target_party_type": "Customer",
				"target_party": self.target_customer,
				"target_account": self.target_receivable,
			}
		)
		doc = make_receipt_conversion(payment.name, self.target)
		doc.legs = []
		doc.append("legs", receiver)
		conversion = doc.insert()
		conversion.submit()
		self.assertPair(
			conversion,
			next(leg for leg in self.legs(conversion) if leg.source_side == "Receiver"),
			(self.receivable, "credit", "40000000"),
			(self.target_receivable, "debit", "444"),
		)

	def test_transfer_is_a_source_with_the_receipt_ledger(self):
		transfer = self.transfer()
		draft = make_receipt_conversion(transfer.name, self.target)
		self.assertEqual({leg.source_side for leg in draft.legs}, {"Receiver", "Payer"})
		conversion = self.convert_payer(transfer, "30000000")
		payer = next(leg for leg in self.legs(conversion) if leg.source_side == "Payer")
		self.assertPair(
			conversion,
			payer,
			(self.receivable, "debit", "30000000"),
			(self.target_receivable, "credit", "333"),
		)
		self.assertEqual(
			frappe.db.get_value(DOCUMENT, transfer.name, "operation_type"),
			"Transfer",
		)

	def test_draft_and_cancelled_sources_are_rejected(self):
		payment = self.payment()
		transfer = self.transfer()
		for document in (payment, transfer):
			document.cancel()
			with self.assertRaisesRegex(frappe.ValidationError, "must be submitted"):
				make_receipt_conversion(document.name, self.target)
		draft = frappe.get_doc(
			{
				"doctype": DOCUMENT,
				"operation_type": "Payment",
				"company": self.company,
				"posting_date": nowdate(),
				"general_reference": frappe.generate_hash(length=10),
				"receipt_payer_currency": self.base,
				"receipt_credit_currency": self.base,
				"receipt_receiver_kind": "سایر حساب‌ها",
				"receipt_payer_account": "Earnest Money - SPV2",
				"operational_pairs": [
					{
						"receipt_recipient_type": "Customer",
						"receipt_recipient": self.customer,
						"debit_account": self.receivable,
						"debit_amount": "1000",
					}
				],
			}
		)
		draft.insert()
		with self.assertRaisesRegex(frappe.ValidationError, "must be submitted"):
			make_receipt_conversion(draft.name, self.target)

	def test_one_source_row_splits_across_two_target_rows(self):
		receipt = self.submitted_receipt()
		base = make_receipt_conversion(receipt.name, self.target)
		payer = next(leg for leg in base.legs if leg.source_side == "Payer")
		doc = make_receipt_conversion(receipt.name, self.target)
		doc.legs = []
		for amount in ("40000000", "60000000"):
			row = payer.as_dict(
				no_default_fields=True, no_child_table_fields=True, no_private_properties=True
			)
			row.update(
				{
					"conversion_amount": amount,
					"target_rate": "90000",
					"target_party_type": "Customer",
					"target_party": self.target_customer,
					"target_account": self.target_receivable,
				}
			)
			doc.append("legs", row)
		conversion = doc.insert()
		conversion.submit()
		paid = [leg for leg in self.legs(conversion) if leg.source_side == "Payer"]
		self.assertEqual(
			[Decimal(str(leg.conversion_amount)) for leg in paid], [Decimal("40000000"), Decimal("60000000")]
		)
		self.assertEqual(len(self.gl(conversion)), 4)
		remaining = {
			leg.source_side: Decimal(str(leg.remaining_amount))
			for leg in make_receipt_conversion(receipt.name, self.target).legs
		}
		self.assertEqual(remaining["Payer"], 0)

	def test_split_may_not_exceed_the_shared_remaining_amount(self):
		receipt = self.submitted_receipt()
		base = make_receipt_conversion(receipt.name, self.target)
		payer = next(leg for leg in base.legs if leg.source_side == "Payer")
		doc = make_receipt_conversion(receipt.name, self.target)
		doc.legs = []
		for amount in ("80000000", "30000000"):
			row = payer.as_dict(
				no_default_fields=True, no_child_table_fields=True, no_private_properties=True
			)
			row.update(
				{
					"conversion_amount": amount,
					"target_rate": "90000",
					"target_party_type": "Customer",
					"target_party": self.target_customer,
					"target_account": self.target_receivable,
				}
			)
			doc.append("legs", row)
		with self.assertRaisesRegex(frappe.ValidationError, "for this source row exceeds the remaining"):
			doc.insert()

	def test_split_is_bounded_by_earlier_submitted_conversions(self):
		receipt = self.submitted_receipt()
		self.convert_payer(receipt, "70000000")
		base = make_receipt_conversion(receipt.name, self.target)
		payer = next(leg for leg in base.legs if leg.source_side == "Payer")
		doc = make_receipt_conversion(receipt.name, self.target)
		doc.legs = []
		for amount in ("20000000", "20000000"):
			row = payer.as_dict(
				no_default_fields=True, no_child_table_fields=True, no_private_properties=True
			)
			row.update(
				{
					"conversion_amount": amount,
					"target_rate": "90000",
					"target_party_type": "Customer",
					"target_party": self.target_customer,
					"target_account": self.target_receivable,
				}
			)
			doc.append("legs", row)
		with self.assertRaisesRegex(frappe.ValidationError, "for this source row exceeds the remaining"):
			doc.insert()

	def test_balance_conversion_accepts_a_payment_posting(self):
		payment = self.payment()
		posting = frappe.get_value(
			"SmartProcess Accounting Posting", {"source_document": payment.name, "docstatus": 1}, "name"
		)
		from smartprocess_erpnext_accounting.smartprocess_accounting.balance_conversion_sources import (
			balance_conversion_sources,
		)

		picture = balance_conversion_sources(
			self.company, "Customer", self.customer, self.receivable, nowdate()
		)
		self.assertEqual(picture.side, "debit")
		self.assertGreater(picture.max_convertible, 0)
		self.assertIn(posting, {source.item.voucher_no for source in picture.eligible()})

	def test_balance_conversion_accepts_a_transfer_posting(self):
		transfer = self.transfer()
		posting = frappe.get_value(
			"SmartProcess Accounting Posting", {"source_document": transfer.name, "docstatus": 1}, "name"
		)
		from smartprocess_erpnext_accounting.smartprocess_accounting.balance_conversion_sources import (
			balance_conversion_sources,
		)

		picture = balance_conversion_sources(
			self.company, "Customer", self.customer, self.receivable, nowdate()
		)
		self.assertEqual(picture.side, "credit")
		self.assertGreater(picture.max_convertible, 0)
		self.assertIn(posting, {source.item.voucher_no for source in picture.eligible()})

	def test_get_conversion_legs_accepts_all_three_operations(self):
		for document in (self.submitted_receipt(), self.payment(), self.transfer()):
			with self.subTest(document.operation_type):
				result = get_conversion_legs(document.name, self.target)
				self.assertNotIn("error", result)
				self.assertEqual({leg["source_side"] for leg in result["legs"]}, {"Receiver", "Payer"})

	def test_direct_expense_payment_without_a_party(self):
		doc = frappe.get_doc(
			{
				"doctype": DOCUMENT,
				"operation_type": "Payment",
				"company": self.company,
				"posting_date": nowdate(),
				"general_reference": frappe.generate_hash(length=10),
				"receipt_payer_currency": self.base,
				"receipt_credit_currency": self.base,
				"receipt_receiver_kind": "سایر حساب‌ها",
				"receipt_payer_account": "Earnest Money - SPV2",
				"operational_pairs": [
					{
						"receipt_recipient_type": "Account",
						"debit_account": EXPENSE,
						"debit_amount": "1000000",
					}
				],
			}
		)
		doc.insert()
		doc.submit()
		rows = frappe.get_all(
			"GL Entry",
			filters={
				"voucher_type": "SmartProcess Accounting Posting",
				"voucher_no": [
					"in",
					frappe.get_all(
						"SmartProcess Accounting Posting", filters={"source_document": doc.name}, pluck="name"
					),
				],
				"is_cancelled": 0,
			},
			fields=["account", "debit", "credit", "party_type", "party"],
		)
		by_account = {row.account: row for row in rows}
		self.assertEqual(Decimal(str(by_account[EXPENSE].debit)), Decimal("1000000"))
		self.assertEqual((by_account[EXPENSE].party_type, by_account[EXPENSE].party), (None, None))
		self.assertEqual(Decimal(str(by_account["Earnest Money - SPV2"].credit)), Decimal("1000000"))
		self.assertFalse(
			frappe.get_all(
				"Payment Ledger Entry",
				filters={
					"voucher_type": "SmartProcess Accounting Posting",
					"voucher_no": [
						"in",
						frappe.get_all(
							"SmartProcess Accounting Posting",
							filters={"source_document": doc.name},
							pluck="name",
						),
					],
					"delinked": 0,
				},
			)
		)
		doc.cancel()
		self.assertEqual(
			frappe.db.count(
				"GL Entry",
				{
					"voucher_type": "SmartProcess Accounting Posting",
					"voucher_no": [
						"in",
						frappe.get_all(
							"SmartProcess Accounting Posting",
							filters={"source_document": doc.name},
							pluck="name",
						),
					],
					"is_cancelled": 0,
				},
			),
			0,
		)

	def test_direct_receipt_without_a_party(self):
		doc = frappe.get_doc(
			{
				"doctype": DOCUMENT,
				"operation_type": "Receipt",
				"company": self.company,
				"posting_date": nowdate(),
				"general_reference": frappe.generate_hash(length=10),
				"receipt_payer_currency": self.base,
				"receipt_credit_currency": self.base,
				"receipt_receiver_kind": "سایر حساب‌ها",
				"receipt_payer_account": "Earnest Money - SPV2",
				"operational_pairs": [
					{
						"receipt_recipient_type": "Account",
						"credit_account": "Proof Base Clearing - SPV2",
						"credit_amount": "1000000",
					}
				],
			}
		)
		doc.insert()
		doc.submit()
		postings = frappe.get_all(
			"SmartProcess Accounting Posting", filters={"source_document": doc.name}, pluck="name"
		)
		self.assertEqual(
			frappe.db.count(
				"Payment Ledger Entry",
				{
					"voucher_type": "SmartProcess Accounting Posting",
					"voucher_no": ["in", postings],
					"delinked": 0,
				},
			),
			0,
		)
		self.assertEqual(
			len(
				frappe.get_all(
					"GL Entry",
					filters={
						"voucher_type": "SmartProcess Accounting Posting",
						"voucher_no": ["in", postings],
						"is_cancelled": 0,
					},
				)
			),
			2,
		)
