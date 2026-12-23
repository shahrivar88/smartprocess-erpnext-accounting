"""Deterministic Account row locks shared by guards and posting hooks.

Account changes and ledger postings acquire the same Account rows in sorted name
order. This prevents an account change from racing a concurrent posting on the
same ledger account, while keeping a deadlock-free global lock order.
"""

from __future__ import annotations

import frappe

SETTINGS = "SmartProcess Accounting Settings"
LOCKED_FIELDS = (
	"account_type",
	"account_currency",
	"company",
	"root_type",
	"report_type",
	"is_group",
	"disabled",
	"parent_account",
)


def lock_accounts(account_names) -> list[str]:
	names = sorted({str(name) for name in account_names if name})
	for name in names:
		frappe.db.get_value("Account", name, "name", for_update=True)
	return names


def lock_accounts_for_posting(account_names) -> list[str]:
	"""Lock accounts and reject a posting that started before a concurrent master change.

	MariaDB REPEATABLE-READ keeps the posting transaction's older snapshot for
	plain reads even after it waits for the Account row lock. If the locked
	master differs from that snapshot, the posting is aborted atomically instead
	of writing ledger rows under stale Account semantics.
	"""
	names = sorted({str(name) for name in account_names if name})
	fields = ", ".join(f"`{field}`" for field in LOCKED_FIELDS)
	for name in names:
		before = frappe.db.sql(
			f"select {fields} from `tabAccount` where name = %s",
			(name,),
			as_dict=True,
		)
		try:
			locked = frappe.db.sql(
				f"select {fields} from `tabAccount` where name = %s for update",
				(name,),
				as_dict=True,
			)
		except Exception as error:
			# MariaDB can raise error 1020 instead of returning the new row when
			# the locked row changed after this transaction's snapshot. Both
			# cases mean the posting raced a concurrent master update.
			if "1020" in str(error) or "Record has changed since last read" in str(error):
				_raise_concurrent_change(name)
			raise
		if not locked:
			continue
		if before and any(
			str(before[0].get(field) or "") != str(locked[0].get(field) or "")
			for field in LOCKED_FIELDS
		):
			_raise_concurrent_change(name)
	return names


def _raise_concurrent_change(name: str) -> None:
	frappe.throw(
		f"حساب «{name}» هم‌زمان با ثبت سند تغییر کرده است؛ سند را دوباره باز کنید و ثبت کنید. "
		f"Account {name} changed concurrently with the ledger posting; reopen the document and retry.",
		frappe.ValidationError,
	)


def accounts_for_document(doc) -> set[str]:
	doctype = doc.get("doctype") or getattr(doc, "doctype", None)
	found: set[str] = set()
	if doctype == "Payment Entry":
		_add(found, doc.get("paid_from"), doc.get("paid_to"))
		_add_child(found, doc.get("taxes"), ("account_head",))
		_add_child(found, doc.get("deductions"), ("account",))
	elif doctype == "Journal Entry":
		_add_child(found, doc.get("accounts"), ("account",))
	elif doctype == "Sales Invoice":
		_add(found, doc.get("debit_to"), doc.get("write_off_account"))
		_add_child(found, doc.get("items"), ("income_account", "expense_account"))
		_add_child(found, doc.get("taxes"), ("account_head",))
	elif doctype == "Purchase Invoice":
		_add(found, doc.get("credit_to"), doc.get("write_off_account"))
		_add_child(found, doc.get("items"), ("expense_account", "asset_account"))
		_add_child(found, doc.get("taxes"), ("account_head",))
	elif doctype == "SmartProcess Accounting Document":
		_add_child(
			found,
			doc.get("operational_pairs"),
			("debit_account", "credit_account"),
		)
		if any(_row_value(row, "payment_fee") for row in (doc.get("operational_pairs") or [])):
			fee_account = frappe.db.get_single_value(SETTINGS, "payment_fee_account")
			_add(found, fee_account)
	elif doctype == "SmartProcess Receipt Conversion":
		_add(found, doc.get("source_account"), doc.get("target_account"))
		for table in ("legs", "payer_rows", "receiver_rows", "balance_targets"):
			_add_child(found, doc.get(table), ("source_account", "target_account"))
	elif doctype == "Unreconcile Payment":
		_add_child(found, doc.get("allocations"), ("account",))
	elif doctype == "Payment Reconciliation":
		_add(found, doc.get("receivable_payable_account"))
	return found


def lock_document_accounts(doc) -> list[str]:
	return lock_accounts_for_posting(accounts_for_document(doc))


def _add(target: set[str], *values) -> None:
	for value in values:
		if isinstance(value, str) and value.strip():
			target.add(value.strip())


def _add_child(target: set[str], rows, fields) -> None:
	for row in rows or []:
		for fieldname in fields:
			value = _row_value(row, fieldname)
			if isinstance(value, str) and value.strip():
				target.add(value.strip())


def _row_value(row, fieldname):
	if isinstance(row, dict):
		return row.get(fieldname)
	return getattr(row, fieldname, None)


def account_scope_history_names(company: str, lft: int, rgt: int) -> list[str]:
	"""Names of a nested-set Account subtree in deterministic order."""
	if lft is None or rgt is None:
		return []
	rows = frappe.db.sql(
		"select name from `tabAccount` where company = %s and lft >= %s and rgt <= %s order by name",
		(company, lft, rgt),
		as_list=True,
	)
	return [row[0] for row in rows]
