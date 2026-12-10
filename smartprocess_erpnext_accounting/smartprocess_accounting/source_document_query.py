"""Permission-aware, read-only source document picker descriptions."""
from decimal import Decimal

import frappe

from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
    RECEIPT_DOCTYPE, PAIR_DOCTYPE,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_api import _party_title
from smartprocess_erpnext_accounting.smartprocess_accounting.v2_api import PARTY_DISPLAY_FIELDS

LABELS = {"Receipt": "دریافت از", "Payment": "پرداخت به", "Transfer": "انتقال به"}
CURRENCY_LABELS = {"IRR": "ریال", "USD": "دلار"}


def describe(doc, rows, title):
    side = "credit" if doc.operation_type == "Receipt" else "debit"
    parties = {}
    amounts = {}
    for row in rows:
        party = row.get(f"{side}_party")
        kind = row.get(f"{side}_party_type")
        account = row.get(f"{side}_account")
        key = (kind, party) if party else ("Account", account)
        if key[1] and key not in parties:
            parties[key] = title(*key)
        currency = row.get(f"{side}_account_currency")
        if currency:
            amounts[currency] = amounts.get(currency, Decimal(0)) + Decimal(str(row.get(f"{side}_amount") or 0))
    names = list(parties.values())
    label = names[0] if names else "—"
    if len(names) > 1:
        label += f" و {len(names)-1} طرف دیگر"
    def format_amount(amount):
        value = format(amount, ",f")
        return value.rstrip("0").rstrip(".") if "." in value else value
    totals = " / ".join(f"{format_amount(value)} {CURRENCY_LABELS.get(currency, currency)}" for currency, value in amounts.items())
    return f"{LABELS[doc.operation_type]} {label}" + (f" - {totals}" if totals else ""), names


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def source_document_query(doctype, txt, searchfield, start, page_len, filters):
    if doctype != RECEIPT_DOCTYPE:
        return []
    start, page_len = max(0, int(start)), min(100, max(1, int(page_len)))
    search = (txt or "").strip().casefold()
    numeric_search = search.replace(",", "").replace("٬", "")
    result = []
    offset = 0
    titles = {}
    def title(kind, name):
        if (kind, name) not in titles:
            titles[kind, name] = _party_title(kind, name) if kind in PARTY_DISPLAY_FIELDS else name
        return titles[kind, name]
    while len(result) < start + page_len:
        docs = frappe.get_list(RECEIPT_DOCTYPE,
            filters={"docstatus": 1, "operation_type": ["in", list(LABELS)]},
            fields=["name", "operation_type"], order_by="name asc",
            limit_start=offset, limit_page_length=100)
        if not docs:
            break
        # Only children of parents returned by the permission-aware get_list.
        pairs = frappe.get_all(PAIR_DOCTYPE, filters={"parent": ["in", [d.name for d in docs]],
            "parenttype": RECEIPT_DOCTYPE, "parentfield": "operational_pairs"},
            fields=["parent", "idx"] + [f"{side}_{field}" for side in ("debit", "credit")
                for field in ("party", "party_type", "account", "account_currency", "amount")],
            order_by="parent asc, idx asc", limit_page_length=0)
        grouped = {}
        for row in pairs:
            grouped.setdefault(row.parent, []).append(row)
        for doc in docs:
            description, names = describe(doc, grouped.get(doc.name, []), title)
            haystack = " ".join([doc.name, description, *names]).casefold()
            if not search or search in haystack or (numeric_search and numeric_search in haystack.replace(",", "")):
                result.append([doc.name, description])
        offset += len(docs)
        if len(docs) < 100:
            break
    return result[start:start + page_len]


@frappe.whitelist(methods=["POST"])
def get_operation_party_titles(document_name):
    doc = frappe.get_doc(RECEIPT_DOCTYPE, document_name)
    doc.check_permission("read")
    titles = {}
    for row, fields in [(doc, ("receipt_payer",))] + [
        (row, ("receipt_recipient", "debit_party", "credit_party")) for row in doc.operational_pairs
    ]:
        for field in fields:
            kind = row.get(field + "_type") if field.startswith("receipt_") else row.get(field.replace("_party", "_party_type"))
            name = row.get(field)
            if kind in PARTY_DISPLAY_FIELDS and name:
                entries = titles.setdefault(kind, {})
                if name not in entries:
                    entries[name] = _party_title(kind, name)
    return titles
