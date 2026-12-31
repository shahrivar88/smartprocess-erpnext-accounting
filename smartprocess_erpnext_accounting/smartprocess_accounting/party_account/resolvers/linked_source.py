# Copyright (c) 2026, Smart Process and contributors
# For license information, please see license.txt

"""Native JE/PE drill-down: follow persisted SmartProcess Native Posting Link
records to the original business document. Returns None when no reliable unique
link exists so the caller can show the actual native posting document."""

from ..labels import ACCOUNTING_DOCUMENT, RECEIPT_CONVERSION
from ..native_sources import resolve_native_sources


def resolve_linked_source(gl, context):
	source = resolve_native_sources(gl.voucher_type, [gl], context)[0]
	if not source:
		return None
	if source["doctype"] == ACCOUNTING_DOCUMENT:
		from .accounting_posting import resolve_linked_accounting_document

		return resolve_linked_accounting_document(gl, context, source)
	if source["doctype"] == RECEIPT_CONVERSION:
		from .receipt_conversion import resolve_linked_receipt_conversion

		return resolve_linked_receipt_conversion(gl, context, source)
	return None
