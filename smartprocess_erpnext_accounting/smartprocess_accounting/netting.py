"""Build the single canonical posting pair for an open-account netting document."""

from __future__ import annotations

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

from .decimal_utils import decimal_text, to_decimal
from .netting_rules import OFFSET_BALANCE, TRANSFER_BALANCE, capacity, source_debit
from .party_account.access import ACCOUNT_LEDGER, GL, GLScope
from .posting import _account_currency_precision, _company_currency_precision, _round_company_amount
from .v2_validation import (
	get_company_currency,
	validate_account,
	validate_party,
	validate_party_ledger_currency,
)

NETTING = "Netting"
DOCTYPE = "SmartProcess Accounting Document"
SIDES = ("source", "target")


def _account(company, currency, account_name, party_type, party):
	account = validate_account(account_name, company)
	if account.account_currency != currency:
		frappe.throw(_("ارز معین‌های مبدأ و مقصد باید با ارز سند یکسان باشد."))
	if party_type == ACCOUNT_LEDGER:
		if party or account.root_type not in ("Asset", "Liability", "Equity") or account.account_type in (
			"Bank", "Cash", "Receivable", "Payable", "Stock"
		):
			frappe.throw(_("برای حساب بدون طرف، یک حساب ترازنامه‌ای مجاز انتخاب کنید."))
	else:
		if not party_type or not party:
			frappe.throw(_("نوع و نام طرف حساب الزامی است."))
		validate_party(party_type, party, account.account_type)
		validate_party_ledger_currency(party_type, party, company, currency)
	return account


def _balance(company, date, account, party_type, party, *, lock=False):
	if not frappe.has_permission("GL Entry", "read") or not frappe.has_permission("GL Entry", "report"):
		frappe.throw(_("اجازه مشاهده دفتر کل را ندارید."), frappe.PermissionError)
	scope = GLScope(company, party_type, party=party, account=account.name)
	if party_type == ACCOUNT_LEDGER:
		# An account-only transfer moves only the unattributed portion.
		extra = f" and ifnull({GL}.party, '') = '' and ifnull({GL}.party_type, '') = ''"
	else:
		extra = ""
	rows = scope.query(
		f"""coalesce(sum({GL}.debit_in_account_currency - {GL}.credit_in_account_currency), 0) as balance,
		coalesce(sum({GL}.debit - {GL}.credit), 0) as base_balance,
		count(*) as visible_rows,
		coalesce(sum(case when {GL}.account_currency = %(currency)s then 0 else 1 end), 0) as other_currency""",
		extra=f"{extra} and {GL}.docstatus = 1 and {GL}.posting_date <= %(date)s",
		tail="for update" if lock else "",
		date=date,
		currency=account.account_currency,
	)
	row = rows[0]
	# A restricted subset is suitable for browsing, but cannot drive a posting.
	all_rows = frappe.db.sql(
		f"""select count(*) from {GL} where company = %(company)s and account = %(account)s
		and posting_date <= %(date)s and docstatus = 1 and is_cancelled = 0
		and ifnull(party_type, '') = %(party_type)s and ifnull(party, '') = %(party)s
		{"for update" if lock else ""}""",
		{
			"company": company, "account": account.name, "date": date,
			"party_type": "" if party_type == ACCOUNT_LEDGER else party_type, "party": party or "",
		},
	)[0][0]
	if all_rows != row.visible_rows:
		frappe.throw(_("برای محاسبه مانده باید اجازه مشاهده همه گردش این معین را داشته باشید."), frappe.PermissionError)
	if row.other_currency:
		frappe.throw(_("در گردش این معین ردیف با ارز متفاوت وجود دارد. ابتدا مغایرت ارز را بررسی کنید."))
	return {
		"amount": decimal_text(Decimal(str(row.balance))),
		"base": decimal_text(Decimal(str(row.base_balance))),
	}


@frappe.whitelist(methods=["POST"])
def preview_balances(company: str, posting_date: str, currency: str, sides) -> dict:
	if not (frappe.has_permission(DOCTYPE, "create") or frappe.has_permission(DOCTYPE, "write")):
		frappe.throw(_("اجازه ویرایش سند حسابداری هوشمند را ندارید."), frappe.PermissionError)
	base_currency = get_company_currency(company)
	sides = frappe.parse_json(sides)
	result = {"company_currency": base_currency}
	for side in SIDES:
		details = sides.get(side)
		if details:
			account_name, party_type, party = (details.get(key) for key in ("account", "party_type", "party"))
			account = _account(company, currency, account_name, party_type, party)
			result[side] = _balance(company, getdate(posting_date), account, party_type, party)
	return result


def canonicalize_netting(doc, *, lock=False):
	if doc.operation_type != NETTING:
		return
	if doc.netting_mode not in (TRANSFER_BALANCE, OFFSET_BALANCE):
		frappe.throw(_("روش تهاتر را انتخاب کنید."))
	if not (doc.general_description or "").strip():
		frappe.throw(_("شرح یا دلیل انتقال مانده را وارد کنید."))
	if not doc.posting_date or getdate(doc.posting_date) > getdate(nowdate()):
		frappe.throw(_("تاریخ ثبت تهاتر باید امروز یا قبل از آن باشد."))
	company_currency = get_company_currency(doc.company)
	currency = doc.netting_currency
	accounts = {}
	keys = {
		side: tuple(doc.get(f"netting_{side}_{name}") or "" for name in ("account", "party_type", "party"))
		for side in SIDES
	}
	for side, key in keys.items():
		accounts[side] = _account(doc.company, currency, *key)
	if keys["source"] == keys["target"]:
		frappe.throw(_("مبدأ و مقصد باید دو گردش مستقل باشند."))
	if lock:
		# Serialize overlapping netting submissions, even when their directions are reversed.
		for account_name in sorted({account.name for account in accounts.values()}):
			frappe.db.get_value("Account", account_name, "name", for_update=True)
	balances = {
		side: _balance(doc.company, getdate(doc.posting_date), accounts[side], *keys[side][1:], lock=lock)
		for side in SIDES
	}
	source, target = (Decimal(balances[side]["amount"]) for side in SIDES)
	previous = doc.get_doc_before_save() if lock else None
	if (
		previous and previous.operation_type == NETTING and previous.netting_source_before
		and source and source_debit(source) != source_debit(Decimal(previous.netting_source_before))
	):
		frappe.throw(_("جهت مانده مبدأ عوض شده است. سند را دوباره بررسی و ذخیره کنید."))
	limit = capacity(doc.netting_mode, source, target)
	if not limit:
		frappe.throw(_("مانده قابل انتقال وجود ندارد یا مانده‌های دو طرف برای تهاتر متقابل هم‌جهت هستند."))
	amount = to_decimal(doc.netting_amount, _("مبلغ تهاتر"))
	if amount <= 0 or amount > limit:
		frappe.throw(_("مبلغ باید مثبت و حداکثر {0} {1} باشد.").format(decimal_text(limit), currency))
	if amount != amount.quantize(Decimal(1).scaleb(-_account_currency_precision(currency))):
		frappe.throw(_("دقت مبلغ از دقت ارز حساب بیشتر است."))
	rate = Decimal(1) if currency == company_currency else to_decimal(doc.netting_exchange_rate, _("نرخ ارز"))
	if rate <= 0 or rate != rate.quantize(Decimal("0.000000000001")):
		frappe.throw(_("نرخ ارز باید مثبت و حداکثر دارای ۱۲ رقم اعشار باشد."))
	base_amount = _round_company_amount(amount, rate, _company_currency_precision(company_currency))
	debit, credit = SIDES if source_debit(source) else SIDES[::-1]
	if currency != company_currency:
		_assert_zero_base_balances(balances, debit, credit, amount, base_amount)
	_apply_pair(doc, keys, debit, credit, currency, amount, rate)
	doc.netting_exchange_rate = decimal_text(rate)
	doc.netting_source_before = balances["source"]["amount"]
	doc.netting_target_before = balances["target"]["amount"]
	doc.settlement_mode = "Open"
	doc.settlement_payment_entry = None
	doc.set("settlement_allocations", [])


def _assert_zero_base_balances(balances, debit, credit, amount, base_amount):
	for side, sign in ((debit, 1), (credit, -1)):
		before = balances[side]
		if Decimal(before["amount"]) + sign * amount == 0 and Decimal(before["base"]) + sign * base_amount:
			frappe.throw(
				_("این نرخ مانده ارزی را صفر می‌کند ولی معادل ارز پایه باقی می‌ماند. "
				  "نرخ دفتری را اصلاح کنید یا اختلاف تسعیر را جداگانه ثبت کنید.")
			)


def _apply_pair(doc, keys, debit, credit, currency, amount, rate):
	pair = {}
	for ledger_side, netting_side in (("debit", debit), ("credit", credit)):
		account, party_type, party = keys[netting_side]
		pair.update({
			f"{ledger_side}_account": account,
			f"{ledger_side}_party_type": None if party_type == ACCOUNT_LEDGER else party_type,
			f"{ledger_side}_party": party or None,
			f"{ledger_side}_account_currency": currency,
			f"{ledger_side}_amount": decimal_text(amount),
			f"{ledger_side}_exchange_rate": decimal_text(rate),
		})
	doc.set("operational_pairs", [])
	doc.append("operational_pairs", pair)
