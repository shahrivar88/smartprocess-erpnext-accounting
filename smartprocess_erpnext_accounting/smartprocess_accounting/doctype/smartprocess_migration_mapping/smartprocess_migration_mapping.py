"""Controller for the append-only migration source registry."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

from smartprocess_erpnext_accounting.smartprocess_accounting.migration_registry import (
	DOCTYPE,
	validate_mapping_document,
)


class SmartProcessMigrationMapping(Document):
	def validate(self):
		validate_mapping_document(self)

	def on_trash(self):
		frappe.throw(
			_(
				"رکوردهای نگاشت مهاجرت سوابق حسابرسی دائمی هستند و حذف نمی‌شوند. "
				"Migration mappings are permanent audit records and cannot be deleted."
			)
		)


def on_doctype_update():
	frappe.db.add_unique(
		DOCTYPE,
		["idempotency_key"],
		constraint_name="unique_sp_migration_idempotency",
	)
