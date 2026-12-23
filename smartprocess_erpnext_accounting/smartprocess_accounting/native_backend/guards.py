"""Protect linked native vouchers from independent lifecycle changes."""

from __future__ import annotations

from collections import OrderedDict

import frappe
from frappe import _

from .links import LINK_DOCTYPE, PAYMENT_ENTRY_DOCTYPE

CANCEL_FLAG = "smartprocess_cancel_source"
SOURCE_DOCTYPE = "SmartProcess Accounting Document"


def guard_native_cancel(doc, method=None):
	sources = linked_sources(doc.doctype, doc.name)
	if not sources:
		return
	allowed = getattr(doc.flags, CANCEL_FLAG, None)
	if isinstance(allowed, (list, tuple)) and tuple(allowed) in {
		(source["source_doctype"], source["source_name"]) for source in sources
	}:
		return
	frappe.throw(
		_(
			"{0} {1} is linked to SmartProcess document {2}. Cancel the SmartProcess document instead."
		).format(doc.doctype, doc.name, _source_label(sources[0])),
		frappe.ValidationError,
	)


def guard_native_update(doc, method=None):
	sources = linked_sources(doc.doctype, doc.name)
	if not sources:
		return
	# ERPNext Payment Reconciliation updates native references under this core flag.
	if getattr(doc.flags, "ignore_reposting_on_reconciliation", False):
		return
	frappe.throw(
		_(
			"{0} {1} is linked to SmartProcess document {2} and cannot be modified independently."
		).format(doc.doctype, doc.name, _source_label(sources[0])),
		frappe.ValidationError,
	)


def guard_native_trash(doc, method=None):
	sources = linked_sources(doc.doctype, doc.name)
	if not sources:
		return
	frappe.throw(
		_(
			"{0} {1} is linked to SmartProcess document {2} and is a permanent accounting audit record."
		).format(doc.doctype, doc.name, _source_label(sources[0])),
		frappe.ValidationError,
	)


def guard_native_amend(doc, method=None):
	amended_from = doc.get("amended_from")
	if not amended_from:
		return
	sources = linked_sources(doc.doctype, amended_from)
	if not sources:
		return
	frappe.throw(
		_(
			"{0} {1} is linked to SmartProcess document {2}. Amend the SmartProcess document instead."
		).format(doc.doctype, amended_from, _source_label(sources[0])),
		frappe.ValidationError,
	)


def linked_sources(native_doctype: str, native_name: str) -> list[dict]:
	if not native_doctype or not native_name:
		return []
	ordered = OrderedDict()
	for row in frappe.get_all(
		LINK_DOCTYPE,
		filters={"native_doctype": native_doctype, "native_name": native_name},
		fields=["source_doctype", "source_name"],
		limit_page_length=0,
	):
		ordered[(row.source_doctype, row.source_name)] = None
	if native_doctype == PAYMENT_ENTRY_DOCTYPE:
		for name in frappe.get_all(
			SOURCE_DOCTYPE,
			filters={"settlement_payment_entry": native_name},
			pluck="name",
			limit_page_length=0,
		):
			ordered.setdefault((SOURCE_DOCTYPE, name), None)
	return [
		{"source_doctype": source_doctype, "source_name": source_name}
		for source_doctype, source_name in ordered
	]


def _source_label(source: dict) -> str:
	return f"{source['source_doctype']}/{source['source_name']}"
