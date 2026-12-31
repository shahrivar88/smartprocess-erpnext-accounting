"""Permission-aware, read-only source document picker descriptions."""
from decimal import Decimal

import frappe

from smartprocess_erpnext_accounting.smartprocess_accounting.party_titles import (
    party_title,
    party_titles,
    supported_party_type,
)
from smartprocess_erpnext_accounting.smartprocess_accounting.receipt_conversion_source import (
    RECEIPT_DOCTYPE, PAIR_DOCTYPE,
)

LABELS = {"Receipt": "دریافت از", "Payment": "پرداخت به", "Transfer": "تهاتر با"}
CURRENCY_LABELS = {"IRR": "ریال", "USD": "دلار"}
FLOW_OPERATIONS = ("Receipt", "Payment", "Transfer", "Netting")
LIST_LIMIT = 100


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


def _unresolved_parties(rows, titles):
    keys, seen = [], set()
    for row in rows:
        for side in ("credit", "debit"):
            kind = row.get(f"{side}_party_type")
            name = row.get(f"{side}_party")
            key = (kind, name)
            if kind and name and supported_party_type(kind) and key not in titles and key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


@frappe.whitelist(methods=["GET", "POST"])
@frappe.validate_and_sanitize_search_inputs
def source_document_query(doctype, txt, searchfield, start, page_len, filters):
    if doctype != RECEIPT_DOCTYPE:
        return []
    start, page_len = max(0, int(start)), min(500, max(1, int(page_len)))
    search = (txt or "").strip().casefold()
    numeric_search = search.replace(",", "").replace("٬", "")
    result = []
    matched = 0
    offset = 0
    titles = {}
    def title(kind, name):
        if (kind, name) not in titles:
            titles[kind, name] = party_title(kind, name) if supported_party_type(kind) else name
        return titles[kind, name]
    while len(result) < page_len:
        docs = frappe.get_list(RECEIPT_DOCTYPE,
            filters={"docstatus": 1, "operation_type": ["in", list(LABELS)], "settlement_payment_entry": ["is", "not set"]},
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
        pending = _unresolved_parties(
            [row for doc in docs for row in grouped.get(doc.name, [])], titles
        )
        if pending:
            resolved = party_titles(pending)
            for key in pending:
                titles[key] = resolved.get(key, key[1])
        for doc in docs:
            description, names = describe(doc, grouped.get(doc.name, []), title)
            haystack = " ".join([doc.name, description, *names]).casefold()
            if not search or search in haystack or (numeric_search and numeric_search in haystack.replace(",", "")):
                if matched >= start:
                    result.append([doc.name, description])
                matched += 1
        offset += len(docs)
        if len(docs) < 100:
            break
    return result[:page_len]


def _add_pair(pairs, seen, kind, name):
    if not (isinstance(kind, str) and isinstance(name, str)):
        return
    kind, name = kind.strip(), name.strip()
    if not kind or not name or not supported_party_type(kind):
        return
    key = (kind, name)
    if key not in seen:
        seen.add(key)
        pairs.append(key)


@frappe.whitelist(methods=["POST"])
def get_operation_party_titles(document_name):
    doc = frappe.get_doc(RECEIPT_DOCTYPE, document_name)
    doc.check_permission("read")
    pairs, seen = [], set()
    _add_pair(pairs, seen, doc.get("receipt_payer_type"), doc.get("receipt_payer"))
    for side in ("source", "target"):
        kind = doc.get(f"netting_{side}_party_type")
        name = doc.get(f"netting_{side}_party")
        _add_pair(pairs, seen, kind, name)
    for row in doc.operational_pairs:
        _add_pair(pairs, seen, row.get("receipt_recipient_type"), row.get("receipt_recipient"))
        for side in ("debit", "credit"):
            _add_pair(pairs, seen, row.get(f"{side}_party_type"), row.get(f"{side}_party"))
    resolved = party_titles(pairs)
    titles = {}
    for kind, name in pairs:
        titles.setdefault(kind, {})[name] = resolved.get((kind, name), name)
    return titles


def _list_candidates(doc, rows, field, *, header, side):
    """Stored types that belong to one display side; never guess from the ID."""
    value = doc.get(field)
    if not isinstance(value, str) or not value:
        return set()
    candidates = set()
    if header:
        if doc.get("receipt_payer") == value and supported_party_type(doc.get("receipt_payer_type")):
            candidates.add(doc.get("receipt_payer_type"))
        return candidates
    for row in rows:
        typed_value = row.get(f"{side}_party")
        typed_kind = row.get(f"{side}_party_type")
        if typed_value == value and supported_party_type(typed_kind):
            candidates.add(typed_kind)
        # Historical Receipt/Payment/Transfer rows store the row-side party in
        # receipt_recipient/receipt_recipient_type instead of debit_party or
        # credit_party. It is the row side of the flow form.
        if row.get("receipt_recipient") == value:
            recipient_kind = row.get("receipt_recipient_type")
            if supported_party_type(recipient_kind) and (
                not typed_value or typed_value == value
            ):
                candidates.add(recipient_kind)
    if not candidates and doc.get("operation_type") == "Netting":
        for side in ("source", "target"):
            if doc.get(f"netting_{side}_party") == value:
                kind = doc.get(f"netting_{side}_party_type")
                if supported_party_type(kind):
                    candidates.add(kind)
    return candidates


@frappe.whitelist(methods=["POST"])
def get_operation_list_party_titles(document_names):
    """Resolve list labels from the actual stored typed sides, not an untyped ID lookup."""
    names = frappe.parse_json(document_names)
    if not isinstance(names, list) or len(names) > LIST_LIMIT or any(not isinstance(n, str) for n in names):
        frappe.throw("Invalid document list.")
    if not names:
        return {}
    docs = frappe.get_list(RECEIPT_DOCTYPE, filters={"name": ["in", names]},
        fields=["name", "operation_type", "receipt_payer", "receipt_payer_type", "receipt_bank_account",
            "payer_party", "receiver_party", "netting_source_party", "netting_source_party_type",
            "netting_target_party", "netting_target_party_type"],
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
    wanted, seen = [], set()
    resolved_fields = {}
    for doc in docs:
        if not frappe.has_permission(RECEIPT_DOCTYPE, "read", doc=doc.name):
            continue
        operation = doc.get("operation_type")
        if operation not in FLOW_OPERATIONS:
            continue
        header_side = "credit" if operation == "Payment" else "debit"
        row_side = "debit" if operation == "Payment" else "credit"
        payer_side = header_side if operation == "Payment" else row_side
        receiver_side = row_side if operation == "Payment" else header_side
        payer_header = operation != "Netting" and payer_side == header_side
        receiver_header = operation != "Netting" and receiver_side == header_side
        rows = grouped.get(doc.name, [])
        for field, header, side in (
            ("payer_party", payer_header, payer_side),
            ("receiver_party", receiver_header, receiver_side),
        ):
            candidates = _list_candidates(doc, rows, field, header=header, side=side)
            if len(candidates) != 1:
                continue
            kind = next(iter(candidates))
            value = doc.get(field)
            key = (kind, value)
            resolved_fields[(doc.name, field)] = key
            if key not in seen:
                seen.add(key)
                wanted.append(key)
    resolved = party_titles(wanted)
    result = {}
    for (doc_name, field), key in resolved_fields.items():
        title = resolved.get(key)
        if title is not None:
            result.setdefault(doc_name, {})[field] = title
    return result
