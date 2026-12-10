"""The posting name must use one yearly counter, never Frappe's shared empty key."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import frappe
from smartprocess_erpnext_accounting.smartprocess_accounting import posting_series
from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_accounting_document.v2_test_support import AccountingFixtureTestCase

from smartprocess_erpnext_accounting.smartprocess_accounting.posting_series import (
	POSTING_DOCTYPE,
	parse_posting_name,
	plan_posting_series,
	sync_posting_series,
	sync_series_for_name,
)


class TestPostingSeriesPlanning(unittest.TestCase):
	def test_lagging_counter_is_raised_to_the_highest_real_number(self):
		plan = plan_posting_series(
			["SP-POST-2026-00019", "SP-POST-2026-00319"],
			{"SP-POST-2026-": 24, "": 900},
		)
		self.assertEqual(plan["2026"], 319)
		self.assertNotIn("", plan)

	def test_existing_counter_is_never_reduced(self):
		plan = plan_posting_series(["SP-POST-2026-00019"], {"SP-POST-2026-": 400})
		self.assertEqual(plan["2026"], 400)

	def test_years_have_independent_counters(self):
		plan = plan_posting_series(
			["SP-POST-2025-00007", "SP-POST-2026-00003"],
			{"SP-POST-2025-": 9},
		)
		self.assertEqual(plan, {"2025": 9, "2026": 3})

	def test_plan_is_idempotent(self):
		names = ["SP-POST-2026-00319", "SP-POST-2026-00024"]
		first = plan_posting_series(names, {"SP-POST-2026-": 24})
		second = plan_posting_series(names, {"SP-POST-2026-": 319})
		self.assertEqual(first, second)

	def test_non_posting_names_are_ignored(self):
		plan = plan_posting_series(["PSNAP-2026-00999", "SP-POST-2026-X", "SP-POST-2026-00002"])
		self.assertEqual(plan, {"2026": 2})

	def test_explicit_names_are_parsed_for_import_sync(self):
		self.assertEqual(parse_posting_name("SP-POST-2026-00319"), ("2026", 319))
		self.assertIsNone(parse_posting_name("PSNAP-2026-00319"))

	def test_import_preserves_an_explicit_name(self):
		doc = frappe.new_doc(POSTING_DOCTYPE)
		doc.name = "SP-POST-2099-00012"
		previous = frappe.flags.in_import
		frappe.flags.in_import = True
		try:
			doc.set_new_name()
		finally:
			frappe.flags.in_import = previous
		self.assertEqual(doc.name, "SP-POST-2099-00012")


class TestPostingSeriesDatabase(AccountingFixtureTestCase):
	def test_patch_repairs_a_lagging_year_and_is_repeatable(self):
		names = frappe.get_all("SmartProcess Accounting Posting", pluck="name", limit_page_length=0)
		if not names:
			self.skipTest("No Posting rows on this site.")
		plan = plan_posting_series(names)
		if not plan:
			self.skipTest("No standard SP-POST name on this site.")
		year, expected = max(plan.items(), key=lambda item: item[1])
		key = f"SP-POST-{year}-"
		frappe.db.sql(
			"insert into `tabSeries` (`name`, `current`) values (%s, 1) "
			"on duplicate key update `current` = 1",
			(key,),
		)
		first = sync_posting_series()
		self.assertGreaterEqual(first[year], expected)
		before = frappe.db.sql("select `current` from `tabSeries` where name=%s", (key,))[0][0]
		second = sync_posting_series()
		self.assertEqual(first[year], second[year])
		final = frappe.db.sql("select `current` from `tabSeries` where name=%s", (key,))[0][0]
		self.assertEqual(final, before)

	def test_explicit_import_name_advances_the_same_year_counter(self):
		sync_series_for_name("SP-POST-2099-00010")
		from frappe.model.naming import getseries

		self.assertEqual(getseries("SP-POST-2099-", 5), "00011")

	def test_controller_syncs_an_explicit_name_before_insert(self):
		# The import path sets the name before insert; before_insert must advance the
		# series counter before the document row is written, so a concurrent automatic
		# name can never allocate the same number.
		doc = frappe.new_doc(POSTING_DOCTYPE)
		doc.name = "SP-POST-2097-00021"
		doc.run_method("before_insert")
		from frappe.model.naming import getseries

		self.assertEqual(getseries("SP-POST-2097-", 5), "00022")

	def test_lock_is_released_after_naming_error_and_rollback(self):
		lock_name = "sp-post-series-2099"
		try:
			posting_series.next_posting_name("2099")
			self.assertEqual(frappe.db.sql("select is_free_lock(%s)", (lock_name,))[0][0], 1)
			with patch.object(posting_series, "make_autoname", side_effect=RuntimeError("naming failed")):
				with self.assertRaises(RuntimeError):
					posting_series.next_posting_name("2099")
			self.assertEqual(frappe.db.sql("select is_free_lock(%s)", (lock_name,))[0][0], 1)
			frappe.db.rollback()
			self.assertEqual(frappe.db.sql("select is_free_lock(%s)", (lock_name,))[0][0], 1)
		finally:
			frappe.db.rollback()

	def test_atomic_counter_update_does_not_decrease(self):
		sync_series_for_name("SP-POST-2099-00010")
		sync_series_for_name("SP-POST-2099-00005")
		value = frappe.db.sql("select `current` from `tabSeries` where name=%s", ("SP-POST-2099-",))[0][0]
		self.assertEqual(value, 10)
