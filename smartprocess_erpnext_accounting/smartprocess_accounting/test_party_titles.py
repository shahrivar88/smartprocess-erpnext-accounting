"""Party title resolution: stored types, permissions, batching and list safety."""

from __future__ import annotations

import json
from unittest.mock import patch

import frappe

from smartprocess_erpnext_accounting.smartprocess_accounting import party_titles as titles
from smartprocess_erpnext_accounting.smartprocess_accounting.source_document_query import (
	_list_candidates,
	get_operation_list_party_titles,
)

from .integrity.test_integrity_support import IntegrityTestCase


class TestPartyTitles(IntegrityTestCase):
	def test_supported_types_resolve_batched_titles_and_keep_ids(self):
		account = self.new_account("Title Receivable", "Receivable")
		payable = self.new_account("Title Payable", "Payable", root_type="Liability")
		customer = self.new_customer(account, label="Customer Title")
		supplier = self.new_supplier(payable, label="Supplier Title")
		customer_title = customer + " Display"
		supplier_title = supplier + " Display"
		frappe.db.set_value("Customer", customer, "customer_name", customer_title)
		frappe.db.set_value("Supplier", supplier, "supplier_name", supplier_title)
		employee = frappe.db.get_value("Employee", {"name": ["!=", ""]}, "name")
		pairs = [("Customer", customer), ("Supplier", supplier)]
		if employee:
			pairs.append(("Employee", employee))
		with patch.object(titles.frappe, "get_list", wraps=frappe.get_list) as get_list:
			resolved = titles.party_titles(pairs)
		by_type = {}
		for call in get_list.call_args_list:
			by_type[call.args[0] if call.args else call.kwargs["doctype"]] = by_type.get(
				call.args[0] if call.args else call.kwargs["doctype"], 0
			) + 1
		self.assertEqual(by_type.get("Customer"), 1)
		self.assertEqual(by_type.get("Supplier"), 1)
		self.assertEqual(resolved[("Customer", customer)], customer_title)
		self.assertEqual(resolved[("Supplier", supplier)], supplier_title)
		if employee:
			self.assertEqual(resolved[("Employee", employee)], frappe.db.get_value("Employee", employee, "employee_name"))
		self.assertEqual(titles.party_title("Customer", customer), customer_title)
		self.assertEqual(titles.party_title("Customer", "MISSING"), "MISSING")

	def test_permission_hides_titles_and_falls_back_to_id(self):
		account = self.new_account("Private Receivable", "Receivable")
		customer = self.new_customer(account, label="Private")
		user = self.create_user([])
		frappe.set_user(user)
		try:
			self.assertEqual(titles.party_titles([("Customer", customer)]), {})
			self.assertEqual(titles.party_title("Customer", customer), customer)
		finally:
			frappe.set_user("Administrator")

	def test_list_candidates_use_stored_type_and_never_guess(self):
		self.assertEqual(titles.supported_party_type("Customer"), True)
		self.assertEqual(titles.supported_party_type("No Such Party Type"), False)
		doc = {"receipt_payer": "CU-1", "receipt_payer_type": "Customer", "receiver_party": "CU-1"}
		header = _list_candidates(doc, [], "receiver_party", header=True, side="debit")
		self.assertEqual(header, {"Customer"})
		bank = {"receipt_payer": None, "receipt_payer_type": None}
		self.assertEqual(_list_candidates(bank, [], "receiver_party", header=True, side="debit"), set())
		rows = [{
			"credit_party": "CU-1",
			"credit_party_type": "Customer",
			"receipt_recipient": "CU-1",
			"receipt_recipient_type": "Customer",
		}]
		self.assertEqual(_list_candidates({"payer_party": "CU-1"}, rows, "payer_party", header=False, side="credit"), {"Customer"})
		legacy = [{"credit_party": "OLD-1", "credit_party_type": None, "receipt_recipient": "OLD-1", "receipt_recipient_type": "Customer"}]
		self.assertEqual(_list_candidates({"payer_party": "OLD-1"}, legacy, "payer_party", header=False, side="credit"), {"Customer"})
		ambig = [{
			"credit_party": "SAME",
			"credit_party_type": "Customer",
			"receipt_recipient": "SAME",
			"receipt_recipient_type": "Supplier",
		}]
		self.assertEqual(_list_candidates({"payer_party": "SAME"}, ambig, "payer_party", header=False, side="credit"), {"Customer", "Supplier"})
		untyped = [{"credit_party": "CU-1", "credit_party_type": None}]
		self.assertEqual(_list_candidates({"payer_party": "CU-1"}, untyped, "payer_party", header=False, side="credit"), set())

	def test_server_still_rejects_more_than_100_names(self):
		with self.assertRaises(frappe.ValidationError):
			get_operation_list_party_titles(json.dumps([f"D-{i}" for i in range(101)]))
