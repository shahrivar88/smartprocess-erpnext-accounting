"""Guarded Receipt Conversion lifecycle tests on the site's existing master data.

They submit and cancel real Receipts and Conversions, so they need
SP_ALLOW_ACCOUNTING_FIXTURES=1. No master data is created, and every test rolls
back its transaction.
"""

from __future__ import annotations

import unittest
from decimal import ROUND_HALF_UP, Decimal
from unittest.mock import patch

import frappe
from frappe.utils import add_days, nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting import (
	conversion_consumption,
	receipt_conversion,
	receipt_conversion_api,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.balance_conversion_sources import balance_conversion_sources
from smartprocess_erpnext_accounting.smartprocess_accounting.conversion_consumption import source_consumption
from smartprocess_erpnext_accounting.smartprocess_accounting.correction import start_correction
from smartprocess_erpnext_accounting.smartprocess_accounting.posting import PostingLine, _make_gl_entry
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_api import (
	conversion_status,
	get_conversion_legs,
	get_receipt_conversion_status,
	get_target_suggestion,
	make_receipt_conversion,
	preview_conversion_sides,
	preview_target_amounts,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import SourceLeg, load_source_leg

from .conversion_test_support import CONVERSION, HUNDRED_M, POSTING, RECEIPT, ConversionFixtures

_PREVIOUS_LANG = None


def setUpModule():
	"""Pin message assertions to the source strings, independent of the site language."""
	global _PREVIOUS_LANG
	_PREVIOUS_LANG = getattr(frappe.local, "lang", None)
	frappe.local.lang = "en"


def tearDownModule():
	if _PREVIOUS_LANG is not None:
		frappe.local.lang = _PREVIOUS_LANG


class TestPostingLineAgainstReference(unittest.TestCase):
	def test_existing_callers_get_no_against_voucher_keys(self):
		entry = _make_gl_entry(_GLDictDoc(), _line())
		self.assertNotIn("against_voucher", entry)
		self.assertNotIn("against_voucher_type", entry)

	def test_against_reference_is_passed_when_set(self):
		entry = _make_gl_entry(_GLDictDoc(), _line(against_voucher_type=POSTING, against_voucher="SP-POST-X"))
		self.assertEqual((entry.against_voucher_type, entry.against_voucher), (POSTING, "SP-POST-X"))

	def test_partial_against_reference_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			_make_gl_entry(_GLDictDoc(), _line(against_voucher="SP-POST-X"))


class TestConversionStatusOnRead(unittest.TestCase):
	def test_missing_posting_unit_ledger_does_not_fail_status_read(self):
		receipt = frappe._dict(name="RR-READ", company="Co")
		related = {"linked_count": 0, "active_count": 0, "names": []}
		with patch.object(receipt_conversion_api, "load_source_receipt", return_value=receipt):
			with patch.object(receipt_conversion_api, "related_conversions", return_value=related):
				with patch.object(receipt_conversion_api, "get_company_currency", return_value="IRR"):
					with patch.object(
						receipt_conversion_api,
						"_company_currency_sources",
						side_effect=frappe.ValidationError(
							"Receipt row 1 needs exactly one active debit ledger line; found 0."
						),
					):
						result = get_receipt_conversion_status("RR-READ")
		self.assertEqual(result, {"status": None, **related})


class TestSourceConsumptionBounds(unittest.TestCase):
	def test_consumption_outside_the_source_is_reported_not_clamped(self):
		source = SourceLeg("REC", "POST", "PAIR", 1, "Payer", "Co", "2026-10-06", "AR", "XBA", None, None, HUNDRED_M)
		for converted in (HUNDRED_M + 1, Decimal("-1")):
			with self.subTest(converted=converted):
				with patch.object(conversion_consumption, "converted_amount", return_value=converted):
					with self.assertRaisesRegex(frappe.ValidationError, "needs review"):
						source_consumption(source)
		with patch.object(conversion_consumption, "converted_amount", return_value=HUNDRED_M):
			self.assertEqual(source_consumption(source).remaining, 0)


class TestConversionNamingSeries(unittest.TestCase):
	"""Conversion numbering is the Settings series, through standard Naming Series."""

	def _before_naming(self, configured):
		from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_receipt_conversion.smartprocess_receipt_conversion import (
			SmartProcessReceiptConversion,
		)

		doc = object.__new__(SmartProcessReceiptConversion)
		with patch.object(frappe, "get_single_value", return_value=configured) as read:
			SmartProcessReceiptConversion.before_naming(doc)
		read.assert_called_once_with("SmartProcess Accounting Settings", "currency_conversion_naming_series")
		return doc.naming_series

	def test_configured_series_is_applied(self):
		self.assertEqual(self._before_naming("SP-CUSTOM-.YYYY.-.####"), "SP-CUSTOM-.YYYY.-.####")

	def test_missing_setting_falls_back_to_the_module_default(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_receipt_conversion.smartprocess_receipt_conversion import (
			DEFAULT_NAMING_SERIES,
		)

		self.assertEqual(DEFAULT_NAMING_SERIES, "SP-FX-.YYYY.-.#####")
		for value in ("", None, "   ", "SP-FX", "SP-FX-.YYYY."):
			with self.subTest(value=value):
				self.assertEqual(self._before_naming(value), DEFAULT_NAMING_SERIES)

	def test_jalali_year_series_is_accepted(self):
		self.assertEqual(self._before_naming("SP-FX-.JYY.-.#####"), "SP-FX-.JYY.-.#####")

	def test_doctype_uses_the_standard_naming_series_field(self):
		meta = frappe.get_meta(CONVERSION)
		self.assertEqual(meta.autoname, "naming_series:")
		self.assertEqual(meta.naming_rule, 'By "Naming Series" field')
		field = meta.get_field("naming_series")
		self.assertEqual((field.fieldtype, field.hidden, field.set_only_once, field.no_copy), ("Data", 1, 1, 1))
		# The field default keeps a new draft nameable even before the controller runs.
		self.assertEqual(field.default, "SP-FX-.YYYY.-.#####")


class TestReceiptConversion(ConversionFixtures):
	def test_receiver_full_payer_zero_posts_only_the_receiver_pair(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer=0)
		receiver, payer = self.legs(conversion)
		self.assertEqual(len(conversion.legs), 2)
		self.assertEqual(Decimal(str(payer.conversion_amount)), 0)
		rows = self.gl(conversion)
		self.assertEqual({row.voucher_detail_no for row in rows}, {receiver.name})
		self.assertPair(conversion, receiver, (self.generic_account(self.base), "credit", HUNDRED_M), (self.target_receiver, "debit", "1111.11"))
		self.assertEqual({receipt.name in row.remarks for row in rows}, {True}, "narration names the source Receipt")

	def test_receiver_full_payer_half_posts_two_independent_pairs(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer="50000000")
		receiver, payer = self.legs(conversion)
		self.assertEqual(len(self.gl(conversion)), 4)
		self.assertPair(conversion, receiver, (self.generic_account(self.base), "credit", HUNDRED_M), (self.target_receiver, "debit", "1111.11"))
		self.assertPair(conversion, payer, (self.receivable, "debit", "50000000"), (self.target_receivable, "credit", "555.56"))

	def test_receiver_full_payer_full_consumes_both_sides(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer=HUNDRED_M)
		self.assertEqual(len(self.gl(conversion)), 4)
		for leg in self.legs(conversion):
			self.assertEqual(len([row for row in self.gl(conversion) if row.voucher_detail_no == leg.name]), 2)
		self.assertEqual(self.remaining(receipt), {"Receiver": 0, "Payer": 0})

	def test_receiver_and_payer_use_independent_rates(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer=HUNDRED_M, payer_rate="92000")
		receiver, payer = self.legs(conversion)
		self.assertPair(conversion, receiver, (self.generic_account(self.base), "credit", HUNDRED_M), (self.target_receiver, "debit", "1111.11"))
		self.assertPair(conversion, payer, (self.receivable, "debit", HUNDRED_M), (self.target_receivable, "credit", "1086.96"))
		self.assertEqual((Decimal(str(receiver.target_rate)), Decimal(str(payer.target_rate))), (Decimal("90000"), Decimal("92000")))

	def test_repeated_partial_conversion_consumes_exact_remaining(self):
		receipt = self.submitted_receipt()
		self.convert(receipt, payer="30000000")
		draft = make_receipt_conversion(receipt.name, self.target)
		payer = self.legs(draft)[1]
		self.assertEqual(
			(Decimal(str(payer.already_converted)), Decimal(str(payer.remaining_amount))),
			(Decimal("30000000"), Decimal("70000000")),
		)
		self.convert(receipt, payer="70000000")
		self.assertEqual(self.remaining(receipt)["Payer"], 0)
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the remaining"):
			self.convert(receipt, payer="1")

	def test_over_conversion_is_rejected_without_ledger(self):
		receipt = self.submitted_receipt()
		gl_before = frappe.db.count("GL Entry")
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the remaining"):
			self.convert(receipt, payer="100000000.01")
		self.assertEqual(frappe.db.count("GL Entry"), gl_before)

	def test_stale_draft_is_rechecked_at_submit(self):
		receipt = self.submitted_receipt()
		first = self.convert(receipt, payer="60000000", submit=False)
		second = self.convert(receipt, payer="60000000", submit=False)
		first.submit()
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the remaining"):
			frappe.get_doc(CONVERSION, second.name).submit()
		self.assertEqual(frappe.db.get_value(CONVERSION, second.name, "docstatus"), 0)

	def test_source_reversal_ple_points_to_source_posting(self):
		receipt = self.submitted_receipt()
		posting = self.source_posting(receipt)
		self.assertEqual(self.source_outstanding(posting), -HUNDRED_M)
		conversion = self.convert(receipt, payer="50000000")
		entries = {row.account: row for row in self.ple(conversion)}
		reversal, target = entries[self.receivable], entries[self.target_receivable]
		self.assertEqual((reversal.against_voucher_type, reversal.against_voucher_no), (POSTING, posting))
		self.assertEqual(Decimal(str(reversal.amount)), Decimal("50000000"))
		self.assertEqual((target.against_voucher_type, target.against_voucher_no), (CONVERSION, conversion.name))
		self.assertEqual(Decimal(str(target.amount_in_account_currency)), Decimal("-555.56"))
		self.assertEqual(self.source_outstanding(posting), Decimal("-50000000"))
		target_gl = [row for row in self.gl(conversion) if row.account == self.target_receivable]
		self.assertEqual([(row.against_voucher_type, row.against_voucher) for row in target_gl], [(None, None)])

	def test_business_rate_is_kept_while_posting_rate_balances_base(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer="45000000")
		receiver, payer = self.legs(frappe.get_doc(CONVERSION, conversion.name))
		self.assertEqual(Decimal(str(receiver.target_rate)), Decimal("90000"))
		self.assertEqual(Decimal(str(receiver.target_amount)), Decimal("1111.11"))
		self.assertEqual(Decimal(str(receiver.posting_exchange_rate)), Decimal("90000.09000009"))
		self.assertEqual(Decimal(str(payer.posting_exchange_rate)), Decimal("90000"))
		self.assertEqual(Decimal(str(payer.target_amount)), Decimal("500"))

	def test_common_rate_is_every_leg_business_rate_while_posting_rates_stay_per_leg(self):
		receipt = self.submitted_receipt()
		doc = self.draft(receipt, receiver=HUNDRED_M, payer="45000000", receiver_rate="1", payer_rate="92000")
		doc.update({"use_common_rate": 1, "common_target_rate": "90000"})
		draft = doc.insert()
		preview_rows = []
		for leg in self.legs(draft):
			row = leg.as_dict()
			row["target_rate"] = "90000"
			preview_rows.append(row)
		preview = preview_conversion_sides(self.company, self.target, preview_rows)
		self.assertEqual((preview["sides"]["Receiver"]["balanced"], preview["sides"]["Payer"]["balanced"]), (True, True))
		self.assertEqual(
			(preview["sides"]["Payer"]["base_total"], preview["sides"]["Payer"]["target_total"]),
			("45000000", "500"),
		)
		self.assertEqual(
			(preview["sides"]["Receiver"]["base_total"], preview["sides"]["Receiver"]["target_total"]),
			(str(HUNDRED_M), "1111.11"),
		)
		draft.submit()
		conversion = frappe.get_doc(CONVERSION, draft.name)
		receiver, payer = self.legs(conversion)
		self.assertEqual(Decimal(str(conversion.common_target_rate)), Decimal("90000"))
		self.assertEqual({Decimal(str(leg.target_rate)) for leg in (receiver, payer)}, {Decimal("90000")})
		for leg in (receiver, payer):
			self.assertEqual(Decimal(str(leg.target_amount)), Decimal(str(preview["amounts"][leg.name])))
		self.assertEqual(Decimal(str(receiver.posting_exchange_rate)), Decimal("90000.09000009"))
		self.assertEqual(Decimal(str(payer.posting_exchange_rate)), Decimal("90000"))
		self.assertEqual((Decimal(str(receiver.conversion_amount)), Decimal(str(payer.conversion_amount))), (HUNDRED_M, Decimal("45000000")))
		self.assertEqual((receiver.target_account, payer.target_account), (self.target_receiver, self.target_receivable))
		self.assertEqual((payer.target_party_type, payer.target_party), ("Customer", self.target_customer))
		self.assertPair(conversion, receiver, (self.generic_account(self.base), "credit", HUNDRED_M), (self.target_receiver, "debit", "1111.11"))
		self.assertPair(conversion, payer, (self.receivable, "debit", "45000000"), (self.target_receivable, "credit", "500"))
		conversion.cancel()
		self.assertEqual(self.gl(conversion), [])
		self.assertEqual(self.remaining(receipt), {"Receiver": HUNDRED_M, "Payer": HUNDRED_M})

	def test_common_rate_replaces_a_tampered_row_rate_at_submit(self):
		receipt = self.submitted_receipt()
		doc = self.draft(receipt, receiver=HUNDRED_M, payer="50000000")
		doc.update({"use_common_rate": 1, "common_target_rate": "90000"})
		doc.insert()
		draft = frappe.get_doc(CONVERSION, doc.name)
		self.legs(draft)[1].target_rate = 1
		draft.submit()
		payer = self.legs(frappe.get_doc(CONVERSION, doc.name))[1]
		self.assertEqual((Decimal(str(payer.target_rate)), Decimal(str(payer.target_amount))), (Decimal("90000"), Decimal("555.56")))

	def test_common_rate_must_be_positive(self):
		receipt = self.submitted_receipt()
		for rate in (None, 0, "-1"):
			with self.subTest(rate=rate):
				doc = self.draft(receipt, receiver=HUNDRED_M)
				doc.update({"use_common_rate": 1, "common_target_rate": rate})
				with self.assertRaisesRegex(frappe.ValidationError, "Common Exchange Rate"):
					doc.insert()
		self.assertEqual(frappe.db.count(CONVERSION, {"source_receipt": receipt.name}), 0)

	def test_common_rate_off_keeps_independent_row_rates(self):
		receipt = self.submitted_receipt()
		doc = self.draft(receipt, receiver=HUNDRED_M, payer="50000000", payer_rate="92000")
		doc.update({"use_common_rate": 0, "common_target_rate": "70000"})
		doc.insert()
		stored = frappe.get_doc(CONVERSION, doc.name)
		self.assertFalse(stored.common_target_rate)
		self.assertEqual([Decimal(str(leg.target_rate)) for leg in self.legs(stored)], [Decimal("90000"), Decimal("92000")])

	def test_foreign_side_count_reads_the_saved_source_receipt(self):
		mixed = self.submitted_receipt(payer=(self.target_customer, self.target_receivable, "2", "1600000"))
		normal = self.submitted_receipt()
		self.assertEqual(receipt_conversion_api.get_foreign_side_count(mixed.name), 1)
		self.assertEqual(receipt_conversion_api.get_foreign_side_count(normal.name), 0)
		frappe.get_doc(RECEIPT, normal.name).cancel()
		self.assertEqual(receipt_conversion_api.get_foreign_side_count(normal.name), 0)
		self.assertEqual(receipt_conversion_api.get_foreign_side_count("SP-REC-MISSING"), 0)

	def test_cancel_reverses_posted_ledger_and_restores_remaining(self):
		receipt = self.submitted_receipt()
		posting = self.source_posting(receipt)
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer="50000000")
		posted = self.gl(conversion)
		with patch.object(receipt_conversion.ReceiverAllocation, "shares", side_effect=AssertionError("recomputed")):
			frappe.get_doc(CONVERSION, conversion.name).cancel()
		self.assertEqual(self.gl(conversion), [])
		ledger = self.gl(conversion, include_cancelled=True)
		self.assertEqual(len(ledger), 2 * len(posted))
		for row in posted:
			mirror = [
				entry
				for entry in ledger
				if entry.account == row.account
				and entry.debit == row.credit
				and entry.credit == row.debit
				and entry.debit_in_account_currency == row.credit_in_account_currency
				and entry.credit_in_account_currency == row.debit_in_account_currency
			]
			self.assertEqual(len(mirror), 1)
		self.assertFalse(frappe.get_all("Payment Ledger Entry", filters={"voucher_no": conversion.name, "delinked": 0}))
		self.assertEqual(self.source_outstanding(posting), -HUNDRED_M)
		self.assertEqual(self.remaining(receipt), {"Receiver": HUNDRED_M, "Payer": HUNDRED_M})

	def test_receipt_is_locked_until_every_conversion_is_cancelled(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, payer="50000000")
		with self.assertRaisesRegex(frappe.ValidationError, "locked|Cancel every linked Conversion"):
			frappe.get_doc(RECEIPT, receipt.name).cancel()
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel every linked Conversion"):
			start_correction(receipt.name, "conversion guard test")
		self.assertEqual(frappe.db.get_value(RECEIPT, receipt.name, "docstatus"), 1)
		frappe.get_doc(CONVERSION, conversion.name).cancel()
		frappe.get_doc(RECEIPT, receipt.name).cancel()
		self.assertEqual(frappe.db.get_value(RECEIPT, receipt.name, "docstatus"), 2)

	def test_rejected_conversions(self):
		receipt = self.submitted_receipt()
		cases = (
			("differ from the Company currency", {"target_currency": self.base}, {}),
			("rounds to zero", {}, {"Receiver": "1"}),
			("before the source posting date", {"posting_date": add_days(nowdate(), -1)}, {"Receiver": HUNDRED_M}),
		)
		for message, header, amounts in cases:
			with self.subTest(message):
				doc = self.draft(receipt, receiver=amounts.get("Receiver"))
				doc.update(header)
				with self.assertRaisesRegex(frappe.ValidationError, message):
					doc.insert()
		doc = self.draft(receipt, receiver=HUNDRED_M)
		doc.append("legs", self.legs(doc)[0].as_dict(no_default_fields=True))
		with self.assertRaisesRegex(frappe.ValidationError, "for this source row exceeds the remaining"):
			doc.insert()
		with self.assertRaisesRegex(frappe.ValidationError, "At least one leg"):
			self.convert(receipt, receiver=0, payer=0)

	def test_foreign_source_side_is_not_offered_or_accepted(self):
		receipt = self.submitted_receipt(payer=(self.target_customer, self.target_receivable, "2", "1600000"))
		doc = make_receipt_conversion(receipt.name, self.target)
		self.assertEqual([leg.source_side for leg in doc.legs], ["Receiver"])
		self.assertEqual(get_conversion_legs(receipt.name, self.target)["foreign_sides"], 1)
		doc.append("legs", {"source_pair": doc.legs[0].source_pair, "source_side": "Payer"})
		with self.assertRaisesRegex(frappe.ValidationError, "Only Company-currency"):
			doc.insert()

	def test_last_target_is_suggested_and_prefilled(self):
		receipt = self.submitted_receipt()
		self.convert(receipt, payer="50000000")
		expected = {
			"target_party_type": "Customer",
			"target_party": self.target_customer,
			"target_account": self.target_receivable,
		}
		suggestion = get_target_suggestion(self.company, self.receivable, "Payer", self.target, "Customer", self.customer)
		self.assertEqual(suggestion, expected)
		payer = self.legs(make_receipt_conversion(receipt.name, self.target))[1]
		self.assertEqual({key: payer.get(key) for key in expected}, expected)

	def test_preview_matches_submit_without_touching_the_rate(self):
		receipt = self.submitted_receipt()
		legs = [
			{"name": "receiver", "conversion_amount": str(HUNDRED_M), "target_rate": "90000"},
			{"name": "payer", "conversion_amount": "50000000", "target_rate": "100000"},
			{"name": "zero", "conversion_amount": 0, "target_rate": None},
			{"name": "no-rate", "conversion_amount": "1000", "target_rate": ""},
			{"name": "too-small", "conversion_amount": "1", "target_rate": "90000"},
			{"name": "bad", "conversion_amount": "abc", "target_rate": "90000"},
		]
		preview = preview_target_amounts(self.company, self.target, frappe.as_json(legs))
		self.assertEqual(
			preview,
			{"receiver": "1111.11", "payer": "500", "zero": "0", "no-rate": None, "too-small": None, "bad": None},
		)
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer="50000000", payer_rate="100000")
		receiver, payer = self.legs(conversion)
		self.assertEqual((Decimal(str(receiver.target_amount)), Decimal(str(payer.target_amount))), (Decimal("1111.11"), Decimal("500")))
		self.assertEqual((Decimal(str(receiver.target_rate)), Decimal(str(payer.target_rate))), (Decimal("90000"), Decimal("100000")))
		self.assertEqual(preview_target_amounts(self.company, self.base, frappe.as_json(legs)), {})

	def test_form_legs_carry_party_titles_and_no_source_target(self):
		receipt = self.submitted_receipt()
		with patch.object(receipt_conversion_api, "get_target_suggestion", return_value=None):
			response = get_conversion_legs(receipt.name, self.target)
		self.assertEqual((response["company"], response["foreign_sides"]), (self.company, 0))
		receiver, payer = sorted(response["legs"], key=lambda leg: leg["source_side"] != "Receiver")
		self.assertEqual((receiver["source_side"], payer["source_side"]), ("Receiver", "Payer"))
		self.assertEqual((payer["source_party_type"], payer["source_party"]), ("Customer", self.customer))
		for leg in (receiver, payer):
			self.assertEqual([leg.get(key) for key in ("target_party_type", "target_party", "target_account")], [None] * 3)
		title = frappe.db.get_value("Customer", self.customer, "customer_name")
		self.assertEqual(response["titles"], {"Customer": {self.customer: title}})
		self.assertEqual(frappe.db.count(CONVERSION, {"source_receipt": receipt.name}), 0)

	def test_ineligible_receipt_is_reported_without_legs(self):
		receipt = self.submitted_receipt()
		with patch.object(receipt_conversion_api, "_source_legs", return_value=[]):
			with self.assertRaisesRegex(frappe.ValidationError, "no Company-currency"):
				make_receipt_conversion(receipt.name, self.target)
			response = get_conversion_legs(receipt.name, self.target)
		self.assertRegex(response["error"], "no Company-currency")
		self.assertEqual((response["legs"], response["titles"]), ([], {}))
		self.assertNotIn("company", response)
		frappe.db.set_value(RECEIPT, receipt.name, "operation_type", "Currency Conversion", update_modified=False)
		self.assertRegex(
			get_conversion_legs(receipt.name, self.target)["error"],
			r"is not a Receipt, Payment or Transfer document\.$",
		)
		frappe.db.set_value(RECEIPT, receipt.name, "operation_type", "Receipt", update_modified=False)
		frappe.get_doc(RECEIPT, receipt.name).cancel()
		self.assertRegex(get_conversion_legs(receipt.name, self.target)["error"], "must be submitted")
		self.assertEqual(frappe.db.count(CONVERSION, {"source_receipt": receipt.name}), 0)

	def test_target_account_must_be_in_the_target_currency(self):
		receipt = self.submitted_receipt()
		doc = self.draft(receipt, payer="50000000")
		self.legs(doc)[1].target_account = self.receivable
		with self.assertRaisesRegex(frappe.ValidationError, "Target Account currency"):
			doc.insert()

	def test_target_party_must_belong_to_the_target_currency(self):
		receipt = self.submitted_receipt()
		doc = self.draft(receipt, payer="50000000")
		self.legs(doc)[1].target_party = self.customer
		with self.assertRaisesRegex(frappe.ValidationError, self.target):
			doc.insert()
		self.assertEqual(frappe.db.count(CONVERSION, {"source_receipt": receipt.name}), 0)

	def test_target_party_is_independent_of_the_source_party(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, payer="50000000")
		payer = self.legs(conversion)[1]
		self.assertNotEqual(payer.target_party, payer.source_party)
		rows = {row.account: row for row in self.gl(conversion) if row.voucher_detail_no == payer.name}
		self.assertEqual(rows[self.receivable].party, self.customer)
		self.assertEqual(rows[self.target_receivable].party, self.target_customer)

	def test_status_treats_receiver_and_payer_independently(self):
		receipt = self.submitted_receipt()
		self.assertStatus(receipt, "Not Converted", linked=0, active=0)
		self.convert(receipt, receiver=HUNDRED_M, payer=0)
		self.assertStatus(receipt, "Partially Converted", linked=1, active=1)
		self.convert(receipt, payer="50000000")
		self.assertStatus(receipt, "Partially Converted", linked=2, active=2)
		last = self.convert(receipt, payer="50000000")
		self.assertStatus(receipt, "Fully Converted", linked=3, active=3)
		frappe.get_doc(CONVERSION, last.name).cancel()
		self.assertStatus(receipt, "Partially Converted", linked=3, active=2)

	def test_status_ignores_cancelled_and_sums_repeated_partials(self):
		receipt = self.submitted_receipt()
		first = self.convert(receipt, payer="30000000")
		frappe.get_doc(CONVERSION, first.name).cancel()
		self.assertStatus(receipt, "Not Converted", linked=1, active=0)
		for amount in ("30000000", "45000000", "25000000"):
			self.convert(receipt, payer=amount)
		self.assertEqual(self.remaining(receipt), {"Receiver": HUNDRED_M, "Payer": 0})
		self.assertStatus(receipt, "Partially Converted", linked=4, active=3)
		self.convert(receipt, receiver=HUNDRED_M)
		self.assertStatus(receipt, "Fully Converted", linked=5, active=4)

	def test_status_and_linked_counts_belong_to_one_receipt(self):
		receipt, other = self.submitted_receipt(), self.submitted_receipt()
		self.convert(other, receiver=HUNDRED_M, payer=HUNDRED_M)
		self.assertStatus(receipt, "Not Converted", linked=0, active=0)
		self.assertStatus(other, "Fully Converted", linked=1, active=1)
		listed = frappe.get_list(CONVERSION, filters={"source_receipt": other.name}, pluck="source_receipt")
		self.assertEqual(listed, [other.name])

	def test_foreign_side_is_not_part_of_the_status(self):
		receipt = self.submitted_receipt(payer=(self.target_customer, self.target_receivable, "2", "1600000"))
		self.assertStatus(receipt, "Not Converted", linked=0, active=0)
		draft = make_receipt_conversion(receipt.name, self.target)
		receiver = draft.legs[0]
		receiver.update(
			{"conversion_amount": receiver.remaining_amount, "target_account": self.target_receiver, "target_rate": "90000"}
		)
		draft.insert().submit()
		self.assertStatus(receipt, "Fully Converted", linked=1, active=1)
		self.assertIsNone(conversion_status([]))

	def test_receipt_and_balance_consumption_share_one_remaining(self):
		receipt = self.submitted_receipt()
		self.convert(receipt, payer="40000000")
		self.assertConsumption(receipt, "Payer", converted="40000000")
		self.simulate_balance_consumption(receipt, payer="30000000")
		self.assertConsumption(receipt, "Payer", converted="70000000")
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the remaining"):
			self.convert(receipt, payer="30000001")
		self.convert(receipt, payer="30000000")
		self.assertConsumption(receipt, "Payer", converted=HUNDRED_M)
		self.assertConsumption(receipt, "Receiver", converted=0)

	def test_balance_only_consumption_counts_until_cancelled(self):
		receipt = self.submitted_receipt()
		balance = self.simulate_balance_consumption(receipt, payer="30000000")
		self.assertConsumption(receipt, "Payer", converted="30000000")
		self.assertStatus(receipt, "Partially Converted", linked=1, active=1)
		with self.assertRaisesRegex(frappe.ValidationError, "locked|Cancel every linked Conversion"):
			frappe.get_doc(RECEIPT, receipt.name).cancel()
		frappe.get_doc(CONVERSION, balance.name).cancel()
		self.assertConsumption(receipt, "Payer", converted=0)
		self.assertStatus(receipt, "Not Converted", linked=1, active=0)

	def test_balance_sources_take_only_one_exact_source_row(self):
		customer = self.clean_customer()
		single = self.submitted_receipt(payer=(customer, self.receivable, str(HUNDRED_M), None))
		double = self.submitted_receipt(
			payer=(customer, self.receivable, "30000000", None), extra=[(customer, self.receivable, "20000000", None)]
		)
		picture = balance_conversion_sources(self.company, "Customer", customer, self.receivable)
		self.assertEqual((picture.as_of_balance, picture.side), (Decimal("-150000000"), "credit"))
		self.assertEqual(picture.max_convertible, HUNDRED_M)
		eligible, ambiguous = self.balance_source(picture, single), self.balance_source(picture, double)
		self.assertEqual(
			(eligible.source.posting, eligible.source.pair, eligible.source.side, eligible.convertible, eligible.reason),
			(self.source_posting(single), single.operational_pairs[0].name, "Payer", HUNDRED_M, None),
		)
		self.assertEqual((ambiguous.source, ambiguous.convertible), (None, 0))
		self.assertIn("multiple matching accounting rows", ambiguous.reason)

	def test_native_voucher_counts_in_balance_but_not_in_max_convertible(self):
		customer = self.clean_customer()
		receipt = self.submitted_receipt(payer=(customer, self.receivable, str(HUNDRED_M), None))
		journal = self.native_credit(customer, "50000000")
		picture = balance_conversion_sources(self.company, "Customer", customer, self.receivable)
		self.assertEqual((picture.as_of_balance, picture.max_convertible), (Decimal("-150000000"), HUNDRED_M))
		native = self.balance_source(picture, journal)
		self.assertEqual((native.item.voucher_type, native.convertible), ("Journal Entry", 0))
		self.assertEqual(native.reason, "Only SmartProcess Receipt, Payment and Transfer postings can be converted for now.")
		self.convert(receipt, payer="40000000")
		self.simulate_balance_consumption(receipt, payer="30000000")
		picture = balance_conversion_sources(self.company, "Customer", customer, self.receivable)
		self.assertEqual((picture.as_of_balance, picture.max_convertible), (Decimal("-80000000"), Decimal("30000000")))
		past = balance_conversion_sources(self.company, "Customer", customer, self.receivable, add_days(nowdate(), -1))
		self.assertEqual((past.as_of_balance, past.max_convertible), (Decimal("0"), Decimal("0")))
		with self.assertRaisesRegex(frappe.ValidationError, "future posting date"):
			balance_conversion_sources(self.company, "Customer", customer, self.receivable, add_days(nowdate(), 1))

	def test_omitted_side_does_not_touch_receipt_or_remaining(self):
		receipt = self.submitted_receipt()
		receipt_gl = frappe.db.count("GL Entry", {"voucher_type": RECEIPT, "voucher_no": receipt.name, "is_cancelled": 0})
		doc = self.draft(receipt, receiver=HUNDRED_M)
		doc.remove(self.legs(doc)[1])
		conversion = doc.insert()
		conversion.submit()
		self.assertEqual([leg.source_side for leg in self.legs(conversion)], ["Receiver"])
		self.assertEqual(self.remaining(receipt), {"Receiver": 0, "Payer": HUNDRED_M})
		self.assertEqual(frappe.db.get_value(RECEIPT, receipt.name, "docstatus"), 1)
		self.assertEqual(
			frappe.db.count("GL Entry", {"voucher_type": RECEIPT, "voucher_no": receipt.name, "is_cancelled": 0}),
			receipt_gl,
		)
		self.assertPair(conversion, self.legs(conversion)[0], (self.generic_account(self.base), "credit", HUNDRED_M), (self.target_receiver, "debit", "1111.11"))

	def test_omitted_leg_can_be_restored_from_source_without_duplicate(self):
		receipt = self.submitted_receipt()
		doc = self.draft(receipt, receiver=HUNDRED_M)
		doc.remove(self.legs(doc)[1])
		doc.insert()
		payer = next(leg for leg in get_conversion_legs(receipt.name, self.target)["legs"] if leg["source_side"] == "Payer")
		doc.append("legs", payer)
		self.legs(doc)[1].update(
			{
				"conversion_amount": "50000000",
				"target_account": self.target_receivable,
				"target_party_type": "Customer",
				"target_party": self.target_customer,
				"target_rate": "90000",
			}
		)
		doc.save()
		self.assertEqual([leg.source_side for leg in self.legs(doc)], ["Receiver", "Payer"])
		self.assertEqual(self.remaining(receipt), {"Receiver": HUNDRED_M, "Payer": HUNDRED_M})
		duplicate = doc.append("legs", {"source_pair": payer["source_pair"], "source_side": "Payer"})
		duplicate.conversion_amount = "60000000"
		with self.assertRaisesRegex(frappe.ValidationError, "for this source row exceeds the remaining"):
			doc.save()
		doc.reload()
		doc.submit()
		self.assertEqual(self.remaining(receipt), {"Receiver": 0, "Payer": Decimal("50000000")})
		self.assertEqual(frappe.db.get_value(RECEIPT, receipt.name, "docstatus"), 1)

	def test_all_legs_removed_cannot_be_saved(self):
		receipt = self.submitted_receipt()
		doc = self.draft(receipt, receiver=HUNDRED_M)
		for leg in list(doc.legs):
			doc.remove(leg)
		with self.assertRaisesRegex(frappe.ValidationError, r"^At least one Conversion row is required\.$"):
			doc.insert()
		self.assertEqual(frappe.db.count(CONVERSION, {"source_receipt": receipt.name}), 0)
		self.assertEqual(self.remaining(receipt), {"Receiver": HUNDRED_M, "Payer": HUNDRED_M})

	def test_submitted_conversion_cannot_drop_a_leg(self):
		receipt = self.submitted_receipt()
		conversion = self.convert(receipt, receiver=HUNDRED_M, payer="50000000")
		conversion.reload()
		conversion.remove(self.legs(conversion)[1])
		with self.assertRaises(frappe.ValidationError):
			conversion.save()
		stored = frappe.get_doc(CONVERSION, conversion.name)
		self.assertEqual([leg.source_side for leg in self.legs(stored)], ["Receiver", "Payer"])
		self.assertEqual(self.remaining(receipt), {"Receiver": 0, "Payer": Decimal("50000000")})

	def assertConsumption(self, receipt, side, *, converted):
		pair = receipt.operational_pairs[0].name
		consumption = source_consumption(load_source_leg(receipt.name, pair, side))
		converted = Decimal(str(converted))
		self.assertEqual(
			(consumption.original, consumption.converted, consumption.remaining),
			(HUNDRED_M, converted, HUNDRED_M - converted),
		)
		self.assertEqual(self.remaining(receipt)[side], HUNDRED_M - converted)

	def simulate_balance_consumption(self, receipt, payer):
		"""A Balance Conversion has no header link to one Receipt; only its Leg carries the source key."""
		conversion = self.convert(receipt, payer=payer)
		elsewhere = self.submitted_receipt().name
		frappe.db.set_value(CONVERSION, conversion.name, "source_receipt", elsewhere, update_modified=False)
		return conversion

	def balance_source(self, picture, voucher):
		name = voucher.name if voucher.doctype == "Journal Entry" else self.source_posting(voucher)
		return next(source for source in picture.sources if source.item.voucher_no == name)

	def assertStatus(self, receipt, status, *, linked, active):
		result = get_receipt_conversion_status(receipt.name)
		names = result.pop("names")
		self.assertEqual(result, {"status": status, "linked_count": linked, "active_count": active})
		self.assertEqual(len(names), linked)

	def assertPair(self, conversion, leg, reversal, target):
		"""One source reversal + one target line per positive leg, balanced in base."""
		rows = [row for row in self.gl(conversion) if row.voucher_detail_no == leg.name]
		self.assertEqual(len(rows), 2)
		by_account = {row.account: row for row in rows}
		base = Decimal(str(leg.conversion_amount))
		source_row, target_row = by_account[reversal[0]], by_account[target[0]]
		self.assertEqual(self.amount(source_row, reversal[1]), (Decimal(reversal[2]), base))
		self.assertEqual(self.amount(target_row, target[1]), (Decimal(target[2]), base))
		self.assertEqual(source_row.account_currency, self.base)
		self.assertEqual(target_row.account_currency, self.target)
		self.assertEqual((source_row.against_voucher_type, source_row.against_voucher), (POSTING, leg.source_posting))
		rate = Decimal(str(leg.posting_exchange_rate))
		self.assertEqual((Decimal(target[2]) * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), base)

	def draft(self, receipt, receiver=None, payer=None, receiver_rate="90000", payer_rate="90000"):
		doc = make_receipt_conversion(receipt.name, self.target)
		receiver_leg, payer_leg = self.legs(doc)
		if receiver is not None:
			receiver_leg.update(
				{"conversion_amount": receiver, "target_account": self.target_receiver, "target_rate": receiver_rate}
			)
		if payer is not None:
			payer_leg.update(
				{
					"conversion_amount": payer,
					"target_account": self.target_receivable,
					"target_party_type": "Customer",
					"target_party": self.target_customer,
					"target_rate": payer_rate,
				}
			)
		return doc

	def convert(self, receipt, receiver=None, payer=None, payer_rate="90000", submit=True):
		doc = self.draft(receipt, receiver=receiver, payer=payer, payer_rate=payer_rate).insert()
		if submit:
			doc.submit()
		return doc

	def legs(self, doc):
		return sorted(doc.legs, key=lambda leg: leg.source_side != "Receiver")

	def remaining(self, receipt):
		draft = make_receipt_conversion(receipt.name, self.target)
		return {leg.source_side: Decimal(str(leg.remaining_amount)) for leg in draft.legs}

	def source_outstanding(self, posting):
		rows = frappe.get_all(
			"Payment Ledger Entry",
			filters={"against_voucher_type": POSTING, "against_voucher_no": posting, "party": self.customer, "delinked": 0},
			pluck="amount",
		)
		return sum((Decimal(str(amount)) for amount in rows), Decimal("0"))


class _GLDictDoc:
	def get_gl_dict(self, args, account_currency=None):
		return frappe._dict(args)


def _line(**against) -> PostingLine:
	return PostingLine(
		pair_number=1,
		side="debit",
		voucher_detail_no="row-1",
		posting_date="2026-10-06",
		account="Bank",
		account_currency="XBA",
		party_type=None,
		party=None,
		amount=Decimal("10"),
		exchange_rate=Decimal("1"),
		company_amount=Decimal("10"),
		remarks=None,
		against="Clearing",
		**against,
	)
