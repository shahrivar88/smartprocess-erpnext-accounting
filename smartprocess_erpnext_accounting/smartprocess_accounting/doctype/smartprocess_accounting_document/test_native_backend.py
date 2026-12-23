"""Native PE/JE backend tests on the isolated proof Company; every test rolls back."""

from __future__ import annotations

from decimal import Decimal

import frappe
from frappe.utils import nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.conversion_consumption import source_consumption
from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend import (
	JOURNAL_ENTRY_DOCTYPE,
	LINK_DOCTYPE,
	PAYMENT_ENTRY_DOCTYPE,
	links_for_source,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_contract import (
	ACCOUNT_RECIPIENT,
	BANK_RECEIVER,
	OTHER_ACCOUNT_RECEIVER,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_api import make_receipt_conversion
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	PAYER,
	load_source_leg,
	receipt_pair_names,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.settlement import workbench
from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.eligibility import settlement_enabled

from .v2_test_support import (
	BASE,
	BASE_BANK,
	BASE_CLEARING,
	COMPANY,
	FOREIGN_A_ACCOUNT,
	RECEIVABLE_BASE,
	RECEIVABLE_A,
	V2IntegrationTestCase,
	party_naming_series,
	pin_accounting_settings,
)

DOCTYPE = "SmartProcess Accounting Document"
POSTING = "SmartProcess Accounting Posting"
CONVERSION = "SmartProcess Receipt Conversion"
LINK = LINK_DOCTYPE
FEE_ACCOUNT = "Bank Charges - SPV2"
GENERIC_BASE = "Earnest Money - SPV2"
FOREIGN = "XFA"
SAVEPOINT = "sp_native_backend_test"


class NativeBackendFixtures(V2IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.savepoint(SAVEPOINT)
		pin_accounting_settings(
			enable_v2_posting=1,
			enable_payment_entry_settlement=1,
			payment_fee_account=FEE_ACCOUNT,
		)

	def tearDown(self):
		frappe.db.rollback(save_point=SAVEPOINT)
		frappe.set_user("Administrator")
		frappe.clear_document_cache("SmartProcess Accounting Settings", "SmartProcess Accounting Settings")
		super().tearDown()

	def customer(self, currency=BASE, account=None, tag="NC"):
		account = account or (RECEIVABLE_BASE if currency == BASE else RECEIVABLE_A)
		name = f"SP NB {tag} {currency} {frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{
				"doctype": "Customer",
				"naming_series": party_naming_series("Customer"),
				"customer_name": name,
				"customer_type": "Company",
				"default_currency": currency,
				"accounts": [{"company": COMPANY, "account": account}],
			}
		).insert(set_name=name)
		return name

	def supplier(self, tag="NS"):
		name = f"SP NB {tag} {frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{
				"doctype": "Supplier",
				"naming_series": party_naming_series("Supplier"),
				"supplier_name": name,
				"supplier_type": "Company",
				"default_currency": BASE,
				"accounts": [{"company": COMPANY, "account": "MC Payable Base - SPV2"}],
			}
		).insert(set_name=name)
		return name

	def bank_account(self):
		existing = frappe.db.get_value(
			"Bank Account", {"account": BASE_BANK, "company": COMPANY, "is_company_account": 1}, "name"
		)
		if existing:
			return existing
		if not frappe.db.exists("Bank", "Proof Bank"):
			frappe.get_doc({"doctype": "Bank", "bank_name": "Proof Bank"}).insert()
		return frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": "Proof Bank Base",
				"bank": "Proof Bank",
				"account": BASE_BANK,
				"company": COMPANY,
				"is_company_account": 1,
			}
		).insert().name

	def invoice(self, customer, amount=100, currency=BASE, rate=1, posting_date=None, tag="SI"):
		income, cost_center = frappe.db.get_value("Company", COMPANY, ["default_income_account", "cost_center"])
		doc = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": COMPANY,
				"customer": customer,
				"posting_date": posting_date or nowdate(),
				"due_date": posting_date or nowdate(),
				"set_posting_time": 1,
				"debit_to": RECEIVABLE_BASE if currency == BASE else RECEIVABLE_A,
				"currency": currency,
				"conversion_rate": rate,
				"price_list_currency": currency,
				"plc_conversion_rate": rate,
				"ignore_pricing_rule": 1,
				"disable_rounded_total": 1,
				"items": [
					{
						"item_name": f"SP NB Service {tag}",
						"qty": 1,
						"rate": amount,
						"income_account": income,
						"cost_center": cost_center,
					}
				],
			}
		).insert()
		doc.submit()
		return doc

	def receipt(self, customer, amount=100, mode="Open", currency=BASE, receiver_kind=None, receiver_account=None):
		header = {
			"receipt_receiver_kind": receiver_kind or BANK_RECEIVER,
			"receipt_payer_currency": BASE,
			"receipt_payer_exchange_rate": 1,
			"receipt_credit_currency": currency,
		}
		if header["receipt_receiver_kind"] == BANK_RECEIVER:
			header["receipt_bank_account"] = self.bank_account()
		else:
			header["receipt_payer_account"] = receiver_account or BASE_CLEARING
		row = {
			"receipt_recipient_type": "Customer",
			"receipt_recipient": customer,
			"receipt_currency": currency,
			"credit_account": RECEIVABLE_BASE if currency == BASE else RECEIVABLE_A,
			"credit_amount": amount,
		}
		if currency != BASE:
			row["credit_exchange_rate"] = 10
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"operation_type": "Receipt",
				"company": COMPANY,
				"posting_date": nowdate(),
				"general_reference": f"SP NB {frappe.generate_hash(length=8)}",
				"settlement_mode": mode,
				**header,
				"operational_pairs": [row],
			}
		)

	def active_gl(self, voucher_type, voucher_no):
		return frappe.get_all(
			"GL Entry",
			filters={"voucher_type": voucher_type, "voucher_no": voucher_no, "is_cancelled": 0},
			fields=["account", "party_type", "party", "debit", "credit", "debit_in_account_currency", "credit_in_account_currency"],
		)

	def active_ple(self, voucher_type, voucher_no):
		return frappe.get_all(
			"Payment Ledger Entry",
			filters={"voucher_type": voucher_type, "voucher_no": voucher_no, "delinked": 0},
			fields=["account", "party_type", "party", "amount", "amount_in_account_currency", "against_voucher_type", "against_voucher_no"],
		)


class TestNativeBackend(NativeBackendFixtures):
	def test_path_a_receipt_uses_payment_entry_and_records_links(self):
		cust = self.customer(tag="PA")
		doc = self.receipt(cust).insert().submit()
		pe_name = frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry")
		self.assertTrue(pe_name)
		self.assertFalse(frappe.db.exists(POSTING, {"source_document": doc.name}))
		links = links_for_source(DOCTYPE, doc.name)
		self.assertTrue(links)
		self.assertEqual({row.native_doctype for row in links}, {PAYMENT_ENTRY_DOCTYPE})
		self.assertEqual({row.native_name for row in links}, {pe_name})
		self.assertEqual(len(self.active_gl(PAYMENT_ENTRY_DOCTYPE, pe_name)), 2)
		self.assertEqual(len(self.active_ple(PAYMENT_ENTRY_DOCTYPE, pe_name)), 1)
		doc = frappe.get_doc(DOCTYPE, doc.name).cancel()
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, pe_name, "docstatus"), 2)
		self.assertFalse(self.active_gl(PAYMENT_ENTRY_DOCTYPE, pe_name))
		self.assertEqual(len(links_for_source(DOCTYPE, doc.name)), len(links))

	def test_auto_and_manual_allocation_use_native_payment_entry_without_invoice_residual(self):
		cust_auto = self.customer(tag="AUTO")
		inv_auto = self.invoice(cust_auto, 100, tag="AUTO")
		receipt_auto = self.receipt(cust_auto, 100, mode="Auto").insert().submit()
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv_auto.name, "outstanding_amount"), 0)
		pe = frappe.db.get_value(DOCTYPE, receipt_auto.name, "settlement_payment_entry")
		self.assertEqual([row.reference_name for row in frappe.get_doc(PAYMENT_ENTRY_DOCTYPE, pe).references], [inv_auto.name])

		cust_manual = self.customer(tag="MAN")
		inv_manual = self.invoice(cust_manual, 100, tag="MAN")
		manual = self.receipt(cust_manual, 100, mode="Manual")
		manual.append(
			"settlement_allocations",
			{"voucher_type": "Sales Invoice", "voucher_no": inv_manual.name, "allocated_amount": 100},
		)
		manual.insert().submit()
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv_manual.name, "outstanding_amount"), 0)

	def test_correction_amend_cancels_native_pe_and_keeps_audit_links(self):
		cust = self.customer(tag="AMEND")
		doc = self.receipt(cust, 100).insert().submit()
		old_pe = frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry")
		result = frappe.get_doc(DOCTYPE, doc.name).start_correction("native backend correction")
		source = frappe.get_doc(DOCTYPE, doc.name)
		replacement = frappe.get_doc(result["doctype"], result["name"])
		self.assertEqual(source.docstatus, 2)
		self.assertEqual(source.correction_reason, "native backend correction")
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, old_pe, "docstatus"), 2)
		self.assertEqual(links_for_source(DOCTYPE, doc.name)[0].native_name, old_pe)
		self.assertEqual(replacement.docstatus, 0)
		self.assertEqual(replacement.amended_from, doc.name)
		replacement.submit()
		new_pe = frappe.db.get_value(DOCTYPE, replacement.name, "settlement_payment_entry")
		self.assertNotEqual(new_pe, old_pe)
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, new_pe, "docstatus"), 1)
		self.assertEqual({row.native_name for row in links_for_source(DOCTYPE, replacement.name)}, {new_pe})

	def test_multirow_receipt_uses_single_native_journal_entry_and_cancels(self):
		c1, c2 = self.customer(tag="MR1"), self.customer(tag="MR2")
		doc = self.receipt(c1).insert()
		doc.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": c2,
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 50,
				"credit_exchange_rate": 1,
			},
		)
		doc.save()
		doc.submit()
		links = links_for_source(DOCTYPE, doc.name)
		self.assertTrue(links)
		self.assertEqual({row.native_doctype for row in links}, {JOURNAL_ENTRY_DOCTYPE})
		je_names = {row.native_name for row in links}
		self.assertEqual(len(je_names), 1)
		je = next(iter(je_names))
		self.assertFalse(frappe.db.exists(POSTING, {"source_document": doc.name}))
		self.assertFalse(frappe.db.exists(PAYMENT_ENTRY_DOCTYPE, {"reference_no": doc.name}))
		self.assertEqual(len(self.active_gl(JOURNAL_ENTRY_DOCTYPE, je)), 4)
		self.assertEqual(len(self.active_ple(JOURNAL_ENTRY_DOCTYPE, je)), 2)
		self.assertEqual(len(links), 4)
		frappe.get_doc(DOCTYPE, doc.name).cancel()
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je, "docstatus"), 2)
		self.assertFalse(self.active_gl(JOURNAL_ENTRY_DOCTYPE, je))
		self.assertTrue(links_for_source(DOCTYPE, doc.name))

	def test_multi_date_receipt_creates_links_for_each_journal_entry_and_cancels_all(self):
		c1, c2 = self.customer(tag="MD1"), self.customer(tag="MD2")
		doc = self.receipt(c1).insert()
		doc.operational_pairs[0].receipt_posting_date = "2026-12-20"
		doc.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": c2,
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 50,
				"credit_exchange_rate": 1,
				"receipt_posting_date": "2026-12-21",
			},
		)
		doc.save()
		doc.submit()
		links = links_for_source(DOCTYPE, doc.name)
		je_names = {row.native_name for row in links}
		self.assertEqual(len(je_names), 2)
		for je in je_names:
			self.assertEqual(len(self.active_gl(JOURNAL_ENTRY_DOCTYPE, je)), 2)
		frappe.get_doc(DOCTYPE, doc.name).cancel()
		for je in je_names:
			self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je, "docstatus"), 2)

	def test_multi_document_posting_is_atomic_on_failure(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend import journal_entry as je_module

		c1, c2 = self.customer(tag="AT1"), self.customer(tag="AT2")
		doc = self.receipt(c1).insert()
		doc.operational_pairs[0].receipt_posting_date = "2026-12-20"
		doc.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": c2,
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 50,
				"credit_exchange_rate": 1,
				"receipt_posting_date": "2026-12-21",
			},
		)
		doc.save()
		original = je_module._make_journal_entry
		calls = {"n": 0}

		def fail_second(*args, **kwargs):
			calls["n"] += 1
			if calls["n"] == 2:
				raise RuntimeError("forced second JE failure")
			return original(*args, **kwargs)

		from unittest.mock import patch

		with patch.object(je_module, "_make_journal_entry", side_effect=fail_second):
			with self.assertRaises(RuntimeError):
				doc.submit()
		self.assertEqual(frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": doc.name}), 0)
		self.assertEqual(
			frappe.db.count("GL Entry", {"voucher_type": JOURNAL_ENTRY_DOCTYPE, "is_cancelled": 0, "party": ["in", [c1, c2]]}),
			0,
		)

	def test_non_cash_transfer_and_netting_and_fee_use_native_journal_entries(self):
		# non-cash account-to-account transfer
		transfer = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"operation_type": "Transfer",
				"company": COMPANY,
				"posting_date": nowdate(),
				"general_reference": f"SP NB {frappe.generate_hash(length=8)}",
				"receipt_receiver_kind": OTHER_ACCOUNT_RECEIVER,
				"receipt_payer_account": GENERIC_BASE,
				"receipt_payer_currency": BASE,
				"receipt_payer_exchange_rate": 1,
				"receipt_credit_currency": BASE,
				"operational_pairs": [
					{
						"receipt_recipient_type": ACCOUNT_RECIPIENT,
						"receipt_currency": BASE,
						"credit_account": BASE_CLEARING,
						"credit_amount": 30,
						"credit_exchange_rate": 1,
					}
				],
			}
		).insert().submit()
		transfer_links = links_for_source(DOCTYPE, transfer.name)
		self.assertEqual({row.native_doctype for row in transfer_links}, {JOURNAL_ENTRY_DOCTYPE})

		# payment fee: one JE with three lines
		supp = self.supplier(tag="FEE")
		payment = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"operation_type": "Payment",
				"company": COMPANY,
				"posting_date": nowdate(),
				"general_reference": f"SP NB {frappe.generate_hash(length=8)}",
				"receipt_receiver_kind": BANK_RECEIVER,
				"receipt_bank_account": self.bank_account(),
				"receipt_payer_currency": BASE,
				"receipt_payer_exchange_rate": 1,
				"receipt_credit_currency": BASE,
				"operational_pairs": [
					{
						"receipt_recipient_type": "Supplier",
						"receipt_recipient": supp,
						"receipt_currency": BASE,
						"debit_account": "MC Payable Base - SPV2",
						"debit_amount": 100,
						"debit_exchange_rate": 1,
						"payment_fee": 2,
					}
				],
			}
		).insert().submit()
		fee_links = links_for_source(DOCTYPE, payment.name)
		fee_je = fee_links[0].native_name
		self.assertEqual({row.native_doctype for row in fee_links}, {JOURNAL_ENTRY_DOCTYPE})
		self.assertEqual(len(self.active_gl(JOURNAL_ENTRY_DOCTYPE, fee_je)), 3)

		# netting uses a native JE too
		seed = frappe.get_doc(
			{
				"doctype": JOURNAL_ENTRY_DOCTYPE,
				"company": COMPANY,
				"posting_date": nowdate(),
				"accounts": [
					{"account": BASE_CLEARING, "debit_in_account_currency": 100},
					{"account": GENERIC_BASE, "credit_in_account_currency": 100},
				],
			}
		).insert().submit()
		netting = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"operation_type": "Netting",
				"company": COMPANY,
				"posting_date": nowdate(),
				"general_reference": f"SP NB {frappe.generate_hash(length=8)}",
				"general_description": "Native netting test",
				"netting_mode": "Transfer Balance",
				"netting_currency": BASE,
				"netting_amount": 25,
				"netting_source_party_type": "Account",
				"netting_source_account": GENERIC_BASE,
				"netting_target_party_type": "Account",
				"netting_target_account": BASE_CLEARING,
			}
		).insert().submit()
		net_links = links_for_source(DOCTYPE, netting.name)
		self.assertEqual({row.native_doctype for row in net_links}, {JOURNAL_ENTRY_DOCTYPE})
		self.assertEqual(len(links_for_source(DOCTYPE, netting.name)), 2)
		netting.cancel()
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, net_links[0].native_name, "docstatus"), 2)

	def test_multi_currency_receipt_uses_multi_currency_native_journal_entry(self):
		cust = self.customer(FOREIGN, tag="FX")
		doc = self.receipt(cust, amount=10, currency=FOREIGN, receiver_kind=OTHER_ACCOUNT_RECEIVER, receiver_account=BASE_CLEARING).insert().submit()
		links = links_for_source(DOCTYPE, doc.name)
		self.assertEqual({row.native_doctype for row in links}, {JOURNAL_ENTRY_DOCTYPE})
		je = frappe.get_doc(JOURNAL_ENTRY_DOCTYPE, links[0].native_name)
		self.assertEqual(je.multi_currency, 1)
		rows = self.active_gl(JOURNAL_ENTRY_DOCTYPE, je.name)
		self.assertEqual(len(rows), 2)
		self.assertEqual({(r.account, Decimal(str(r.debit)), Decimal(str(r.credit))) for r in rows}, {
			(BASE_CLEARING, Decimal("100"), Decimal("0")),
			(RECEIVABLE_A, Decimal("0"), Decimal("100")),
		})
		self.assertEqual(len(self.active_ple(JOURNAL_ENTRY_DOCTYPE, je.name)), 1)

	def test_native_receipt_conversion_uses_journal_entry_and_prevents_double_consumption(self):
		cust = self.customer(tag="CONV")
		source = self.receipt(cust, 100, mode="Auto").insert().submit()
		# auto has no invoice -> Open PE; conversion source is the Payer side of the native PE
		pe = frappe.db.get_value(DOCTYPE, source.name, "settlement_payment_entry")
		conv = make_receipt_conversion(source.name, FOREIGN)
		payer = next(leg for leg in conv.legs if leg.source_side == PAYER)
		payer.update({
			"conversion_amount": "60",
			"target_rate": "10",
			"target_account": FOREIGN_A_ACCOUNT,
			"target_party_type": None,
			"target_party": None,
		})
		for leg in conv.legs:
			if leg is not payer:
				leg.conversion_amount = "0"
		conv.insert()
		conv.submit()
		conv_links = links_for_source(CONVERSION, conv.name)
		self.assertEqual({row.native_doctype for row in conv_links}, {JOURNAL_ENTRY_DOCTYPE})
		self.assertFalse(frappe.db.exists("GL Entry", {"voucher_type": CONVERSION, "voucher_no": conv.name, "is_cancelled": 0}))
		ple = frappe.get_all(
			"Payment Ledger Entry",
			filters={"company": COMPANY, "delinked": 0, "against_voucher_type": PAYMENT_ENTRY_DOCTYPE, "against_voucher_no": pe},
			fields=["account", "amount", "amount_in_account_currency"],
		)
		self.assertTrue(any(row.account == RECEIVABLE_BASE for row in ple))
		pair = receipt_pair_names(source.name)[0]
		source_leg = load_source_leg(source.name, pair, PAYER)
		self.assertEqual(source_consumption(source_leg).converted, Decimal("60"))
		self.assertEqual(source_consumption(source_leg).remaining, Decimal("40"))
		with self.assertRaises(frappe.ValidationError):
			over = make_receipt_conversion(source.name, FOREIGN)
			leg2 = next(leg for leg in over.legs if leg.source_side == PAYER)
			leg2.update({"conversion_amount": "50", "target_rate": "10", "target_account": FOREIGN_A_ACCOUNT, "target_party_type": None, "target_party": None})
			for leg in over.legs:
				if leg is not leg2:
					leg.conversion_amount = "0"
			over.insert().submit()
		conv.cancel()
		self.assertEqual(source_consumption(source_leg).converted, Decimal("0"))
		for link in conv_links:
			self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, link.native_name, "docstatus"), 2)

	def test_balance_conversion_consumes_native_pe_open_item(self):
		source_cust = self.customer(tag="BAL")
		target_cust = self.customer(FOREIGN, tag="BALT")
		source = self.receipt(source_cust, 100, mode="Open").insert().submit()
		pe = frappe.db.get_value(DOCTYPE, source.name, "settlement_payment_entry")
		conv = frappe.get_doc(
			{
				"doctype": CONVERSION,
				"conversion_mode": "Balance",
				"company": COMPANY,
				"posting_date": nowdate(),
				"target_currency": FOREIGN,
				"source_party_type": "Customer",
				"source_party": source_cust,
				"source_account": RECEIVABLE_BASE,
				"conversion_amount": 50,
				"target_rate": 10,
				"target_party_type": "Customer",
				"target_party": target_cust,
				"target_account": RECEIVABLE_A,
			}
		).insert().submit()
		links = links_for_source(CONVERSION, conv.name)
		self.assertEqual({row.native_doctype for row in links}, {JOURNAL_ENTRY_DOCTYPE})
		pair = receipt_pair_names(source.name)[0]
		source_leg = load_source_leg(source.name, pair, PAYER)
		self.assertEqual(source_consumption(source_leg).converted, Decimal("50"))
		ple = self.active_ple(JOURNAL_ENTRY_DOCTYPE, links[0].native_name)
		je_name = links[0].native_name
		self.assertEqual({(row.account, row.against_voucher_type, row.against_voucher_no) for row in ple},
			{(RECEIVABLE_BASE, PAYMENT_ENTRY_DOCTYPE, pe), (RECEIVABLE_A, JOURNAL_ENTRY_DOCTYPE, je_name)})

	def test_native_je_source_conversion_uses_journal_entry_and_consumption(self):
		c1, c2 = self.customer(tag="JEC1"), self.customer(tag="JEC2")
		source = self.receipt(c1, 60).insert()
		source.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": c2,
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 40,
				"credit_exchange_rate": 1,
			},
		)
		source.save()
		source.submit()
		source_links = links_for_source(DOCTYPE, source.name)
		source_je = source_links[0].native_name
		self.assertEqual({row.native_doctype for row in source_links}, {JOURNAL_ENTRY_DOCTYPE})
		conv = make_receipt_conversion(source.name, FOREIGN)
		payer = next(leg for leg in conv.legs if leg.source_side == PAYER and leg.source_party == c1)
		payer.update({
			"conversion_amount": "30",
			"target_rate": "10",
			"target_account": FOREIGN_A_ACCOUNT,
			"target_party_type": None,
			"target_party": None,
		})
		for leg in conv.legs:
			if leg is not payer:
				leg.conversion_amount = "0"
		conv.insert()
		conv.submit()
		conv_links = links_for_source(CONVERSION, conv.name)
		self.assertEqual({row.native_doctype for row in conv_links}, {JOURNAL_ENTRY_DOCTYPE})
		pair = next(
			row for row in receipt_pair_names(source.name)
			if frappe.db.get_value("SmartProcess Accounting Pair", row, "credit_party") == c1
		)
		source_leg = load_source_leg(source.name, pair, PAYER)
		self.assertEqual(source_consumption(source_leg).converted, Decimal("30"))
		ple = frappe.get_all(
			"Payment Ledger Entry",
			filters={"company": COMPANY, "delinked": 0, "voucher_type": JOURNAL_ENTRY_DOCTYPE,
			         "voucher_no": ["in", [row.native_name for row in conv_links]]},
			fields=["account", "amount", "amount_in_account_currency", "against_voucher_type", "against_voucher_no"],
		)
		self.assertTrue(any(row.account == RECEIVABLE_BASE for row in ple))
		conv.cancel()
		self.assertEqual(source_consumption(source_leg).converted, Decimal("0"))

	def test_native_conversion_rounding_preserves_exact_base_and_balances(self):
		cust = self.customer(tag="RND")
		source = self.receipt(cust, 100).insert().submit()
		conv = make_receipt_conversion(source.name, FOREIGN)
		payer = next(leg for leg in conv.legs if leg.source_side == PAYER)
		payer.update({
			"conversion_amount": "100",
			"target_rate": "7",
			"target_account": FOREIGN_A_ACCOUNT,
			"target_party_type": None,
			"target_party": None,
		})
		for leg in conv.legs:
			if leg is not payer:
				leg.conversion_amount = "0"
		conv.insert()
		conv.submit()
		je = links_for_source(CONVERSION, conv.name)[0].native_name
		rows = self.active_gl(JOURNAL_ENTRY_DOCTYPE, je)
		self.assertEqual(sum(Decimal(str(row.debit)) for row in rows), Decimal("100"))
		self.assertEqual(sum(Decimal(str(row.credit)) for row in rows), Decimal("100"))
		pair = receipt_pair_names(source.name)[0]
		source_leg = load_source_leg(source.name, pair, PAYER)
		self.assertEqual(source_consumption(source_leg).converted, Decimal("100"))

	def test_native_links_are_audit_only_for_runtime_users(self):
		cust = self.customer(tag="AUDIT")
		doc = self.receipt(cust).insert().submit()
		existing = links_for_source(DOCTYPE, doc.name)[0]
		manual = {
			"doctype": LINK,
			"source_doctype": DOCTYPE,
			"source_name": doc.name,
			"native_doctype": existing.native_doctype,
			"native_name": existing.native_name,
			"company": COMPANY,
		}
		user = self.create_user(["Accounts User"])
		frappe.set_user(user)
		self.assertTrue(frappe.has_permission(LINK, "read"))
		self.assertFalse(frappe.has_permission(LINK, "create"))
		self.assertFalse(frappe.has_permission(LINK, "write"))
		self.assertFalse(frappe.has_permission(LINK, "delete"))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(manual).insert()
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(manual).insert()
		link_doc = frappe.get_doc(LINK, existing.name)
		link_doc.amount = float(link_doc.amount or 0) + 1
		with self.assertRaises(frappe.ValidationError):
			link_doc.save()
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc(LINK, existing.name)

	def test_accounts_manager_can_submit_native_posting_and_create_links(self):
		cust = self.customer(tag="MGR")
		user = self.create_user(["Accounts Manager"])
		frappe.set_user(user)
		doc = self.receipt(cust).insert().submit()
		frappe.set_user("Administrator")
		self.assertTrue(links_for_source(DOCTYPE, doc.name))
		self.assertTrue(frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry"))

	def test_native_backend_disabled_keeps_legacy_posting_path(self):
		pin_accounting_settings(enable_payment_entry_settlement=0)
		cust = self.customer(tag="LEG")
		doc = self.receipt(cust).insert().submit()
		self.assertFalse(links_for_source(DOCTYPE, doc.name))
		self.assertFalse(frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry"))
		self.assertFalse(frappe.db.exists(PAYMENT_ENTRY_DOCTYPE, {"reference_no": doc.name}))
		self.assertFalse(frappe.db.exists(JOURNAL_ENTRY_DOCTYPE, {"user_remark": ["like", f"%{doc.name}%"]}))
		postings = frappe.get_all(POSTING, filters={"source_document": doc.name, "docstatus": 1}, pluck="name")
		self.assertEqual(len(postings), 1)
		gl = frappe.get_all(
			"GL Entry",
			filters={"voucher_type": POSTING, "voucher_no": ["in", postings], "is_cancelled": 0},
			fields=["account", "debit", "credit"],
		)
		self.assertEqual(len(gl), 2)
		self.assertEqual(sum(Decimal(str(row.debit)) for row in gl), Decimal("100"))
		frappe.get_doc(DOCTYPE, doc.name).cancel()
		self.assertFalse(
			frappe.get_all(
				"GL Entry",
				filters={"voucher_type": POSTING, "voucher_no": ["in", postings], "is_cancelled": 0},
			)
		)

	def test_native_journal_entry_refuses_duplicate_posting(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.journal_entry import (
			post_document_via_journal_entry,
		)

		c1, c2 = self.customer(tag="DUP1"), self.customer(tag="DUP2")
		doc = self.receipt(c1, 100).insert()
		doc.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": c2,
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 50,
				"credit_exchange_rate": 1,
			},
		)
		doc.save()
		doc.submit()
		before_links = frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": doc.name})
		before_gl = frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0})
		with self.assertRaises(frappe.ValidationError):
			post_document_via_journal_entry(doc)
		self.assertEqual(frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": doc.name}), before_links)
		self.assertEqual(frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0}), before_gl)

	def test_linked_native_vouchers_cannot_be_cancelled_modified_deleted_or_amended(self):
		cust = self.customer(tag="GUARD")
		doc = self.receipt(cust).insert().submit()
		pe_name = frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry")
		pe = frappe.get_doc(PAYMENT_ENTRY_DOCTYPE, pe_name)
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the SmartProcess document instead"):
			pe.cancel()
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, pe_name, "docstatus"), 1)
		pe.reload()
		pe.party_name = "Blocked change"
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be modified independently"):
			pe.save()

		c1, c2 = self.customer(tag="GJE1"), self.customer(tag="GJE2")
		multi = self.receipt(c1, 100).insert()
		multi.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": c2,
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 50,
				"credit_exchange_rate": 1,
			},
		)
		multi.save()
		multi.submit()
		je_name = links_for_source(DOCTYPE, multi.name)[0].native_name
		je = frappe.get_doc(JOURNAL_ENTRY_DOCTYPE, je_name)
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the SmartProcess document instead"):
			je.cancel()
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je_name, "docstatus"), 1)
		je.reload()
		je.title = "Blocked change"
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be modified independently"):
			je.save()

		frappe.get_doc(DOCTYPE, doc.name).cancel()
		frappe.get_doc(DOCTYPE, multi.name).cancel()
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, pe_name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je_name, "docstatus"), 2)
		self.assertTrue(links_for_source(DOCTYPE, doc.name))
		self.assertTrue(links_for_source(DOCTYPE, multi.name))

		with self.assertRaisesRegex(frappe.ValidationError, "permanent accounting audit record"):
			frappe.delete_doc(PAYMENT_ENTRY_DOCTYPE, pe_name)
		with self.assertRaisesRegex(frappe.ValidationError, "Amend the SmartProcess document instead"):
			amended = frappe.copy_doc(frappe.get_doc(PAYMENT_ENTRY_DOCTYPE, pe_name))
			amended.amended_from = pe_name
			amended.docstatus = 0
			amended.insert()

	def test_accounts_user_cannot_submit_cancel_or_correct_native_documents(self):
		self.bank_account()
		cust = self.customer(tag="USR")
		posted = self.receipt(cust, 100).insert().submit()
		pe_name = frappe.db.get_value(DOCTYPE, posted.name, "settlement_payment_entry")
		link = links_for_source(DOCTYPE, posted.name)[0]
		manual = {
			"doctype": LINK,
			"source_doctype": DOCTYPE,
			"source_name": posted.name,
			"native_doctype": link.native_doctype,
			"native_name": link.native_name,
			"company": COMPANY,
		}
		user = self.create_user(["Accounts User"])
		frappe.set_user(user)
		draft = self.receipt(cust, 100).insert()
		with self.assertRaises(frappe.PermissionError):
			draft.submit()
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(DOCTYPE, posted.name).cancel()
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(DOCTYPE, posted.name).start_correction("Not allowed")
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the SmartProcess document instead"):
			frappe.get_doc(PAYMENT_ENTRY_DOCTYPE, pe_name).cancel()
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, pe_name, "docstatus"), 1)
		self.assertTrue(frappe.has_permission(LINK, "read"))
		self.assertFalse(frappe.has_permission(LINK, "create"))
		self.assertFalse(frappe.has_permission(LINK, "write"))
		self.assertFalse(frappe.has_permission(LINK, "delete"))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(manual).insert()
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(DOCTYPE, posted.name, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, pe_name, "docstatus"), 1)

	def test_accounts_manager_native_workflow_and_guards(self):
		self.bank_account()
		cust = self.customer(tag="MGRW")
		link = None
		user = self.create_user(["Accounts Manager"])
		frappe.set_user(user)
		doc = self.receipt(cust, 100).insert().submit()
		old_pe = frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry")
		self.assertTrue(old_pe)
		source = frappe.get_doc(DOCTYPE, doc.name)
		result = source.start_correction("manager native correction")
		replacement = frappe.get_doc(DOCTYPE, result["name"])
		replacement.submit()
		new_pe = frappe.db.get_value(DOCTYPE, replacement.name, "settlement_payment_entry")
		self.assertNotEqual(new_pe, old_pe)
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, old_pe, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, new_pe, "docstatus"), 1)
		link = links_for_source(DOCTYPE, replacement.name)[0]
		manual = {
			"doctype": LINK,
			"source_doctype": DOCTYPE,
			"source_name": replacement.name,
			"native_doctype": link.native_doctype,
			"native_name": link.native_name,
			"company": COMPANY,
		}
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(manual).insert()
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the SmartProcess document instead"):
			frappe.get_doc(PAYMENT_ENTRY_DOCTYPE, new_pe).cancel()
		frappe.get_doc(DOCTYPE, replacement.name).cancel()
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, new_pe, "docstatus"), 2)

	def test_system_manager_native_workflow_and_guards(self):
		c1, c2 = self.customer(tag="SM1"), self.customer(tag="SM2")
		self.bank_account()
		user = self.create_user(["System Manager", "Accounts User"])
		frappe.set_user(user)
		doc = self.receipt(c1, 100).insert()
		doc.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": c2,
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 50,
				"credit_exchange_rate": 1,
			},
		)
		doc.save()
		doc.submit()
		je_name = links_for_source(DOCTYPE, doc.name)[0].native_name
		link = links_for_source(DOCTYPE, doc.name)[0]
		manual = {
			"doctype": LINK,
			"source_doctype": DOCTYPE,
			"source_name": doc.name,
			"native_doctype": link.native_doctype,
			"native_name": link.native_name,
			"company": COMPANY,
		}
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(manual).insert()
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the SmartProcess document instead"):
			frappe.get_doc(JOURNAL_ENTRY_DOCTYPE, je_name).cancel()
		frappe.get_doc(DOCTYPE, doc.name).cancel()
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je_name, "docstatus"), 2)

	def test_path_a_and_legacy_documents_refuse_duplicate_native_posting(self):
		from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.journal_entry import (
			post_document_via_journal_entry,
		)
		from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.engine import (
			post_via_payment_entry,
		)

		cust = self.customer(tag="DUP-PE")
		doc = self.receipt(cust, 100).insert().submit()
		pe_name = frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry")
		before = (
			frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": doc.name}),
			frappe.db.count(PAYMENT_ENTRY_DOCTYPE, {"reference_no": doc.name}),
			frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0}),
		)
		with self.assertRaises(frappe.ValidationError):
			post_via_payment_entry(frappe.get_doc(DOCTYPE, doc.name))
		self.assertEqual(
			(
				frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": doc.name}),
				frappe.db.count(PAYMENT_ENTRY_DOCTYPE, {"reference_no": doc.name}),
				frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0}),
			),
			before,
		)
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, pe_name, "docstatus"), 1)

		pin_accounting_settings(enable_payment_entry_settlement=0)
		legacy_cust = self.customer(tag="DUP-LEG")
		legacy = self.receipt(legacy_cust, 100).insert().submit()
		legacy_links = frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": legacy.name})
		legacy_gl = frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0})
		pin_accounting_settings(enable_payment_entry_settlement=1)
		with self.assertRaisesRegex(frappe.ValidationError, "already has a SmartProcess accounting posting"):
			post_document_via_journal_entry(frappe.get_doc(DOCTYPE, legacy.name))
		self.assertEqual(frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": legacy.name}), legacy_links)
		self.assertEqual(frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0}), legacy_gl)

	def test_mixed_legacy_and_native_balance_conversion_uses_legacy_posting(self):
		cust = self.customer(tag="MIX")
		target_cust = self.customer(FOREIGN, tag="MIXT")
		pin_accounting_settings(enable_payment_entry_settlement=0)
		legacy = self.receipt(cust, 100).insert().submit()
		pin_accounting_settings(enable_payment_entry_settlement=1)
		native = self.receipt(cust, 100).insert().submit()
		self.assertTrue(links_for_source(DOCTYPE, native.name))
		conv = frappe.get_doc(
			{
				"doctype": CONVERSION,
				"conversion_mode": "Balance",
				"company": COMPANY,
				"posting_date": nowdate(),
				"target_currency": FOREIGN,
				"source_party_type": "Customer",
				"source_party": cust,
				"source_account": RECEIVABLE_BASE,
				"conversion_amount": 150,
				"target_rate": 10,
				"target_party_type": "Customer",
				"target_party": target_cust,
				"target_account": RECEIVABLE_A,
			}
		).insert().submit()
		self.assertFalse(links_for_source(CONVERSION, conv.name))
		self.assertEqual(len(conv.legs), 2)
		gl = frappe.get_all(
			"GL Entry",
			filters={"voucher_type": CONVERSION, "voucher_no": conv.name, "is_cancelled": 0},
			fields=["account", "debit", "credit"],
		)
		self.assertEqual(len(gl), 4)
		self.assertEqual(sum(Decimal(str(row.debit)) for row in gl), Decimal("150"))
		consumed = []
		for source in (legacy, native):
			pair = receipt_pair_names(source.name)[0]
			leg = load_source_leg(source.name, pair, PAYER)
			consumed.append(source_consumption(leg).converted)
		self.assertEqual(sorted(consumed), [Decimal("50"), Decimal("100")])
		self.assertEqual(sum(consumed), Decimal("150"))
		conv.cancel()
		for doc in (legacy, native):
			pair = receipt_pair_names(doc.name)[0]
			leg = load_source_leg(doc.name, pair, PAYER)
			self.assertEqual(source_consumption(leg).converted, Decimal("0"))
			frappe.get_doc(DOCTYPE, doc.name).cancel()
		self.assertEqual(frappe.db.get_value(DOCTYPE, legacy.name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value(DOCTYPE, native.name, "docstatus"), 2)

	def test_path_a_open_pe_reconciliation_and_exchange_difference(self):
		cust = self.customer(FOREIGN, tag="PEFX")
		invoice = self.invoice(cust, 100, FOREIGN, 12, tag="PEFX")
		receipt = self.receipt(cust, 100, mode="Open", currency=FOREIGN).insert().submit()
		pe_name = frappe.db.get_value(DOCTYPE, receipt.name, "settlement_payment_entry")
		self.assertTrue(pe_name)
		filters = {
			"company": COMPANY,
			"party_type": "Customer",
			"party": cust,
			"account": RECEIVABLE_A,
			"currency": FOREIGN,
		}
		entries = workbench.load_entries(filters)
		self.assertTrue(
			any(
				row.get("reference_type") == PAYMENT_ENTRY_DOCTYPE and row.get("reference_name") == pe_name
				for row in entries["payments"]
			)
		)
		preview = workbench.preview_allocations(filters)
		difference = sum((Decimal(str(row.get("difference_amount") or 0)) for row in preview), Decimal("0"))
		self.assertEqual(abs(difference), Decimal("200"))
		workbench.reconcile_entries(filters, preview)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount"), 0)
		fx_gl = frappe.get_all(
			"GL Entry",
			filters={"company": COMPANY, "account": "Exchange Gain/Loss - SPV2", "is_cancelled": 0},
			fields=["debit", "credit"],
		)
		net = sum((Decimal(str(row.debit)) - Decimal(str(row.credit)) for row in fx_gl), Decimal("0"))
		self.assertEqual(abs(net), Decimal("200"))
		frappe.get_doc(DOCTYPE, receipt.name).cancel()
		self.assertEqual(frappe.db.get_value(PAYMENT_ENTRY_DOCTYPE, pe_name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount"), 100)

	def test_je_advance_fifo_and_exchange_gain_loss_and_cancel(self):
		cust = self.customer(FOREIGN, tag="FIFO")
		inv1 = self.invoice(cust, 100, FOREIGN, 10, "2026-12-05", "FIFO1")
		inv2 = self.invoice(cust, 50, FOREIGN, 10, "2026-12-06", "FIFO2")
		# multi-row base receipt using generic header forces JE; use two customer lines instead for open advance
		base_cust = self.customer(tag="FIFO-B")
		advance = self.receipt(base_cust, 100).insert()
		advance.append(
			"operational_pairs",
			{
				"receipt_recipient_type": "Customer",
				"receipt_recipient": self.customer(tag="FIFO-D"),
				"receipt_currency": BASE,
				"credit_account": RECEIVABLE_BASE,
				"credit_amount": 20,
				"credit_exchange_rate": 1,
			},
		)
		advance.save()
		advance.submit()
		# a second base advance is not needed; test standard workbench sees native JE rows as payments
		filters = {"company": COMPANY, "party_type": "Customer", "party": base_cust, "account": RECEIVABLE_BASE, "currency": BASE}
		inv_b = self.invoice(base_cust, 150, BASE, 1, "2026-12-05", "FIFOB")
		entries = workbench.load_entries(filters)
		self.assertTrue(any(row.reference_type == JOURNAL_ENTRY_DOCTYPE for row in entries["payments"]))
		preview = workbench.preview_allocations(filters)
		workbench.reconcile_entries(filters, preview)
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv_b.name, "outstanding_amount"), 50)
		# exchange difference via native JE advance
		base_adv = frappe.get_doc(
			{
				"doctype": JOURNAL_ENTRY_DOCTYPE,
				"company": COMPANY,
				"posting_date": "2026-12-10",
				"multi_currency": 1,
				"accounts": [
					{"account": BASE_BANK, "debit_in_account_currency": 950, "exchange_rate": 1},
					{"account": RECEIVABLE_A, "party_type": "Customer", "party": cust,
					 "credit_in_account_currency": 100, "exchange_rate": 9.5},
				],
			}
		).insert().submit()
		# standard workbench handles native JE advances and posts exchange gain/loss
		fx_filters = {"company": COMPANY, "party_type": "Customer", "party": cust, "account": RECEIVABLE_A, "currency": FOREIGN}
		fx_entries = workbench.load_entries(fx_filters)
		fx_preview = workbench.preview_allocations(fx_filters)
		self.assertEqual(len(fx_entries["payments"]), 1)
		self.assertEqual(Decimal(str(fx_preview[0]["difference_amount"])), Decimal("-50"))
		workbench.reconcile_entries(fx_filters, fx_preview)
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv1.name, "outstanding_amount"), 0)
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv2.name, "outstanding_amount"), 50)
		fx_gl = frappe.get_all(
			"GL Entry",
			filters={"company": COMPANY, "account": "Exchange Gain/Loss - SPV2", "is_cancelled": 0},
			fields=["debit", "credit"],
		)
		self.assertEqual(sum(Decimal(str(row.debit)) for row in fx_gl), Decimal("50"))
		frappe.get_doc(JOURNAL_ENTRY_DOCTYPE, base_adv.name).cancel()
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv1.name, "outstanding_amount"), 100)
