"""Isolated policy tests, no site or financial writes."""
import unittest
from unittest.mock import patch, Mock

import frappe
from smartprocess_erpnext_accounting.smartprocess_accounting import audit_trail as policy


class TestCancelledDeletionPolicy(unittest.TestCase):
	def setUp(self):
		self.doc = frappe._dict(doctype=policy.DOCTYPES[0], name="TEST-1", docstatus=2)
		self.settings = {"allow_cancelled_document_deletion": 1, "delete_linked_ledger_entries": 0}
		self.blockers = set()
		self.db = Mock()
		self.db.get_single_value.side_effect = lambda dt, field: self.settings.get(field, 0)
		self.db.exists.side_effect = lambda dt, filters: dt in self.blockers
		self.flags = frappe._dict()
		for attr, value in (("db", self.db), ("flags", self.flags), ("get_roles", lambda: ["Accounts Manager"]),
		                    ("has_permission", lambda *args, **kwargs: True)):
			p = patch.object(frappe, attr, value)
			p.start()
			self.addCleanup(p.stop)

	def test_opt_in_and_manager_and_native_permission(self):
		self.assertIsNone(policy.deletion_problem(self.doc))
		self.settings[policy.FLAG] = 0
		self.assertIsNotNone(policy.deletion_problem(self.doc))
		self.settings[policy.FLAG] = 1
		with patch.object(frappe, "get_roles", return_value=["Accounts User"]):
			self.assertIsNotNone(policy.deletion_problem(self.doc))
		with patch.object(frappe, "has_permission", return_value=False):
			self.assertIsNotNone(policy.deletion_problem(self.doc))

	def test_history_always_blocks(self):
		for table in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry", "SmartProcess Accounting Posting", policy.DOCTYPES[1]):
			self.blockers = {table}
			self.assertIsNotNone(policy.deletion_problem(self.doc), table)
		self.blockers = set()
		self.settings["delete_linked_ledger_entries"] = 1
		self.assertIsNotNone(policy.deletion_problem(self.doc))

	def test_direct_delete_blocked_even_when_eligible(self):
		with self.assertRaises(frappe.ValidationError):
			policy.keep_cancelled_history(self.doc)
		self.flags.sp_cancelled_delete = (self.doc.doctype, self.doc.name)
		policy.keep_cancelled_history(self.doc)
		self.doc.docstatus = 0
		self.flags.sp_cancelled_delete = None
		policy.keep_cancelled_history(self.doc)

	def test_amendment_and_settlement_block(self):
		for field in ("amended_from", "settlement_payment_entry", "source_receipt"):
			self.doc[field] = "OTHER"
			self.assertIsNotNone(policy.deletion_problem(self.doc))
			self.doc[field] = None

	def test_delete_uses_native_path_reason_and_archive(self):
		archive = Mock()
		self.db.get_value.return_value = "AUDIT-1"
		with (
			patch.object(policy, "_read_doc", return_value=self.doc),
			patch.object(frappe, "delete_doc") as delete,
			patch.object(frappe, "get_doc", return_value=archive),
			patch.object(frappe, "session", frappe._dict(user="manager")),
		):
			with self.assertRaises(frappe.ValidationError):
				policy.delete_cancelled(self.doc.doctype, self.doc.name, " ")
			delete.assert_not_called()
			self.assertEqual(policy.delete_cancelled(self.doc.doctype, self.doc.name, "reason <test>"), {"deleted": True})
			delete.assert_called_once_with(self.doc.doctype, self.doc.name, delete_permanently=False)
			archive.add_comment.assert_called_once_with("Comment", text="reason &lt;test&gt;")
			self.assertIsNone(self.flags.get("sp_cancelled_delete"))

	def test_name_allocation_skips_archived_number(self):
		self.doc.meta = frappe._dict(autoname="naming_series:")
		names = iter(["TEST-1", "TEST-2"])
		def assign(doc):
			doc.name = next(names)
		self.db.exists.side_effect = lambda dt, filters: filters["deleted_name"] == "TEST-1"
		with patch("frappe.model.naming.set_name_by_naming_series", side_effect=assign) as allocate:
			policy.reserve_deleted_name(self.doc)
		self.assertEqual(self.doc.name, "TEST-2")
		self.assertEqual(allocate.call_count, 2)
