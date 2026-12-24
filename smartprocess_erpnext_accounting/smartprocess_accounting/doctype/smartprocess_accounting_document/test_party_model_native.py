"""Native backend proofs for the v1.2.2 party current-account model.

Shareholder current accounts are independent Payable ledgers per currency and
intermediary current accounts are independent Receivable ledgers per currency,
matching ERPNext core Party Type validation. Both debit and credit movements
are allowed on the compatible account. Every test rolls back its transaction.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.utils import add_days, nowdate

from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend import (
	JOURNAL_ENTRY_DOCTYPE,
	links_for_source,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.native_backend.journal_entry import (
	post_document_via_journal_entry,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.posting import validate_document
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt import ReceiptValidationError
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_api import (
	make_receipt_conversion,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
	PAYER,
	load_source_leg,
	receipt_pair_names,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.conversion_consumption import (
	source_consumption,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_contract import BANK_RECEIVER
from smartprocess_erpnext_accounting.smartprocess_accounting.netting import preview_balances

from .test_native_backend import (
	BASE,
	COMPANY,
	FEE_ACCOUNT,
	LINK,
	PAYMENT_ENTRY_DOCTYPE,
	NativeBackendFixtures,
	pin_accounting_settings,
)

DOCTYPE = "SmartProcess Accounting Document"
POSTING = "SmartProcess Accounting Posting"
INTERMEDIARY = "SmartProcess Financial Intermediary"
SHAREHOLDER = "Shareholder"
CURRENCIES = ("IRR", "USD")
ACCOUNT_TYPES = {INTERMEDIARY: "Receivable", SHAREHOLDER: "Payable"}
ROOT_TYPES = {INTERMEDIARY: "Asset", SHAREHOLDER: "Liability"}


class TestPartyModelNative(NativeBackendFixtures):
	def setUp(self):
		super().setUp()
		pin_accounting_settings(
			enable_v2_posting=1,
			enable_payment_entry_settlement=1,
			enable_shareholder_accounting=1,
			show_shareholder_in_smart_document=1,
			payment_fee_account=FEE_ACCOUNT,
		)
		self._ensure_currencies()
		self.accounts = {}
		self.parties = {}
		for party_type in (INTERMEDIARY, SHAREHOLDER):
			for currency in CURRENCIES:
				account = self.new_account(
					f"{party_type} Current {currency}",
					ACCOUNT_TYPES[party_type],
					ROOT_TYPES[party_type],
					currency,
				)
				self.accounts[(party_type, currency)] = account
				self.parties[(party_type, currency)] = (
					self.new_intermediary(currency, account)
					if party_type == INTERMEDIARY
					else self.new_shareholder(currency)
				)

	def _ensure_currencies(self):
		for currency in CURRENCIES:
			if not frappe.db.exists("Currency", currency):
				frappe.get_doc(
					{
						"doctype": "Currency",
						"currency_name": currency,
						"symbol": currency,
						"enabled": 1,
						"number_format": "#,###.##",
					}
				).insert()
			elif not frappe.db.get_value("Currency", currency, "enabled"):
				frappe.db.set_value("Currency", currency, "enabled", 1)

	def new_account(self, label, account_type, root_type, currency):
		parent = frappe.db.get_value(
			"Account",
			{"company": COMPANY, "root_type": root_type, "is_group": 1},
			"name",
			order_by="lft desc",
		)
		name = f"SP Party Model {label} {frappe.generate_hash(length=6)}"
		return frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": name,
				"parent_account": parent,
				"company": COMPANY,
				"root_type": root_type,
				"report_type": "Balance Sheet",
				"account_currency": currency,
				"account_type": account_type,
				"is_group": 0,
			}
		).insert().name

	def new_intermediary(self, currency, account):
		name = f"SP Party Model FI {currency} {frappe.generate_hash(length=6)}"
		return frappe.get_doc(
			{
				"doctype": INTERMEDIARY,
				"naming_series": "SP-FI-.YYYY.-.#####",
				"intermediary_name": name,
				"default_company": COMPANY,
				"default_currency": currency,
				"accounts": [{"company": COMPANY, "account": account}],
			}
		).insert().name

	def new_shareholder(self, currency):
		name = f"SP Party Model SH {currency} {frappe.generate_hash(length=6)}"
		return frappe.get_doc(
			{
				"doctype": SHAREHOLDER,
				"naming_series": "ACC-SH-.YYYY.-",
				"title": name,
				"company": COMPANY,
				"custom_sp_default_currency": currency,
			}
		).insert().name

	def flow(self, operation_type, party_type, currency, *, amount=100, posting_date=None, fee=0, rate=1):
		party = self.parties[(party_type, currency)]
		account = self.accounts[(party_type, currency)]
		row = {
			"receipt_recipient_type": party_type,
			"receipt_recipient": party,
			"receipt_currency": currency,
		}
		if posting_date:
			row["receipt_posting_date"] = posting_date
		if operation_type == "Payment":
			row.update(
				{
					"debit_account": account,
					"debit_amount": amount,
					"debit_exchange_rate": rate,
				}
			)
			if fee:
				row["payment_fee"] = fee
		else:
			row.update(
				{
					"credit_account": account,
					"credit_amount": amount,
					"credit_exchange_rate": rate,
				}
			)
		return frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"operation_type": operation_type,
				"company": COMPANY,
				"posting_date": nowdate(),
				"general_reference": f"SP Party Model {frappe.generate_hash(length=8)}",
				"settlement_mode": "Open",
				"receipt_receiver_kind": BANK_RECEIVER,
				"receipt_bank_account": self.bank_account(),
				"receipt_payer_currency": BASE,
				"receipt_payer_exchange_rate": 1,
				"receipt_credit_currency": currency,
				"operational_pairs": [row],
			}
		)

	def gl_for_party(self, party_type, party):
		return frappe.get_all(
			"GL Entry",
			filters={
				"company": COMPANY,
				"party_type": party_type,
				"party": party,
				"is_cancelled": 0,
			},
			fields=[
				"voucher_type",
				"voucher_no",
				"account",
				"account_currency",
				"party_type",
				"party",
				"debit",
				"credit",
				"debit_in_account_currency",
				"credit_in_account_currency",
			],
			order_by="creation, name",
		)

	def ple_for_account(self, account, party_type, party):
		return frappe.get_all(
			"Payment Ledger Entry",
			filters={
				"company": COMPANY,
				"account": account,
				"party_type": party_type,
				"party": party,
				"delinked": 0,
			},
			fields=[
				"account",
				"account_type",
				"account_currency",
				"party_type",
				"party",
				"amount",
				"amount_in_account_currency",
				"voucher_type",
				"voucher_no",
			],
		)

	def assert_native_journal_entry(self, doc):
		self.assertFalse(frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry"))
		links = links_for_source(DOCTYPE, doc.name)
		self.assertTrue(links)
		self.assertEqual({row.native_doctype for row in links}, {JOURNAL_ENTRY_DOCTYPE})
		self.assertFalse(frappe.db.exists(POSTING, {"source_document": doc.name}))
		return links

	def test_shareholder_and_intermediary_irr_usd_both_directions_are_independent(self):
		amounts = {
			(SHAREHOLDER, "IRR"): (150, 50),
			(SHAREHOLDER, "USD"): (10, 4),
			(INTERMEDIARY, "IRR"): (200, 75),
			(INTERMEDIARY, "USD"): (20, 7),
		}
		documents = []
		for party_type in (SHAREHOLDER, INTERMEDIARY):
			for currency in CURRENCIES:
				credit_amount, debit_amount = amounts[(party_type, currency)]
				with self.subTest(party_type=party_type, currency=currency, direction="credit"):
					doc = self.flow("Receipt", party_type, currency, amount=credit_amount).insert().submit()
					documents.append((doc, party_type, currency, "credit"))
					self.assert_native_journal_entry(doc)
				with self.subTest(party_type=party_type, currency=currency, direction="debit"):
					doc = self.flow("Payment", party_type, currency, amount=debit_amount).insert().submit()
					documents.append((doc, party_type, currency, "debit"))
					self.assert_native_journal_entry(doc)

		for party_type in (SHAREHOLDER, INTERMEDIARY):
			for currency in CURRENCIES:
				with self.subTest(party_type=party_type, currency=currency):
					party = self.parties[(party_type, currency)]
					account = self.accounts[(party_type, currency)]
					credit_amount, debit_amount = amounts[(party_type, currency)]
					rows = self.gl_for_party(party_type, party)
					self.assertEqual(len(rows), 2)
					self.assertTrue(all(row.account == account for row in rows))
					self.assertEqual({row.account_currency for row in rows}, {currency})
					self.assertEqual(
						sum(Decimal(str(row.debit_in_account_currency)) for row in rows),
						Decimal(debit_amount),
					)
					self.assertEqual(
						sum(Decimal(str(row.credit_in_account_currency)) for row in rows),
						Decimal(credit_amount),
					)
					payment = [row for row in rows if row.voucher_type == JOURNAL_ENTRY_DOCTYPE]
					self.assertEqual(len(payment), 2)
					for row in rows:
						gl = frappe.get_all(
							"GL Entry",
							filters={"voucher_type": row.voucher_type, "voucher_no": row.voucher_no, "is_cancelled": 0},
							fields=["debit", "credit"],
						)
						self.assertEqual(
							sum(Decimal(str(item.debit)) for item in gl),
							sum(Decimal(str(item.credit)) for item in gl),
							"each voucher balances in company currency",
						)
					ple = self.ple_for_account(account, party_type, party)
					self.assertTrue(ple)
					self.assertEqual({row.account_type for row in ple}, {ACCOUNT_TYPES[party_type]})
					self.assertEqual({row.account_currency for row in ple}, {currency})
					# Stored PLE sign follows the stored account_type:
					# Receivable = debit - credit, Payable = credit - debit.
					expected_ple = (
						debit_amount - credit_amount
						if ACCOUNT_TYPES[party_type] == "Receivable"
						else credit_amount - debit_amount
					)
					self.assertEqual(
						sum(Decimal(str(row.amount_in_account_currency)) for row in ple),
						Decimal(expected_ple),
					)

		# Cancelling one document leaves only its counterpart and every other ledger untouched.
		first, party_type, currency, _direction = documents[0]
		first = frappe.get_doc(DOCTYPE, first.name).cancel()
		remaining = self.gl_for_party(party_type, self.parties[(party_type, currency)])
		self.assertEqual(len(remaining), 1)
		self.assertNotEqual(remaining[0].voucher_no, first.name)
		for doc, other_type, other_currency, _direction in documents[1:]:
			self.assertEqual(frappe.db.get_value(DOCTYPE, doc.name, "docstatus"), 1)
			self.assertTrue(self.gl_for_party(other_type, self.parties[(other_type, other_currency)]))
		for doc, *_ in documents[1:]:
			frappe.get_doc(DOCTYPE, doc.name).cancel()
		for party_type in (SHAREHOLDER, INTERMEDIARY):
			for currency in CURRENCIES:
				self.assertFalse(
					self.gl_for_party(party_type, self.parties[(party_type, currency)])
				)

	def test_incompatible_account_type_is_rejected_before_posting(self):
		shareholder_irr = self.parties[(SHAREHOLDER, "IRR")]
		intermediary_irr = self.parties[(INTERMEDIARY, "IRR")]
		cases = (
			(SHAREHOLDER, shareholder_irr, self.accounts[(INTERMEDIARY, "IRR")], "Payable"),
			(INTERMEDIARY, intermediary_irr, self.accounts[(SHAREHOLDER, "IRR")], "Receivable"),
		)
		for party_type, party, wrong_account, required in cases:
			with self.subTest(party_type=party_type):
				doc = frappe.get_doc(
					{
						"doctype": DOCTYPE,
						"operation_type": "Receipt",
						"company": COMPANY,
						"posting_date": nowdate(),
						"general_reference": f"SP Wrong Type {frappe.generate_hash(length=8)}",
						"settlement_mode": "Open",
						"receipt_receiver_kind": BANK_RECEIVER,
						"receipt_bank_account": self.bank_account(),
						"receipt_payer_currency": BASE,
						"receipt_payer_exchange_rate": 1,
						"receipt_credit_currency": "IRR",
						"operational_pairs": [
							{
								"receipt_recipient_type": party_type,
								"receipt_recipient": party,
								"receipt_currency": "IRR",
								"credit_account": wrong_account,
								"credit_amount": 100,
								"credit_exchange_rate": 1,
							}
						],
					}
				)
				with self.assertRaises(ReceiptValidationError) as caught:
					doc.insert().submit()
				message = str(caught.exception)
				self.assertIn("سازگار نیست", message)
				self.assertIn(f"requires an Account of type {required}", message)
				self.assertFalse(
					frappe.db.exists("GL Entry", {"company": COMPANY, "party": party, "is_cancelled": 0})
				)
				self.assertFalse(frappe.db.exists(POSTING, {"source_document": doc.name}))

	def test_core_journal_entry_still_rejects_mismatched_party_and_account(self):
		party = self.parties[(SHAREHOLDER, "IRR")]
		je = frappe.get_doc(
			{
				"doctype": JOURNAL_ENTRY_DOCTYPE,
				"company": COMPANY,
				"posting_date": nowdate(),
				"accounts": [
					{
						"account": self.accounts[(INTERMEDIARY, "IRR")],
						"party_type": SHAREHOLDER,
						"party": party,
						"credit_in_account_currency": 100,
					},
					{
						"account": self.accounts[(SHAREHOLDER, "IRR")],
						"credit_in_account_currency": 100,
					},
				],
			}
		)
		with self.assertRaisesRegex(frappe.ValidationError, "have different account types"):
			je.insert().submit()
		self.assertFalse(frappe.db.exists("GL Entry", {"company": COMPANY, "party": party, "is_cancelled": 0}))

	def test_multirow_multidate_current_accounts_use_one_journal_entry_per_date(self):
		first = self.flow("Receipt", SHAREHOLDER, "IRR", amount=100, posting_date=add_days(nowdate(), -2)).insert()
		second_party = self.new_shareholder("IRR")
		first.append(
			"operational_pairs",
			{
				"receipt_recipient_type": SHAREHOLDER,
				"receipt_recipient": second_party,
				"receipt_currency": "IRR",
				"credit_account": self.accounts[(SHAREHOLDER, "IRR")],
				"credit_amount": 60,
				"credit_exchange_rate": 1,
				"receipt_posting_date": add_days(nowdate(), -1),
			},
		)
		first.save()
		first.submit()
		links = self.assert_native_journal_entry(first)
		je_names = {row.native_name for row in links}
		self.assertEqual(len(je_names), 2)
		dates = {
			str(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, name, "posting_date"))
			for name in je_names
		}
		self.assertEqual(dates, {add_days(nowdate(), -2), add_days(nowdate(), -1)})
		for name in je_names:
			self.assertEqual(len(self.active_gl(JOURNAL_ENTRY_DOCTYPE, name)), 2)
		frappe.get_doc(DOCTYPE, first.name).cancel()
		for name in je_names:
			self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, name, "docstatus"), 2)
		self.assertTrue(links_for_source(DOCTYPE, first.name))
		self.assertFalse(self.gl_for_party(SHAREHOLDER, self.parties[(SHAREHOLDER, "IRR")]))
		self.assertFalse(self.gl_for_party(SHAREHOLDER, second_party))

	def test_payment_fee_and_transfer_current_accounts_use_native_journal_entries(self):
		payment = self.flow("Payment", INTERMEDIARY, "USD", amount=100, fee=2).insert().submit()
		fee_links = self.assert_native_journal_entry(payment)
		fee_je = fee_links[0].native_name
		fee_rows = self.active_gl(JOURNAL_ENTRY_DOCTYPE, fee_je)
		self.assertEqual(len(fee_rows), 3)
		accounts = {row.account for row in fee_rows}
		self.assertIn(self.accounts[(INTERMEDIARY, "USD")], accounts)
		self.assertIn(FEE_ACCOUNT, accounts)
		self.assertIn(self.bank_account_ledger(), accounts)

		transfer = self.flow("Transfer", SHAREHOLDER, "IRR", amount=40).insert().submit()
		self.assert_native_journal_entry(transfer)
		rows = self.gl_for_party(SHAREHOLDER, self.parties[(SHAREHOLDER, "IRR")])
		self.assertEqual(len(rows), 1)
		self.assertEqual(Decimal(str(rows[0].credit_in_account_currency)), Decimal("40"))

	def bank_account_ledger(self):
		return frappe.db.get_value(
			"Bank Account", self.bank_account(), "account"
		)

	def test_netting_between_intermediary_and_shareholder_uses_native_journal_entry(self):
		# A Receipt credits the intermediary Receivable account, creating a credit balance.
		seed = self.flow("Receipt", INTERMEDIARY, "IRR", amount=100).insert().submit()
		self.assert_native_journal_entry(seed)
		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"operation_type": "Netting",
				"company": COMPANY,
				"posting_date": nowdate(),
				"general_reference": f"SP Party Netting {frappe.generate_hash(length=8)}",
				"general_description": "Current-account netting proof",
				"netting_mode": "Transfer Balance",
				"netting_currency": "IRR",
				"netting_exchange_rate": 1,
				"netting_amount": 25,
				"netting_source_party_type": INTERMEDIARY,
				"netting_source_party": self.parties[(INTERMEDIARY, "IRR")],
				"netting_source_account": self.accounts[(INTERMEDIARY, "IRR")],
				"netting_target_party_type": SHAREHOLDER,
				"netting_target_party": self.parties[(SHAREHOLDER, "IRR")],
				"netting_target_account": self.accounts[(SHAREHOLDER, "IRR")],
			}
		)
		before = preview_balances(
			COMPANY,
			doc.posting_date,
			"IRR",
			{
				"source": {
					"account": doc.netting_source_account,
					"party_type": doc.netting_source_party_type,
					"party": doc.netting_source_party,
				},
				"target": {
					"account": doc.netting_target_account,
					"party_type": doc.netting_target_party_type,
					"party": doc.netting_target_party,
				},
			},
		)
		doc.insert().submit()
		links = self.assert_native_journal_entry(doc)
		self.assertEqual({row.native_doctype for row in links}, {JOURNAL_ENTRY_DOCTYPE})
		after = preview_balances(
			COMPANY,
			doc.posting_date,
			"IRR",
			{
				"source": {
					"account": doc.netting_source_account,
					"party_type": doc.netting_source_party_type,
					"party": doc.netting_source_party,
				},
				"target": {
					"account": doc.netting_target_account,
					"party_type": doc.netting_target_party_type,
					"party": doc.netting_target_party,
				},
			},
		)
		# A negative source balance is cleared by a debit: source moves toward zero
		# (+25 in debit-minus-credit view) and target receives the credit (-25).
		self.assertEqual(Decimal(before["source"]["amount"]) + Decimal("25"), Decimal(after["source"]["amount"]))
		self.assertEqual(Decimal(before["target"]["amount"]) - Decimal("25"), Decimal(after["target"]["amount"]))
		doc.cancel()
		restored = preview_balances(
			COMPANY,
			doc.posting_date,
			"IRR",
			{
				"source": {
					"account": doc.netting_source_account,
					"party_type": doc.netting_source_party_type,
					"party": doc.netting_source_party,
				},
				"target": {
					"account": doc.netting_target_account,
					"party_type": doc.netting_target_party_type,
					"party": doc.netting_target_party,
				},
			},
		)
		self.assertEqual(Decimal(restored["source"]["amount"]), Decimal(before["source"]["amount"]))
		self.assertEqual(Decimal(restored["target"]["amount"]), Decimal(before["target"]["amount"]))

	def test_conversion_targets_current_accounts_use_native_journal_entry(self):
		cust = self.customer(tag="PMCONV")
		source = self.receipt(cust, 100, mode="Open").insert().submit()
		source_pair = receipt_pair_names(source.name)[0]
		source_leg = load_source_leg(source.name, source_pair, PAYER)
		conversions = []
		for party_type, amount in ((SHAREHOLDER, 20), (INTERMEDIARY, 20)):
			with self.subTest(party_type=party_type):
				conv = make_receipt_conversion(source.name, "USD")
				payer = next(leg for leg in conv.legs if leg.source_side == PAYER)
				payer.update(
					{
						"conversion_amount": str(amount),
						"target_rate": "1",
						"target_account": self.accounts[(party_type, "USD")],
						"target_party_type": party_type,
						"target_party": self.parties[(party_type, "USD")],
					}
				)
				for leg in conv.legs:
					if leg is not payer:
						leg.conversion_amount = "0"
				conv.insert().submit()
				links = links_for_source("SmartProcess Receipt Conversion", conv.name)
				self.assertTrue(links)
				self.assertEqual({row.native_doctype for row in links}, {JOURNAL_ENTRY_DOCTYPE})
				je = links[0].native_name
				rows = self.active_gl(JOURNAL_ENTRY_DOCTYPE, je)
				target_rows = [
					row for row in rows if row.account == self.accounts[(party_type, "USD")]
				]
				self.assertEqual(len(target_rows), 1)
				self.assertEqual(target_rows[0].party_type, party_type)
				self.assertEqual(target_rows[0].party, self.parties[(party_type, "USD")])
				self.assertEqual(Decimal(str(target_rows[0].credit_in_account_currency)), Decimal("20"))
				conversions.append((conv, je))
		self.assertEqual(source_consumption(source_leg).converted, Decimal("40"))
		for conv, je in conversions:
			conv.cancel()
			self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je, "docstatus"), 2)
		self.assertEqual(source_consumption(source_leg).converted, Decimal("0"))

	def test_flag_off_legacy_path_still_posts_current_accounts_both_directions(self):
		pin_accounting_settings(enable_payment_entry_settlement=0)
		for party_type in (SHAREHOLDER, INTERMEDIARY):
			for operation_type in ("Receipt", "Payment"):
				with self.subTest(party_type=party_type, operation_type=operation_type):
					doc = self.flow(operation_type, party_type, "IRR", amount=100).insert().submit()
					self.assertFalse(links_for_source(DOCTYPE, doc.name))
					self.assertFalse(frappe.db.get_value(DOCTYPE, doc.name, "settlement_payment_entry"))
					postings = frappe.get_all(
						POSTING, filters={"source_document": doc.name, "docstatus": 1}, pluck="name"
					)
					self.assertEqual(len(postings), 1)
					rows = frappe.get_all(
						"GL Entry",
						filters={
							"voucher_type": POSTING,
							"voucher_no": ["in", postings],
							"is_cancelled": 0,
						},
						fields=["account", "party_type", "party", "account_currency", "debit", "credit"],
					)
					party_row = next(r for r in rows if r.account == self.accounts[(party_type, "IRR")])
					self.assertEqual(party_row.party_type, party_type)
					self.assertEqual(party_row.party, self.parties[(party_type, "IRR")])
					self.assertEqual(party_row.account_currency, "IRR")
					frappe.get_doc(DOCTYPE, doc.name).cancel()
					self.assertFalse(
						frappe.db.exists(
							"GL Entry",
							{"voucher_type": POSTING, "voucher_no": ["in", postings], "is_cancelled": 0},
						)
					)

	def test_duplicate_prevention_cancel_amend_resubmit_for_current_accounts(self):
		doc = self.flow("Receipt", SHAREHOLDER, "USD", amount=100).insert().submit()
		old_links = self.assert_native_journal_entry(doc)
		old_je = old_links[0].native_name
		before_links = frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": doc.name})
		before_gl = frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0})
		with self.assertRaises(frappe.ValidationError):
			post_document_via_journal_entry(frappe.get_doc(DOCTYPE, doc.name))
		self.assertEqual(
			frappe.db.count(LINK, {"source_doctype": DOCTYPE, "source_name": doc.name}), before_links
		)
		self.assertEqual(frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0}), before_gl)

		result = frappe.get_doc(DOCTYPE, doc.name).start_correction("party model correction")
		source = frappe.get_doc(DOCTYPE, doc.name)
		replacement = frappe.get_doc(result["doctype"], result["name"])
		self.assertEqual(source.docstatus, 2)
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, old_je, "docstatus"), 2)
		self.assertEqual(links_for_source(DOCTYPE, doc.name)[0].native_name, old_je)
		replacement.submit()
		new_links = links_for_source(DOCTYPE, replacement.name)
		self.assertTrue(new_links)
		new_je = new_links[0].native_name
		self.assertNotEqual(new_je, old_je)
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, new_je, "docstatus"), 1)
		self.assertTrue(self.gl_for_party(SHAREHOLDER, self.parties[(SHAREHOLDER, "USD")]))

	def test_permissions_and_direct_voucher_cancel_guard_for_current_accounts(self):
		user = self.create_user(["Accounts User"])
		draft = self.flow("Receipt", INTERMEDIARY, "IRR", amount=50).insert()
		frappe.set_user(user)
		with self.assertRaises(frappe.PermissionError):
			draft.submit()
		frappe.set_user("Administrator")
		posted = self.flow("Receipt", INTERMEDIARY, "IRR", amount=50).insert().submit()
		links = self.assert_native_journal_entry(posted)
		je_name = links[0].native_name
		frappe.set_user(user)
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(DOCTYPE, posted.name).cancel()
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the SmartProcess document instead"):
			frappe.get_doc(JOURNAL_ENTRY_DOCTYPE, je_name).cancel()
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je_name, "docstatus"), 1)
		frappe.get_doc(DOCTYPE, posted.name).cancel()
		self.assertEqual(frappe.db.get_value(JOURNAL_ENTRY_DOCTYPE, je_name, "docstatus"), 2)

	def test_validate_document_accepts_both_directions_on_each_compatible_account(self):
		for party_type in (SHAREHOLDER, INTERMEDIARY):
			for operation_type in ("Receipt", "Payment"):
				with self.subTest(party_type=party_type, operation_type=operation_type):
					doc = self.flow(operation_type, party_type, "USD", amount=12).insert()
					lines = validate_document(doc)
					party_lines = [line for line in lines if line.account == self.accounts[(party_type, "USD")]]
					self.assertEqual(len(party_lines), 1)
					self.assertEqual(party_lines[0].party_type, party_type)
					self.assertEqual(party_lines[0].party, self.parties[(party_type, "USD")])
					self.assertEqual(party_lines[0].account_currency, "USD")
