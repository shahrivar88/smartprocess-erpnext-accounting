"""Server-side protection of accounting-critical Account master properties.

The guard runs before native Account validation, locks the affected Account
row(s) in the same order as posting hooks, and checks all historical ledger
sources (including cancelled and delinked rows) before allowing a change.
There is no user/role bypass and no automatic repair.
"""

from __future__ import annotations

from dataclasses import dataclass

import frappe
from frappe.utils import cint

from .locking import account_scope_history_names, lock_accounts
from .semantics import GL, PLE

ACCOUNT = "Account"
GUARDED_FIELDS = (
	"account_type",
	"account_currency",
	"company",
	"root_type",
	"report_type",
	"is_group",
	"parent_account",
	"account_category",
)
BEFORE_FIELDS = (
	"name",
	"company",
	"account_type",
	"account_currency",
	"root_type",
	"report_type",
	"is_group",
	"parent_account",
	"account_category",
	"lft",
	"rgt",
)
CHECKED_FLAG = "_sp_account_guard_checked"

MSG_TYPE = (
	"تغییر نوع حساب «{0}» از «{1}» به «{2}» مجاز نیست؛ این حساب سابقه حسابداری دارد ({3}). "
	"Account Type of {0} cannot be changed from {1} to {2} because it has accounting history ({3})."
)
MSG_CURRENCY = (
	"تغییر ارز حساب «{0}» از «{1}» به «{2}» مجاز نیست؛ این حساب سابقه حسابداری دارد ({3}). "
	"Account Currency of {0} cannot be changed from {1} to {2} because it has accounting history ({3})."
)
MSG_COMPANY = (
	"تغییر شرکت حساب «{0}» از «{1}» به «{2}» مجاز نیست. "
	"Company of Account {0} cannot be changed from {1} to {2}."
)
MSG_ROOT = (
	"تغییر نوع ریشه/گزارش حساب «{0}» از «{1}/{2}» به «{3}/{4}» مجاز نیست؛ این حساب یا زیرحساب‌های آن سابقه حسابداری دارند ({5}). "
	"Root/Report Type of {0} cannot be changed from {1}/{2} to {3}/{4} because the account or its descendants have accounting history ({5})."
)
MSG_GROUP = (
	"تبدیل نوع گروه/دفتر حساب «{0}» با سابقه حسابداری مجاز نیست ({1}). "
	"Changing Is Group of {0} is not allowed while it has accounting history ({1})."
)
MSG_CATEGORY = (
	"تغییر دسته حساب «{0}» با سابقه حسابداری مجاز نیست ({1}). "
	"Account Category of {0} cannot be changed while it has accounting history ({1})."
)
MSG_TRASH = (
	"حذف حساب «{0}» مجاز نیست؛ این حساب سابقه حسابداری دارد ({1}). "
	"Account {0} cannot be deleted because it has accounting history ({1})."
)
MSG_PARENT = (
	"انتقال حساب «{0}» به والد «{1}» نوع ریشه/گزارش آن را تغییر می‌دهد و با سابقه حسابداری مجاز نیست ({2}). "
	"Moving {0} under parent {1} would change its Root/Report Type and is not allowed with accounting history ({2})."
)


@dataclass(frozen=True)
class HistoryScope:
	company: str
	name: str | None = None
	lft: int | None = None
	rgt: int | None = None


def guard_account_before_validate(doc, method=None):
	_check_account_change(doc)


def guard_account_validate(doc, method=None):
	_check_account_change(doc)


def guard_account_trash(doc, method=None):
	if not doc.get("name") or not frappe.db.exists(ACCOUNT, doc.name):
		return
	lock_accounts([doc.name])
	before = _load_before(doc.name, lock=True)
	if not before:
		return
	sources = _history_sources(_self_scope(before), lock=True)
	if sources:
		frappe.throw(_message(MSG_TRASH).format(doc.name, ", ".join(sources)), frappe.ValidationError)


def _check_account_change(doc):
	if getattr(doc.flags, CHECKED_FLAG, False):
		return
	account_name = doc.get("name")
	if not account_name or doc.get("__islocal") or not frappe.db.exists(ACCOUNT, account_name):
		setattr(doc.flags, CHECKED_FLAG, True)
		return
	before = _load_before(account_name, lock=False)
	if not before:
		setattr(doc.flags, CHECKED_FLAG, True)
		return
	if not _has_potential_change(doc, before):
		setattr(doc.flags, CHECKED_FLAG, True)
		return
	if str(doc.get("company") or "") != str(before.company or ""):
		frappe.throw(
			_message(MSG_COMPANY).format(account_name, before.company or "", doc.get("company") or ""),
			frappe.ValidationError,
		)
	scope = _scope_for(before, doc)
	_lock_scope(scope, before, doc)
	before = _load_before(account_name, lock=True) or before
	_validate_after_lock(doc, before, scope)
	setattr(doc.flags, CHECKED_FLAG, True)


def _has_potential_change(doc, before) -> bool:
	if str(doc.get("company") or "") != str(before.company or ""):
		return True
	for fieldname in ("account_type", "root_type", "report_type", "is_group", "account_category"):
		if _norm(doc.get(fieldname)) != _norm(before.get(fieldname)):
			return True
	if _effective_currency(doc) != _effective_currency(before):
		return True
	if _norm(doc.get("parent_account")) != _norm(before.get("parent_account")):
		return _parent_changes_classification(doc, before)
	return False


def _validate_after_lock(doc, before, scope: HistoryScope):
	account_name = before.name
	if str(doc.get("company") or "") != str(before.company or ""):
		frappe.throw(
			_message(MSG_COMPANY).format(account_name, before.company or "", doc.get("company") or ""),
			frappe.ValidationError,
		)
	new_type = _norm(doc.get("account_type"))
	old_type = _norm(before.get("account_type"))
	if new_type != old_type:
		_reject_if_history(
			scope,
			MSG_TYPE.format(account_name, old_type or "—", new_type or "—", "{0}"),
		)
	old_currency, new_currency = _effective_currency(before), _effective_currency(doc)
	if old_currency != new_currency:
		_reject_if_history(
			scope,
			MSG_CURRENCY.format(account_name, old_currency or "—", new_currency or "—", "{0}"),
		)
	if _parent_changes_classification(doc, before):
		_reject_if_history(scope, MSG_PARENT.format(account_name, doc.get("parent_account"), "{0}"))
		new_root, new_report = _prospective_classification(doc)
		old_root, old_report = before.get("root_type"), before.get("report_type")
		if (new_root, new_report) != (old_root, old_report):
			_reject_if_history(
				scope,
				MSG_ROOT.format(account_name, old_root or "—", old_report or "—", new_root or "—", new_report or "—", "{0}"),
			)
	else:
		new_root, new_report = _prospective_classification(doc)
		old_root, old_report = before.get("root_type"), before.get("report_type")
		if (new_root, new_report) != (old_root, old_report):
			_reject_if_history(
				scope,
				MSG_ROOT.format(account_name, old_root or "—", old_report or "—", new_root or "—", new_report or "—", "{0}"),
			)
	if cint(doc.get("is_group")) != cint(before.get("is_group")):
		_reject_if_history(scope, MSG_GROUP.format(account_name, "{0}"))
	if _norm(doc.get("account_category")) != _norm(before.get("account_category")):
		_reject_if_history(scope, MSG_CATEGORY.format(account_name, "{0}"))


def _reject_if_history(scope: HistoryScope, template: str):
	sources = _history_sources(scope, lock=True)
	if sources:
		frappe.throw(_message(template).format(", ".join(sources)), frappe.ValidationError)


def _scope_for(before, doc) -> HistoryScope:
	group = bool(cint(before.get("is_group")) or cint(doc.get("is_group")))
	if group and before.get("lft") is not None and before.get("rgt") is not None:
		return HistoryScope(
			company=before.company,
			lft=int(before.lft),
			rgt=int(before.rgt),
		)
	return _self_scope(before)


def _self_scope(before) -> HistoryScope:
	return HistoryScope(company=before.company, name=before.name)


def _lock_scope(scope: HistoryScope, before, doc) -> None:
	names = set()
	if scope.name:
		names.add(scope.name)
	else:
		names.update(account_scope_history_names(scope.company, scope.lft, scope.rgt))
	names.add(before.name)
	new_parent = doc.get("parent_account")
	if new_parent and new_parent != before.get("parent_account"):
		names.add(new_parent)
	lock_accounts(names)


def _parent_changes_classification(doc, before) -> bool:
	old_parent = _norm(before.get("parent_account"))
	new_parent = _norm(doc.get("parent_account"))
	if old_parent == new_parent:
		return False
	old_class = (before.get("root_type"), before.get("report_type"))
	new_class = _prospective_classification(doc)
	return old_class != new_class


def _prospective_classification(doc):
	root_type = _norm(doc.get("root_type"))
	report_type = _norm(doc.get("report_type"))
	parent = _norm(doc.get("parent_account"))
	if parent:
		parent_row = frappe.db.get_value(
			ACCOUNT, parent, ["root_type", "report_type", "company"], as_dict=True
		)
		if parent_row and parent_row.company == doc.get("company"):
			root_type = _norm(parent_row.root_type) or root_type
			report_type = _norm(parent_row.report_type) or report_type
	return root_type, report_type


def _effective_currency(values) -> str:
	currency = _norm(values.get("account_currency"))
	if currency:
		return currency
	company = values.get("company")
	return _norm(frappe.get_cached_value("Company", company, "default_currency")) if company else ""


def _load_before(name: str, *, lock: bool):
	fields = ", ".join(f"`{field}`" for field in BEFORE_FIELDS)
	query = f"select {fields} from `tabAccount` where name = %s"
	if lock:
		query += " for update"
	rows = frappe.db.sql(query, (name,), as_dict=True)
	return rows[0] if rows else None


def _history_sources(scope: HistoryScope, *, lock: bool) -> list[str]:
	where, params = _scope_where(scope, "a")
	lock_sql = " for update" if lock else ""
	sources = []
	checks = (
		(
			"GL Entry",
			f"select 1 from `tabGL Entry` g join `tabAccount` a on a.name = g.account where {where} limit 1",
		),
		(
			"Payment Ledger Entry",
			f"select 1 from `tab{PLE}` ple join `tabAccount` a on a.name = ple.account where {where} limit 1",
		),
		(
			"Advance Payment Ledger Entry",
			"select 1 from `tabAdvance Payment Ledger Entry` ap "
			"join `tabGL Entry` g on g.voucher_type = ap.voucher_type and g.voucher_no = ap.voucher_no "
			f"join `tabAccount` a on a.name = g.account where {where} limit 1",
		),
		(
			"submitted Sales Invoice",
			"select 1 from `tabSales Invoice` d join `tabAccount` a on a.name = d.debit_to "
			f"where {where} and d.docstatus in (1, 2) limit 1",
		),
		(
			"submitted Purchase Invoice",
			"select 1 from `tabPurchase Invoice` d join `tabAccount` a on a.name = d.credit_to "
			f"where {where} and d.docstatus in (1, 2) limit 1",
		),
		(
			"submitted Payment Entry",
			"select 1 from `tabPayment Entry` d join `tabAccount` a "
			"on (a.name = d.paid_from or a.name = d.paid_to) "
			f"where {where} and d.docstatus in (1, 2) limit 1",
		),
		(
			"submitted Journal Entry",
			"select 1 from `tabJournal Entry Account` c "
			"join `tabJournal Entry` p on p.name = c.parent and c.parenttype = 'Journal Entry' "
			"join `tabAccount` a on a.name = c.account "
			f"where {where} and p.docstatus in (1, 2) limit 1",
		),
		(
			"submitted SmartProcess Accounting Document",
			"select 1 from `tabSmartProcess Accounting Pair` c "
			"join `tabSmartProcess Accounting Document` p on p.name = c.parent "
			"and c.parenttype = 'SmartProcess Accounting Document' "
			"join `tabAccount` a on (a.name = c.debit_account or a.name = c.credit_account) "
			f"where {where} and p.docstatus in (1, 2) limit 1",
		),
		(
			"submitted SmartProcess Receipt Conversion",
			"select 1 from `tabSmartProcess Receipt Conversion Leg` c "
			"join `tabSmartProcess Receipt Conversion` p on p.name = c.parent "
			"and c.parenttype = 'SmartProcess Receipt Conversion' "
			"join `tabAccount` a on (a.name = c.source_account or a.name = c.target_account) "
			f"where {where} and p.docstatus in (1, 2) limit 1",
		),
	)
	for label, sql in checks:
		if frappe.db.sql(sql + lock_sql, params):
			sources.append(label)
	return sources


def _scope_where(scope: HistoryScope, alias: str):
	if scope.name:
		return f"{alias}.name = %s", (scope.name,)
	if scope.lft is not None and scope.rgt is not None:
		return (
			f"{alias}.company = %s and {alias}.lft >= %s and {alias}.rgt <= %s",
			(scope.company, scope.lft, scope.rgt),
		)
	return f"{alias}.company = %s and {alias}.name = %s", (scope.company, "")


def _norm(value) -> str:
	return str(value or "").strip()


def _message(template: str) -> str:
	return template
