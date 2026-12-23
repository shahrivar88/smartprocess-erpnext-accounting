"""Conversion sources: submitted Receipt, Payment and Transfer documents.

Also covers one source row split across several target rows and the two direct
(non-party) operations that the document grid already supports. Every test
rolls back, and the fixtures reuse the proof Company masters.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.utils import nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_api import (
	get_conversion_legs,
	get_target_suggestion,
	make_receipt_conversion,
	preview_conversion_sides,
)

from smartprocess_erpnext_accounting.smartprocess_accounting.posting_series import plan_posting_series, parse_posting_name
from smartprocess_erpnext_accounting.smartprocess_accounting.precision_test_support import pin_currency_precision

from .conversion_test_support import CONVERSION, HUNDRED_M, POSTING, ConversionFixtures

DOCUMENT = "SmartProcess Accounting Document"
EXPENSE = "Administrative Expenses - SPV2"


class TestConversionSourceOperations(ConversionFixtures):
	COMPANY = "SP V2 Proof Company"
	BASE = "XBA"

	def setUp(self):
		self.enterContext(pin_currency_precision(2))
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

	def transfer(self, amount=HUNDRED_M):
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
							"credit_amount": str(amount),
						}
					],
				}
			)
			.insert()
			.submit()
		)

	def customer_transfer(self, amount=HUNDRED_M):
		return (
			frappe.get_doc(
				{
					"doctype": DOCUMENT,
					"operation_type": "Transfer",
					"company": self.company,
					"posting_date": nowdate(),
					"general_reference": frappe.generate_hash(length=10),
					"receipt_payer_currency": self.base,
					"receipt_payer_account": self.receivable,
					"receipt_payer_exchange_rate": 1,
					"receipt_credit_currency": self.base,
					"receipt_payer_type": "Customer",
					"receipt_payer": self.customer,
					"receipt_receiver_kind": "Customer",
					"operational_pairs": [
						{
							"receipt_recipient_type": "Account",
							"receipt_currency": self.base,
							"credit_account": self.generic_account(self.base),
							"credit_amount": str(amount),
							"credit_exchange_rate": 1,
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

	def test_new_posting_uses_the_independent_yearly_counter(self):
		names_before = frappe.get_all(POSTING, pluck="name", limit_page_length=0)
		plan_before = plan_posting_series(names_before)
		empty_before = frappe.db.sql("select `current` from `tabSeries` where name=%s", ("",))[0][0]
		payment = self.payment()
		names_after = frappe.get_all(POSTING, pluck="name", limit_page_length=0)
		plan_after = plan_posting_series(names_after)
		new_names = frappe.get_all(POSTING, filters={"source_document": payment.name}, pluck="name")
		new_parsed = [parse_posting_name(name) for name in new_names]
		self.assertTrue(new_parsed and all(new_parsed))
		year = max(item[0] for item in new_parsed)
		self.assertTrue(all(item[0] == year for item in new_parsed))
		self.assertGreater(max(item[1] for item in new_parsed), plan_before.get(year, 0))
		key = f"SP-POST-{year}-"
		current = frappe.db.sql("select `current` from `tabSeries` where name=%s", (key,))[0][0]
		self.assertGreaterEqual(current, plan_after[year])
		self.assertEqual(frappe.db.sql("select `current` from `tabSeries` where name=%s", ("",))[0][0], empty_before)
		self.assertTrue(frappe.db.exists(POSTING, {"source_document": payment.name}))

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
			(self.target_receivable, "credit", "555.56"),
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
		self.assertEqual(Decimal(str(legs["Payer"].original_amount)), HUNDRED_M)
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
			(self.target_receivable, "debit", "1111.11"),
		)

	def test_payment_with_the_same_row_and_fee_account_is_still_safe(self):
		settings = frappe.get_single("SmartProcess Accounting Settings")
		settings.payment_fee_account = EXPENSE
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
						"receipt_recipient_type": "Account",
						"debit_account": EXPENSE,
						"debit_amount": str(HUNDRED_M),
						"payment_fee": "5",
					}
				],
			}
		)
		doc.insert()
		doc.submit()
		pair = frappe.get_all(
			"SmartProcess Accounting Pair",
			filters={"parent": doc.name, "parentfield": "operational_pairs"},
			pluck="name",
		)[0]
		from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
			load_source_leg,
		)

		main = load_source_leg(doc.name, pair, "Receiver")
		self.assertEqual(main.original_amount, HUNDRED_M)
		self.assertEqual(main.account, EXPENSE)
		draft = make_receipt_conversion(doc.name, self.target)
		self.assertEqual([leg.source_side for leg in draft.legs], ["Payer"])
		self.assertEqual(Decimal(str(draft.legs[0].original_amount)), HUNDRED_M)
		result = get_conversion_legs(doc.name, self.target)
		self.assertEqual(result["expense_sides"], 1)
		self.assertEqual(result["foreign_sides"], 0)
		conversion = self.convert_payer(doc, str(HUNDRED_M))
		self.assertPair(
			conversion,
			next(leg for leg in self.legs(conversion) if leg.source_side == "Payer"),
			("Earnest Money - SPV2", "debit", str(HUNDRED_M)),
			(self.target_receivable, "credit", "1111.11"),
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
			(self.target_receivable, "debit", "444.44"),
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
			(self.target_receivable, "credit", "333.33"),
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

	def test_transfer_conversion_blocks_source_cancel_and_cancel_restores_it(self):
		transfer = self.transfer()
		conversion = self.convert_payer(transfer, "50000000")
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel every linked Conversion"):
			frappe.get_doc(DOCUMENT, transfer.name).cancel()
		conversion.cancel()
		frappe.get_doc(DOCUMENT, transfer.name).cancel()
		self.assertEqual(frappe.db.get_value(DOCUMENT, transfer.name, "docstatus"), 2)

	def test_split_conversion_cancel_restores_the_source_capacity(self):
		receipt = self.submitted_receipt()
		base = make_receipt_conversion(receipt.name, self.target)
		payer = next(leg for leg in base.legs if leg.source_side == "Payer")
		doc = make_receipt_conversion(receipt.name, self.target)
		doc.legs = []
		for amount in ("40000000", "60000000"):
			row = payer.as_dict(no_default_fields=True, no_child_table_fields=True, no_private_properties=True)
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
		self.assertEqual(
			{leg.source_side: Decimal(str(leg.remaining_amount)) for leg in make_receipt_conversion(receipt.name, self.target).legs}["Payer"],
			0,
		)
		conversion.cancel()
		self.assertEqual(
			{leg.source_side: Decimal(str(leg.remaining_amount)) for leg in make_receipt_conversion(receipt.name, self.target).legs}["Payer"],
			HUNDRED_M,
		)

	def test_two_drafts_share_one_source_capacity(self):
		transfer = self.transfer()
		first = self.convert_payer(transfer, "60000000", submit=False)
		second = self.convert_payer(transfer, "60000000", submit=False)
		first.submit()
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the remaining"):
			frappe.get_doc("SmartProcess Receipt Conversion", second.name).submit()

	def test_transfer_uses_the_common_rate(self):
		transfer = self.transfer()
		doc = make_receipt_conversion(transfer.name, self.target)
		receiver, payer = self.legs(doc)
		receiver.update({"conversion_amount": "40000000", "target_account": self.target_receiver})
		payer.update(
			{
				"conversion_amount": "30000000",
				"target_party_type": "Customer",
				"target_party": self.target_customer,
				"target_account": self.target_receivable,
			}
		)
		doc.update({"use_common_rate": 1, "common_target_rate": "90000"})
		doc.insert()
		doc.submit()
		conversion = frappe.get_doc("SmartProcess Receipt Conversion", doc.name)
		self.assertEqual({Decimal(str(leg.target_rate)) for leg in self.legs(conversion)}, {Decimal("90000")})
		self.assertEqual(len(self.gl(conversion)), 4)

	def test_balance_conversion_from_a_transfer_posting(self):
		transfer = self.transfer()
		doc = frappe.get_doc(self.balance_values(self.customer))
		doc.update({"conversion_amount": "50000000", "target_rate": "90000"})
		doc.insert()
		doc.submit()
		self.assertGreater(Decimal(str(doc.max_convertible)), 0)
		rows = self.gl(doc)
		self.assertEqual(len(rows), 2)
		by_account = {row.account: row for row in rows}
		source = by_account[self.receivable]
		self.assertEqual(Decimal(str(source.debit)), Decimal("50000000"))
		self.assertEqual(Decimal(str(source.credit)), Decimal("0"))
		self.assertEqual(source.against_voucher, frappe.get_value("SmartProcess Accounting Posting", {"source_document": transfer.name, "docstatus": 1}, "name"))
		self.assertIn(self.target_receivable, by_account)
		doc.cancel()
		self.assertFalse([row for row in self.gl(doc) if not row.get("is_cancelled")])

	def test_legacy_single_target_balance_header_is_mirrored(self):
		transfer = self.transfer()
		values = self.balance_values(self.customer)
		values.update({"conversion_amount": "50000000", "target_rate": "90000"})
		doc = frappe.get_doc(values)
		doc.insert()
		doc.submit()
		stored = frappe.get_doc("SmartProcess Receipt Conversion", doc.name)
		self.assertEqual(len(stored.balance_targets), 1)
		self.assertEqual(Decimal(str(stored.balance_targets[0].conversion_amount)), Decimal("50000000"))
		self.assertEqual(len(stored.legs), 1)
		self.assertEqual(Decimal(str(stored.target_amount)), Decimal("555.56"))
		self.assertEqual(Decimal(str(stored.balance_remaining)), Decimal("50000000"))

	def test_saved_legacy_balance_draft_submits_directly_from_database(self):
		self.transfer()
		values = self.balance_values(self.customer)
		values.update({"conversion_amount": "50000000", "target_rate": "90000"})
		doc = frappe.get_doc(values)
		# Create the header-only fixture that predates the destination grid.
		with patch.object(type(doc), "validate"):
			doc.insert()

		saved_draft = frappe.get_doc(CONVERSION, doc.name)
		self.assertEqual(saved_draft.docstatus, 0)
		self.assertFalse(saved_draft.balance_targets)
		saved_draft.submit()  # The same load-and-submit path as the list action.

		stored = frappe.get_doc(CONVERSION, saved_draft.name)
		self.assertEqual(stored.docstatus, 1)
		self.assertEqual(len(stored.balance_targets), 1)
		target = stored.balance_targets[0]
		self.assertEqual(target.docstatus, 1)
		self.assertEqual(target.target_account, values["target_account"])
		self.assertEqual(Decimal(str(target.conversion_amount)), Decimal("50000000"))
		self.assertEqual(Decimal(str(target.target_rate)), Decimal("90000"))
		self.assertEqual(len(stored.legs), 1)
		self.assertEqual(len(self.gl(stored)), 2)

	def test_balance_multi_target_posts_each_destination(self):
		self.transfer()
		values = self.balance_values(self.customer)
		for field in ("conversion_amount", "target_rate", "target_party_type", "target_party", "target_account"):
			values[field] = None
		values["balance_targets"] = [
			{
				"conversion_amount": "30000000",
				"target_rate": "90000",
				"target_party_type": "Customer",
				"target_party": self.target_customer,
				"target_account": self.target_receivable,
			},
			{
				"conversion_amount": "20000000",
				"target_rate": "92000",
				"target_account": self.target_receiver,
			},
		]
		doc = frappe.get_doc(values)
		doc.insert()
		doc.submit()
		stored = frappe.get_doc("SmartProcess Receipt Conversion", doc.name)
		self.assertEqual(len(stored.balance_targets), 2)
		self.assertEqual(Decimal(str(stored.conversion_amount)), Decimal("50000000"))
		self.assertEqual(Decimal(str(stored.balance_remaining)), Decimal("50000000"))
		self.assertEqual(len(stored.legs), 2)
		self.assertEqual({leg.balance_target_idx for leg in stored.legs}, {1, 2})
		self.assertEqual(
			{leg.target_account for leg in stored.legs},
			{self.target_receivable, self.target_receiver},
		)
		self.assertEqual(len(self.gl(stored)), 4)
		self.assertEqual(
			sum((Decimal(str(leg.target_amount)) for leg in stored.legs), Decimal("0")),
			Decimal(str(stored.target_amount)),
		)
		stored.cancel()
		self.assertEqual(self.gl(stored), [])

	def test_balance_multi_target_over_capacity_is_rejected(self):
		self.transfer()
		values = self.balance_values(self.customer)
		for field in ("conversion_amount", "target_rate", "target_party_type", "target_party", "target_account"):
			values[field] = None
		values["balance_targets"] = [
			{"conversion_amount": "60000000", "target_rate": "90000", "target_account": self.target_receiver},
			{"conversion_amount": "50000000", "target_rate": "90000", "target_account": self.target_receiver},
		]
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the maximum convertible"):
			frappe.get_doc(values).insert()

	def test_balance_off_balance_multi_target_posts_without_consuming(self):
		transfer = self.transfer()
		values = self.balance_values(self.customer)
		for field in ("conversion_amount", "target_rate", "target_party_type", "target_party", "target_account"):
			values[field] = None
		values.update({"off_balance_conversion": 1, "off_balance_side": "Debit"})
		values["balance_targets"] = [
			{"conversion_amount": "20000000", "target_rate": "90000", "target_account": self.target_receiver},
			{"conversion_amount": "30000000", "target_rate": "92000", "target_account": self.target_receiver},
		]
		doc = frappe.get_doc(values)
		doc.insert()
		doc.submit()
		stored = frappe.get_doc("SmartProcess Receipt Conversion", doc.name)
		self.assertEqual({leg.source_pair for leg in stored.legs}, {"off-balance"})
		self.assertEqual(len(stored.legs), 2)
		self.assertEqual(len(self.gl(stored)), 4)
		self.assertTrue(
			all(
				row.against_voucher_type != "SmartProcess Accounting Posting"
				for row in frappe.get_all(
					"Payment Ledger Entry",
					filters={"voucher_no": stored.name, "delinked": 0},
					fields=["against_voucher_type"],
				)
			)
		)
		stored.cancel()

	def test_get_conversion_legs_accepts_all_three_operations(self):
		for document in (self.submitted_receipt(), self.payment(), self.transfer()):
			with self.subTest(document.operation_type):
				result = get_conversion_legs(document.name, self.target)
				self.assertNotIn("error", result)
				self.assertEqual({leg["source_side"] for leg in result["legs"]}, {"Receiver", "Payer"})

	def test_two_side_rows_are_independent_and_asymmetric(self):
		transfer = self.transfer(Decimal("1000000000"))
		draft = make_receipt_conversion(transfer.name, self.target)
		draft.conversion_rows_mode = 1
		draft.legs = []
		for source in make_receipt_conversion(transfer.name, self.target).legs:
			row = source.as_dict()
			row.pop("name", None)
			row.pop("parent", None)
			row.pop("parentfield", None)
			if source.source_side == "Payer":
				row.update(
					{
						"conversion_amount": "500000000",
						"target_rate": "2000000",
						"target_party_type": None,
						"target_party": None,
						"target_account": self.target_receiver,
					}
				)
				draft.append("payer_rows", row)
			else:
				row.update(
					{
						"conversion_amount": "1000000000",
						"target_rate": "2500000",
						"target_party_type": None,
						"target_party": None,
						"target_account": self.target_receiver,
					}
				)
				draft.append("receiver_rows", row)
		self.assertFalse(draft.payer_rows[0].target_party)
		self.assertFalse(draft.payer_rows[0].target_party_type)
		self.assertEqual(
			[(r.source_side, r.source_party_type, r.source_party, r.target_party) for r in draft.payer_rows + draft.receiver_rows],
			[("Payer", "Customer", self.customer, None), ("Receiver", None, None, None)],
		)
		draft.insert()
		self.assertEqual((len(draft.payer_rows), len(draft.receiver_rows), len(draft.legs)), (1, 1, 2))
		self.assertEqual({row.source_side for row in draft.legs}, {"Payer", "Receiver"})
		self.assertEqual(
			{row.source_side: (row.target_party_type, Decimal(str(row.target_amount))) for row in draft.legs},
			{"Payer": (None, Decimal("250")), "Receiver": (None, Decimal("400"))},
		)
		preview = preview_conversion_sides(
			self.company,
			self.target,
			[row.as_dict() for row in [*draft.payer_rows, *draft.receiver_rows]],
		)
		self.assertEqual((preview["sides"]["Payer"]["balanced"], preview["sides"]["Receiver"]["balanced"]), (True, True))
		self.assertEqual(
			(preview["sides"]["Payer"]["base_total"], preview["sides"]["Payer"]["target_total"]),
			("500000000", "250"),
		)
		self.assertEqual(
			(preview["sides"]["Receiver"]["base_total"], preview["sides"]["Receiver"]["target_total"]),
			("1000000000", "400"),
		)
		draft.submit()
		stored = frappe.get_doc(CONVERSION, draft.name)
		self.assertEqual((len(stored.payer_rows), len(stored.receiver_rows), len(stored.legs)), (1, 1, 2))
		legs = {leg.source_side: leg for leg in stored.legs}
		self.assertPair(
			stored,
			legs["Payer"],
			(legs["Payer"].source_account, "debit", "500000000"),
			(self.target_receiver, "credit", "250"),
		)
		self.assertPair(
			stored,
			legs["Receiver"],
			(legs["Receiver"].source_account, "credit", "1000000000"),
			(self.target_receiver, "debit", "400"),
		)
		payer_suggestion = get_target_suggestion(
			self.company, legs["Payer"].source_account, "Payer", self.target, "Customer", self.customer
		)
		receiver_suggestion = get_target_suggestion(
			self.company, legs["Receiver"].source_account, "Receiver", self.target, None, None
		)
		self.assertEqual(payer_suggestion["target_account"], self.target_receiver)
		self.assertIsNone(payer_suggestion["target_party"])
		self.assertEqual(receiver_suggestion["target_account"], self.target_receiver)
		self.assertIsNone(receiver_suggestion["target_party_type"])

	def test_target_party_type_defaults_to_source_but_rejects_invalid_party(self):
		payment = self.payment()
		draft = make_receipt_conversion(payment.name, self.target)
		draft.conversion_rows_mode = 1
		draft.legs = []
		receiver = next(leg for leg in make_receipt_conversion(payment.name, self.target).legs if leg.source_side == "Receiver")
		row = receiver.as_dict()
		row.update(
			{
				"conversion_amount": "40000000",
				"target_rate": "90000",
				"target_party_type": "Customer",
				"target_party": self.target_customer,
				"target_account": self.target_receivable,
			}
		)
		draft.append("receiver_rows", row)
		draft.insert()
		self.assertEqual(draft.receiver_rows[0].target_party_type, "Customer")
		with self.assertRaises(frappe.ValidationError):
			bad = make_receipt_conversion(payment.name, self.target)
			bad.conversion_rows_mode = 1
			bad.legs = []
			bad_row = receiver.as_dict()
			bad_row.update(
				{
					"conversion_amount": "40000000",
					"target_rate": "90000",
					"target_party_type": "Supplier",
					"target_party": self.target_customer,
					"target_account": self.target_receivable,
				}
			)
			bad.append("receiver_rows", bad_row)
			bad.insert()

	def test_customer_to_financial_intermediary_receipt_conversion(self):
		fi = frappe.get_doc({
			"doctype": "SmartProcess Financial Intermediary",
			"intermediary_name": "SP FX Receipt " + frappe.generate_hash(length=10),
			"default_company": self.company,
			"default_currency": self.target,
		}).insert()
		payment = self.payment()
		draft = make_receipt_conversion(payment.name, self.target)
		receiver = next(leg for leg in draft.legs if leg.source_side == "Receiver")
		row = receiver.as_dict()
		row.update({
			"conversion_amount": "40000000", "target_rate": "90000",
			"target_party_type": fi.doctype, "target_party": fi.name,
			"target_account": self.target_receivable,
		})
		draft.conversion_rows_mode = 1
		draft.legs = []
		draft.append("receiver_rows", row)
		draft.insert().submit()
		self.assertEqual(draft.legs[0].target_party_type, fi.doctype)
		self.assertEqual(draft.legs[0].target_party, fi.name)

	def test_source_summary_lists_both_sides_and_party_titles(self):
		payment = self.payment()
		result = get_conversion_legs(payment.name, self.target)
		self.assertEqual({row["source_side"] for row in result["summary"]}, {"Payer", "Receiver"})
		self.assertEqual({row["source_side"] for row in result["receiver_legs"]}, {"Receiver"})
		self.assertEqual({row["source_side"] for row in result["payer_legs"]}, {"Payer"})
		receiver = next(row for row in result["summary"] if row["source_side"] == "Receiver")
		self.assertEqual(
			receiver["source_party_title"],
			frappe.get_cached_value("Customer", self.customer, "customer_name") or self.customer,
		)
		self.assertTrue(receiver["eligible"])
		self.assertIn("original_amount", receiver)
		self.assertIn("remaining_amount", receiver)

	def test_cancelled_conversions_do_not_enter_target_memory(self):
		payment = self.payment()
		draft = make_receipt_conversion(payment.name, self.target)
		draft.conversion_rows_mode = 1
		draft.legs = []
		for leg in make_receipt_conversion(payment.name, self.target).legs:
			row = leg.as_dict()
			if leg.source_side == "Receiver":
				row.update(
					{
						"conversion_amount": "40000000",
						"target_rate": "90000",
						"target_party_type": "Customer",
						"target_party": self.target_customer,
						"target_account": self.target_receivable,
					}
				)
				draft.append("receiver_rows", row)
		draft.insert()
		draft.submit()
		self.assertIsNotNone(
			get_target_suggestion(self.company, draft.receiver_rows[0].source_account, "Receiver", self.target, "Customer", self.customer)
		)
		draft.cancel()
		self.assertIsNone(
			get_target_suggestion(self.company, draft.receiver_rows[0].source_account, "Receiver", self.target, "Customer", self.customer)
		)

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
