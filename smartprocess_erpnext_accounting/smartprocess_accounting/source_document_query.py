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
SOURCE_QUERY_PATH = "smartprocess_erpnext_accounting.smartprocess_accounting.source_document_query.source_document_query"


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


@frappe.whitelist(methods=["GET", "POST"])
@frappe.validate_and_sanitize_search_inputs
def source_document_query(doctype, txt, searchfield, start, page_len, filters):
    if doctype != RECEIPT_DOCTYPE:
        return []
    start, page_len = max(0, int(start)), min(25000, max(1, int(page_len)))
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
            fields=["name", "operation_type"], order_by="name desc",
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


@frappe.whitelist(methods=["GET", "POST"])
def search_link_override(
    doctype: str,
    txt: str,
    query: str | None = None,
    filters: str | dict | list | None = None,
    page_length: int = 10,
    searchfield: str | None = None,
    reference_doctype: str | None = None,
    ignore_user_permissions: bool = False,
    *,
    link_fieldname: str | None = None,
    start: int = 0,
    include_image: bool = False,
    keep_order: bool = False,
):
    if (
        reference_doctype == "SmartProcess Receipt Conversion"
        and link_fieldname == "source_receipt"
        and doctype == RECEIPT_DOCTYPE
        and query == SOURCE_QUERY_PATH
    ):
        from frappe.desk.search import build_for_autosuggest
        rows = source_document_query(
            doctype=doctype,
            txt=txt or "",
            searchfield=searchfield or "name",
            start=start,
            page_len=page_length,
            filters=filters,
        )
        results = build_for_autosuggest(rows, doctype=doctype)
        if include_image:
            from frappe.desk.search import add_images
            add_images(results, doctype)
        return results
    from frappe.desk.search import search_link
    return search_link(
        doctype=doctype,
        txt=txt,
        query=query,
        filters=filters,
        page_length=page_length,
        searchfield=searchfield,
        reference_doctype=reference_doctype,
        ignore_user_permissions=ignore_user_permissions,
        link_fieldname=link_fieldname,
        start=start,
        include_image=include_image,
        keep_order=keep_order,
    )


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


@frappe.whitelist(methods=["POST"])
def get_operation_list_party_titles(document_names):
    """Resolve list labels from the actual typed sides, not an untyped ID lookup."""
    names = frappe.parse_json(document_names)
    if not isinstance(names, list) or len(names) > 100 or any(not isinstance(n, str) for n in names):
        frappe.throw("Invalid document list.")
    if not names:
        return {}
    docs = frappe.get_list(RECEIPT_DOCTYPE, filters={"name": ["in", names]},
        fields=["name", "operation_type", "receipt_payer", "receipt_payer_type", "payer_party", "receiver_party"],
        limit_page_length=len(names))
    if not docs:
        return {}
    pairs = frappe.get_all(PAIR_DOCTYPE, filters={"parent": ["in", [d.name for d in docs]],
        "parenttype": RECEIPT_DOCTYPE, "parentfield": "operational_pairs"},
        fields=["parent", "receipt_recipient", "receipt_recipient_type", "debit_party", "debit_party_type",
            "credit_party", "credit_party_type"], limit_page_length=0)
    grouped = {}
    for row in pairs:
        grouped.setdefault(row.parent, []).append(row)
    cache = {}
    result = {}
    for doc in docs:
        if not frappe.has_permission(RECEIPT_DOCTYPE, "read", doc=doc.name):
            continue
        labels = {}
        for field, side in (("payer_party", "credit"), ("receiver_party", "debit")):
            value = doc.get(field)
            if not value:
                continue
            candidates = set()
            header_side = "credit" if doc.operation_type == "Payment" else "debit"
            if side == header_side and doc.receipt_payer == value and doc.receipt_payer_type in PARTY_DISPLAY_FIELDS:
                candidates.add(doc.receipt_payer_type)
            for row in grouped.get(doc.name, []):
                if row.get(side + "_party") == value and row.get(side + "_party_type") in PARTY_DISPLAY_FIELDS:
                    candidates.add(row.get(side + "_party_type"))
                if side != header_side and not row.get(side + "_party") and row.receipt_recipient == value and row.receipt_recipient_type in PARTY_DISPLAY_FIELDS:
                    candidates.add(row.receipt_recipient_type)
            if len(candidates) != 1:
                continue
            kind = candidates.pop()
            key = (kind, value)
            if key not in cache:
                cache[key] = _party_title(kind, value)
            labels[field] = cache[key]
        result[doc.name] = labels
    return result
