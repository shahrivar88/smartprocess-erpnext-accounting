"""Native Journal Entry / Payment Entry source-link resolution tests.

Pure unit tests with mocked queries; no database writes or historical changes."""

import unittest
from unittest.mock import patch

import frappe

from smartprocess_erpnext_accounting.smartprocess_accounting.party_account import (
	document_details,
	native_sources,
	voucher_links,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.party_account.labels import (
	ACCOUNTING_DOCUMENT,
	RECEIPT_CONVERSION,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.party_account.resolvers import (
	journal_entry,
	linked_source,
	payment_entry,
	receipt_conversion,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.party_account.resolvers.accounting_posting import (
	resolve_linked_accounting_document,
)

PA = "smartprocess_erpnext_accounting.smartprocess_accounting.party_account"


def gl_line(name="G1", voucher_type="Journal Entry", voucher_no="JV-1", detail=None, debit=0, credit=0, account="AR"):
	return frappe._dict(
		name=name,
		gl_entry=name,
		posting_date="2026-05-01",
		voucher_type=voucher_type,
		voucher_no=voucher_no,
		voucher_detail_no=detail,
		against_voucher_type=None,
		against_voucher=None,
		account=account,
		party_type="Customer",
		party="C1",
		account_currency="IRR",
		debit=debit,
		credit=credit,
		debit_base=debit,
		credit_base=credit,
		debit_in_account_currency=debit,
		credit_in_account_currency=credit,
		remarks=None,
	)


def link_row(**values):
	base = {
		"name": "LINK-1",
		"source_doctype": ACCOUNTING_DOCUMENT,
		"source_name": "SP-1",
		"source_row": "P1",
		"source_side": "debit",
		"link_role": "Document",
		"native_doctype": "Journal Entry",
		"native_name": "JV-1",
		"native_detail_no": "P1",
		"company": "SP",
		"posting_date": "2026-05-01",
		"amount": 50,
	}
	base.update(values)
	return frappe._dict(base)


def source_doc(doctype=ACCOUNTING_DOCUMENT, name="SP-1", company="SP", docstatus=1, op="Payment"):
	if doctype == ACCOUNTING_DOCUMENT:
		return frappe._dict(name=name, company=company, docstatus=docstatus, operation_type=op)
	return frappe._dict(name=name, company=company, docstatus=docstatus, conversion_mode="Receipt")


def run_resolution(lines, links, docs=None, pairs=None, voucher_type="Journal Entry", context=None):
	docs = docs or {}
	pairs = pairs or []

	def get_all(doctype, **kwargs):
		if doctype == native_sources.LINK_DOCTYPE:
			return links
		if doctype == native_sources.PAIR_DOCTYPE:
			return pairs
		if doctype == native_sources.LEG_DOCTYPE:
			return pairs
		return []

	def readable(doctype, names, fields=None):
		bucket = docs.get(doctype, {})
		return {name: bucket[name] for name in names if name in bucket}

	with (
		patch(f"{PA}.native_sources._db_ready", return_value=True),
		patch(f"{PA}.native_sources.frappe.get_all", side_effect=get_all),
	):
		return native_sources.resolve_native_sources(voucher_type, lines, context if context is not None else {"company": "SP"}, readable=readable)


class TestNativeSourceResolution(unittest.TestCase):
	def test_journal_entry_uses_exact_native_detail_and_original_source(self):
		line = gl_line(detail="P1", debit=50)
		docs = {ACCOUNTING_DOCUMENT: {"SP-1": source_doc()}}
		result = run_resolution([line], [link_row()], docs, pairs=[frappe._dict(name="P1", parent="SP-1", idx=2)])
		source = result[0]
		self.assertEqual((source["doctype"], source["name"], source["row"]), (ACCOUNTING_DOCUMENT, "SP-1", "P1"))
		self.assertEqual((source["row_number"], source["operation_type"], source["readable"]), (2, "Payment", True))

	def test_payment_entry_resolves_both_sides_of_one_pair_without_duplicating_rows(self):
		lines = [
			gl_line("G1", voucher_type="Payment Entry", voucher_no="PE-1", credit=100, account="Bank"),
			gl_line("G2", voucher_type="Payment Entry", voucher_no="PE-1", debit=100, account="Payable"),
		]
		links = [
			link_row(name="L1", native_doctype="Payment Entry", native_name="PE-1", native_detail_no=None, source_side="credit", amount=100),
			link_row(name="L2", native_doctype="Payment Entry", native_name="PE-1", native_detail_no=None, source_side="debit", amount=100),
		]
		docs = {ACCOUNTING_DOCUMENT: {"SP-1": source_doc(op="Payment")}}
		result = run_resolution(lines, links, docs, pairs=[frappe._dict(name="P1", parent="SP-1", idx=1)], voucher_type="Payment Entry")
		self.assertEqual(len(result), 2)
		self.assertEqual([source["side"] for source in result], ["credit", "debit"])
		self.assertTrue(all(source["name"] == "SP-1" for source in result))
		before = len(lines)
		lines[0].update(voucher_label="", document=None, document_number="PE-1", voucher=None, detail_ref=None, components=[])
		lines[1].update(voucher_label="", document=None, document_number="PE-1", voucher=None, detail_ref=None, components=[])
		with (
			patch(f"{PA}.voucher_links.resolve_native_sources", return_value=result),
			patch(f"{PA}.voucher_links.readable_rows", side_effect=lambda doctype, names, fields=None: {"PE-1": frappe._dict(name="PE-1")}),
		):
			voucher_links.describe_native("Payment Entry", lines, False, {"company": "SP"})
		self.assertEqual(len(lines), before, "one GL line stays one row")
		self.assertEqual({line["document"]["name"] for line in lines}, {"SP-1"})
		self.assertEqual({line["voucher"]["name"] for line in lines}, {"PE-1"})

	def test_multiple_possible_sources_are_ambiguous_and_not_guessed(self):
		line = gl_line(voucher_type="Payment Entry", voucher_no="PE-1", detail=None, credit=100, account="Bank")
		links = [
			link_row(name="L1", native_doctype="Payment Entry", native_name="PE-1", native_detail_no=None, source_row="P1", source_side="credit", amount=100),
			link_row(name="L2", native_doctype="Payment Entry", native_name="PE-1", native_detail_no=None, source_row="P2", source_side="credit", amount=100),
		]
		docs = {ACCOUNTING_DOCUMENT: {"SP-1": source_doc()}}
		pairs = [frappe._dict(name="P1", parent="SP-1", idx=1), frappe._dict(name="P2", parent="SP-1", idx=2)]
		result = run_resolution([line], links, docs, pairs, voucher_type="Payment Entry")
		self.assertIsNone(result[0])

	def test_amount_disambiguates_multiple_rows_of_one_native_document(self):
		line = gl_line(voucher_type="Payment Entry", voucher_no="PE-1", detail=None, credit=200, account="Bank")
		links = [
			link_row(name="L1", native_doctype="Payment Entry", native_name="PE-1", native_detail_no=None, source_row="P1", source_side="credit", amount=100),
			link_row(name="L2", native_doctype="Payment Entry", native_name="PE-1", native_detail_no=None, source_row="P2", source_side="credit", amount=200),
		]
		docs = {ACCOUNTING_DOCUMENT: {"SP-1": source_doc()}}
		pairs = [frappe._dict(name="P1", parent="SP-1", idx=1), frappe._dict(name="P2", parent="SP-1", idx=2)]
		result = run_resolution([line], links, docs, pairs, voucher_type="Payment Entry")
		self.assertEqual((result[0]["row"], result[0]["row_number"]), ("P2", 2))

	def test_company_mismatch_and_invalid_source_document_are_rejected(self):
		line = gl_line(detail="P1", debit=50)
		docs = {ACCOUNTING_DOCUMENT: {"SP-1": source_doc(company="OTHER")}}
		result = run_resolution([line], [link_row(company="SP")], docs)
		self.assertIsNone(result[0])
		docs = {ACCOUNTING_DOCUMENT: {"SP-1": source_doc(docstatus=0)}}
		result = run_resolution([line], [link_row()], docs)
		self.assertIsNone(result[0])

	def test_unreadable_source_keeps_a_non_openable_link_state(self):
		line = gl_line(detail="P1", debit=50)
		result = run_resolution([line], [link_row()], {})
		self.assertEqual((result[0]["doctype"], result[0]["name"], result[0]["readable"]), (ACCOUNTING_DOCUMENT, "SP-1", False))

	def test_conversion_native_link_resolves_the_conversion_leg(self):
		line = gl_line(detail="LEG-1", debit=50)
		links = [link_row(source_doctype=RECEIPT_CONVERSION, source_name="SX-1", source_row="LEG-1", native_detail_no="LEG-1", link_role="Conversion")]
		docs = {RECEIPT_CONVERSION: {"SX-1": source_doc(RECEIPT_CONVERSION, "SX-1")}}
		result = run_resolution([line], links, docs, pairs=[frappe._dict(name="LEG-1", parent="SX-1", idx=3)])
		self.assertEqual((result[0]["doctype"], result[0]["name"], result[0]["row_number"]), (RECEIPT_CONVERSION, "SX-1", 3))


class TestVoucherLinksNative(unittest.TestCase):
	def line(self, voucher_type="Journal Entry", voucher_no="JV-1", detail="P1", debit=50, credit=0):
		return {
			"gl_entry": "G1",
			"posting_date": "2026-05-01",
			"voucher_type": voucher_type,
			"voucher_no": voucher_no,
			"voucher_detail_no": detail,
			"against_voucher_type": None,
			"against_voucher": None,
			"account": "AR",
			"debit": debit,
			"credit": credit,
			"debit_base": debit,
			"credit_base": credit,
		}

	def test_linked_journal_entry_separates_business_document_and_accounting_voucher(self):
		line = self.line()
		source = {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1", "row": "P1", "row_number": 1, "side": "debit", "readable": True, "operation_type": "Receipt"}
		with (
			patch(f"{PA}.voucher_links.resolve_native_sources", return_value=[source]),
			patch(f"{PA}.voucher_links.readable_rows", side_effect=lambda doctype, names, fields=None: {"JV-1": frappe._dict(name="JV-1")}),
		):
			voucher_links.decorate_lines([line])
		self.assertEqual(line["document"], {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1"})
		self.assertEqual(line["voucher"], {"doctype": "Journal Entry", "name": "JV-1"})
		self.assertEqual(line["document_number"], "SP-1")
		self.assertEqual(line["voucher_label"], "رسید")
		self.assertIn("1", line["detail_ref"])

	def test_linked_payment_entry_uses_original_operation_label(self):
		line = self.line("Payment Entry", "PE-1", detail=None, debit=0, credit=50)
		source = {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-PAY-1", "row": "P1", "row_number": 1, "side": "credit", "readable": True, "operation_type": "Payment"}
		with (
			patch(f"{PA}.voucher_links.resolve_native_sources", return_value=[source]),
			patch(f"{PA}.voucher_links.readable_rows", side_effect=lambda doctype, names, fields=None: {"PE-1": frappe._dict(name="PE-1")}),
		):
			voucher_links.decorate_lines([line])
		self.assertEqual(line["document"], {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-PAY-1"})
		self.assertEqual(line["voucher"], {"doctype": "Payment Entry", "name": "PE-1"})
		self.assertEqual(line["voucher_label"], "پرداخت")

	def test_unreadable_linked_source_has_no_business_link_but_keeps_native_voucher(self):
		line = self.line()
		source = {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1", "row": "P1", "side": "debit", "readable": False}
		with (
			patch(f"{PA}.voucher_links.resolve_native_sources", return_value=[source]),
			patch(f"{PA}.voucher_links.readable_rows", side_effect=lambda doctype, names, fields=None: {"JV-1": frappe._dict(name="JV-1")}),
		):
			voucher_links.decorate_lines([line])
		self.assertIsNone(line["document"])
		self.assertEqual(line["document_number"], "JV-1")
		self.assertEqual(line["voucher"], {"doctype": "Journal Entry", "name": "JV-1"})

	def test_manual_journal_entry_without_link_stays_its_own_document(self):
		line = self.line(detail=None)
		with (
			patch(f"{PA}.voucher_links.resolve_native_sources", return_value=[None]),
			patch(f"{PA}.voucher_links.readable_rows", side_effect=lambda doctype, names, fields=None: {"JV-1": frappe._dict(name="JV-1")}),
		):
			voucher_links.decorate_lines([line])
		self.assertEqual(line["document"], {"doctype": "Journal Entry", "name": "JV-1"})
		self.assertEqual(line["voucher"], {"doctype": "Journal Entry", "name": "JV-1"})
		self.assertIsNone(line["detail_ref"])


class TestLinkedSourceDetails(unittest.TestCase):
	def source_document(self):
		pair = frappe._dict(
			name="P1", idx=1, debit_account="AR", debit_party_type="Customer", debit_party="C1", debit_amount=50,
			debit_account_currency="IRR", debit_exchange_rate=1, debit_company_amount=50, credit_account="Bank",
			credit_amount=50, credit_account_currency="IRR", credit_exchange_rate=1, credit_company_amount=50,
		)
		return frappe._dict(
			name="SP-1", operation_type="Payment", company="SP", docstatus=1, posting_date="2026-05-01",
			general_reference="REF-1", general_description="desc", operational_pairs=[pair],
		)

	def test_linked_accounting_document_shows_original_details_and_highlights_source_row(self):
		gl = gl_line(detail="P1", debit=50)
		source = {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1", "row": "P1", "side": "debit", "operation_type": "Payment", "readable": True}
		with (
			patch(f"{PA}.resolvers.accounting_posting.readable_doc", return_value=self.source_document()),
			patch(f"{PA}.resolvers.accounting_posting.party_titles", return_value={("Customer", "C1"): "Customer One"}),
		):
			detail = resolve_linked_accounting_document(gl, {"company": "SP"}, source)
		self.assertEqual(detail["document"], {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1"})
		self.assertEqual(detail["title"], "پرداخت")
		focus = {entry["label"]: entry["value"] for entry in detail["focus"]}
		self.assertEqual((focus["ردیف"], focus["حساب"], focus["طرف حساب"], focus["مبلغ"]), (1, "AR", "Customer One", 50))
		current = [row for row in detail["sections"][0]["rows"] if row["is_current"]]
		self.assertEqual(len(current), 1)
		self.assertEqual(current[0]["row"], 1)
		self.assertIn({"doctype": "Journal Entry", "name": "JV-1", "relation": "سند حسابداری"}, detail["related"])

	def test_linked_conversion_shows_conversion_leg_and_native_voucher(self):
		gl = gl_line(voucher_type="Journal Entry", voucher_no="JV-1", detail="LEG-1", debit=10)
		leg = frappe._dict(
			name="LEG-1", idx=1, source_side="Credit", source_party_type="Customer", source_party="C1", source_account="AR",
			original_amount=900, conversion_amount=900, target_rate=90, posting_exchange_rate=90, target_amount=10,
			target_currency="USD", target_party_type="Customer", target_party="C1", target_account="AR USD", company_currency="IRR",
		)
		doc = frappe._dict(
			name="SX-1", conversion_mode="Receipt", source_receipt="SP-REC-1", posting_date="2026-05-04",
			company="SP", target_currency="USD", docstatus=1, legs=[leg],
		)
		module = f"{PA}.resolvers.receipt_conversion"
		with (
			patch(f"{module}.readable_doc", return_value=doc),
			patch(f"{module}.party_titles", return_value={}),
			patch(f"{module}.voucher_lines", return_value=[]),
		):
			detail = receipt_conversion.resolve_linked_receipt_conversion(gl, {"company": "SP"}, {"name": "SX-1", "row": "LEG-1"})
		self.assertEqual(detail["document"], {"doctype": RECEIPT_CONVERSION, "name": "SX-1"})
		self.assertTrue(detail["sections"][0]["rows"][0]["is_current"])
		self.assertIn({"doctype": "Journal Entry", "name": "JV-1", "relation": "سند حسابداری"}, detail["related"])

	def test_journal_and_payment_resolvers_use_linked_source_before_native_detail(self):
		linked = {"resolver": "linked", "document": {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1"}}
		with patch(f"{PA}.resolvers.journal_entry.resolve_linked_source", return_value=linked) as resolve:
			self.assertIs(journal_entry.resolve_journal_entry(gl_line(), {}), linked)
		resolve.assert_called_once()
		with patch(f"{PA}.resolvers.payment_entry.resolve_linked_source", return_value=linked) as resolve:
			self.assertIs(payment_entry.resolve_payment_entry(gl_line(voucher_type="Payment Entry"), {}), linked)
		resolve.assert_called_once()

	def test_secure_links_keeps_linked_source_openable_only_with_read_permission(self):
		detail = {
			"document": {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1"},
			"summary": [], "focus": [], "sections": [], "technical": [], "related": [],
		}
		gl = gl_line()
		with (
			patch(f"{PA}.document_details._has_hidden_party", return_value=False),
			patch(f"{PA}.document_details.openable", return_value=False),
		):
			secured = document_details.secure_links(detail, gl)
		self.assertEqual(secured["document"], {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1"})
		with patch(f"{PA}.document_details._has_hidden_party", return_value=True):
			secured = document_details.secure_links({**detail, "document": {"doctype": ACCOUNTING_DOCUMENT, "name": "SP-1"}}, gl)
		self.assertTrue(secured["document"]["no_link"])


if __name__ == "__main__":
	unittest.main()
