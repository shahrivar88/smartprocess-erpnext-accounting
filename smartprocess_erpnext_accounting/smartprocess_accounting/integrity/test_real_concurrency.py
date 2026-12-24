"""Real multi-connection concurrency tests against MariaDB/ERPNext.

Each worker is a separate Python process with its own database connection.
Isolated scratch rows are created for the test and removed in a finally block;
no existing financial document is changed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import frappe

from .test_integrity_support import COMPANY, IntegrityTestCase

PREAMBLE = """
import json, os, sys, time, traceback
import frappe
os.environ.setdefault("SP_ALLOW_ACCOUNTING_FIXTURES", "1")
frappe.init(site=os.environ.get("SP_TEST_SITE", "erp.local"), sites_path="sites")
frappe.connect()
frappe.flags.in_test = True
frappe.set_user("Administrator")
"""


def bench_root() -> Path:
	for parent in Path(frappe.get_app_path("frappe")).resolve().parents:
		if (parent / "sites").is_dir():
			return parent
	return Path.cwd()


class RealConcurrencyTestCase(IntegrityTestCase):
	def setUp(self):
		super().setUp()
		self.workdir = Path(tempfile.mkdtemp(prefix="sp-concurrency-"))
		self.workers = []

	def tearDown(self):
		for process in self.workers:
			if process.poll() is None:
				process.kill()
				process.wait(timeout=10)
		shutil.rmtree(self.workdir, ignore_errors=True)
		super().tearDown()

	def start(self, script: str, name: str, env: dict | None = None) -> subprocess.Popen:
		result = self.workdir / f"{name}.json"
		environ = os.environ.copy()
		environ.update({"SP_RESULT": str(result), **(env or {})})
		indented = "\n".join("    " + line if line.strip() else line for line in script.splitlines())
		full = (
			PREAMBLE
			+ "def script():\n"
			+ indented
			+ """

result = {"ok": True}
try:
    result = script() or {"ok": True}
except Exception as error:
    result = {"ok": False, "error": str(error), "type": type(error).__name__}
finally:
    with open(os.environ["SP_RESULT"], "w", encoding="utf-8") as handle:
        json.dump(result, handle)
    try:
        frappe.destroy()
    except Exception:
        pass
"""
		)
		process = subprocess.Popen(
			[sys.executable, "-c", full],
			cwd=str(bench_root()),
			env=environ,
			stdout=subprocess.PIPE,
			stderr=subprocess.PIPE,
			text=True,
		)
		self.workers.append(process)
		return process

	def read_result(self, name: str) -> dict:
		path = self.workdir / f"{name}.json"
		deadline = time.time() + 30
		while not path.exists() and time.time() < deadline:
			time.sleep(0.05)
		if not path.exists():
			raise AssertionError(f"worker {name} did not write its result")
		return json.loads(path.read_text(encoding="utf-8"))

	def wait_for(self, path: Path, timeout: float = 15) -> None:
		deadline = time.time() + timeout
		while not path.exists():
			if time.time() > deadline:
				raise AssertionError(f"timed out waiting for {path.name}")
			time.sleep(0.05)

	def run_worker(self, script: str, name: str, env: dict | None = None) -> dict:
		process = self.start(script, name, env)
		stdout, stderr = process.communicate(timeout=45)
		result = self.read_result(name)
		if not result.get("ok") and result.get("error_type") == "AssertionError":
			result["stderr"] = stderr
		return result

	def cleanup_settlement_docs(self, docs, customer, series_before):
		return self.run_worker(
			"""
import json, os
docs = json.loads(os.environ.get("SP_DOCS", "[]"))
customer = os.environ.get("SP_CUSTOMER", "")
series_before = json.loads(os.environ.get("SP_SERIES", "{}"))
unreconcile = frappe.get_all("Unreconcile Payment", filters={"voucher_no": ["in", docs]}, pluck="name") if docs else []
parents = list(docs) + list(unreconcile) + ([customer] if customer else [])
if parents:
    tables = frappe.db.sql(
        \"\"\"select table_name from information_schema.columns
        where table_schema=database() and column_name='parent' and table_name like 'tab%'\"\"\",
        as_list=True,
    )
    for (table,) in tables:
        frappe.db.sql(f"delete from `{table}` where parent in %s", (parents,))
if docs:
    frappe.db.sql("delete from `tabPayment Ledger Entry` where voucher_no in %s", (docs,))
    frappe.db.sql("delete from `tabGL Entry` where voucher_no in %s", (docs,))
    frappe.db.sql("delete from `tabComment` where reference_name in %s", (docs,))
    frappe.db.sql("delete from `tabVersion` where docname in %s", (parents,))
    if unreconcile:
        frappe.db.sql("delete from `tabUnreconcile Payment` where name in %s", (unreconcile,))
    frappe.db.sql("delete from `tabSales Invoice` where name in %s", (docs,))
    frappe.db.sql("delete from `tabPayment Entry` where name in %s", (docs,))
if customer:
    frappe.db.sql("delete from `tabCustomer` where name=%s", customer)
current = dict(frappe.db.sql("select name, current from tabSeries", as_list=True))
for series_name in list(current):
    if series_name not in series_before:
        frappe.db.sql("delete from tabSeries where name=%s", series_name)
for series_name, value in series_before.items():
    if series_name in current:
        if int(current[series_name] or 0) != int(value or 0):
            frappe.db.sql("update tabSeries set current=%s where name=%s", (value, series_name))
    else:
        frappe.db.sql("insert into tabSeries (name, current) values (%s, %s)", (series_name, value))
frappe.db.commit()
return {"ok": True, "unreconcile_removed": len(unreconcile)}
""",
			"cleanup-settlement",
			{
				"SP_DOCS": json.dumps(docs),
				"SP_CUSTOMER": customer,
				"SP_SERIES": json.dumps(series_before),
			},
		)

	def test_real_concurrent_reconciliation_vs_payment_cancellation(self):
		setup = self.run_worker(
			"""
series_before = dict(frappe.db.sql("select name, current from tabSeries", as_list=True))
company = "SP V2 Proof Company"
receivable = "Debtors - SPV2"
bank = "Proof Bank Base - SPV2"
income = "Sales - SPV2"
cost_center = "Main - SPV2"
group = frappe.db.get_value("Customer", "SP MC Customer", "customer_group")
customer_name = "SP CONC REC " + frappe.generate_hash(length=8)
customer = frappe.get_doc({
    "doctype": "Customer",
    "customer_name": customer_name,
    "customer_group": group,
    "default_currency": "XBA",
}).insert().name
invoice = frappe.get_doc({
    "doctype": "Sales Invoice",
    "company": company,
    "customer": customer,
    "posting_date": frappe.utils.nowdate(),
    "due_date": frappe.utils.nowdate(),
    "set_posting_time": 1,
    "debit_to": receivable,
    "currency": "XBA",
    "conversion_rate": 1,
    "price_list_currency": "XBA",
    "plc_conversion_rate": 1,
    "ignore_pricing_rule": 1,
    "disable_rounded_total": 1,
    "items": [{
        "item_name": "SP Concurrency Service " + frappe.generate_hash(length=5),
        "qty": 1,
        "rate": 100,
        "income_account": income,
        "cost_center": cost_center,
    }],
}).insert()
invoice.submit()
payment = frappe.get_doc({
    "doctype": "Payment Entry",
    "payment_type": "Receive",
    "company": company,
    "posting_date": frappe.utils.nowdate(),
    "paid_from": receivable,
    "paid_to": bank,
    "paid_amount": 100,
    "received_amount": 100,
    "source_exchange_rate": 1,
    "target_exchange_rate": 1,
    "party_type": "Customer",
    "party": customer,
    "reference_no": "SP-CONC-" + frappe.generate_hash(length=6),
    "reference_date": frappe.utils.nowdate(),
}).insert()
payment.submit()
frappe.db.commit()
return {
    "ok": True,
    "invoice": invoice.name,
    "payment": payment.name,
    "customer": customer,
    "series": series_before,
}
""",
			"setup-reconcile-race",
		)
		self.assertTrue(setup.get("ok"), setup)
		invoice, payment, customer = setup["invoice"], setup["payment"], setup["customer"]
		try:
			ready_dir = self.workdir / "reconcile-race"
			ready_dir.mkdir(exist_ok=True)
			reconcile_ready = ready_dir / "reconcile-ready"
			cancel_ready = ready_dir / "cancel-ready"
			release = ready_dir / "release"
			base_env = {
				"SP_COMPANY": "SP V2 Proof Company",
				"SP_CUSTOMER": customer,
				"SP_ACCOUNT": "Debtors - SPV2",
				"SP_CURRENCY": "XBA",
				"SP_INVOICE": invoice,
				"SP_PAYMENT": payment,
				"SP_RELEASE": str(release),
			}
			reconciler = self.start(
				"""
from smartprocess_erpnext_accounting.smartprocess_accounting.settlement.reconciliation import (
    apply_allocations,
    suggest_fifo,
)
filters = {
    "company": os.environ["SP_COMPANY"],
    "party_type": "Customer",
    "party": os.environ["SP_CUSTOMER"],
    "account": os.environ["SP_ACCOUNT"],
    "currency": os.environ["SP_CURRENCY"],
}
allocations = suggest_fifo(filters)
open(os.environ["SP_READY"], "w").write("1")
while not os.path.exists(os.environ["SP_RELEASE"]):
    time.sleep(0.02)
try:
    apply_allocations(filters, allocations)
    frappe.db.commit()
    return {"ok": True, "stage": "reconcile"}
except Exception as error:
    frappe.db.rollback()
    return {"ok": False, "stage": "reconcile", "error": str(error), "type": type(error).__name__}
""",
				"reconciler",
				{**base_env, "SP_READY": str(reconcile_ready)},
			)
			canceller = self.start(
				"""
payment = frappe.get_doc("Payment Entry", os.environ["SP_PAYMENT"])
open(os.environ["SP_READY"], "w").write("1")
while not os.path.exists(os.environ["SP_RELEASE"]):
    time.sleep(0.02)
try:
    payment.cancel()
    frappe.db.commit()
    return {"ok": True, "stage": "cancel"}
except Exception as error:
    frappe.db.rollback()
    return {"ok": False, "stage": "cancel", "error": str(error), "type": type(error).__name__}
""",
				"canceller",
				{**base_env, "SP_READY": str(cancel_ready)},
			)
			self.wait_for(reconcile_ready)
			self.wait_for(cancel_ready)
			release.write_text("1", encoding="utf-8")
			reconciler.communicate(timeout=45)
			canceller.communicate(timeout=45)
			reconcile_result = self.read_result("reconciler")
			cancel_result = self.read_result("canceller")
			self.assertTrue(reconcile_result["ok"] or cancel_result["ok"], (reconcile_result, cancel_result))
			verify = self.run_worker(
				"""
from frappe.utils import flt
from smartprocess_erpnext_accounting.smartprocess_accounting.integrity.voucher_invariants import (
    check_voucher,
)
invoice = os.environ["SP_INVOICE"]
payment = os.environ["SP_PAYMENT"]
return {
    "ok": True,
    "invoice_docstatus": frappe.db.get_value("Sales Invoice", invoice, "docstatus"),
    "invoice_outstanding": flt(frappe.db.get_value("Sales Invoice", invoice, "outstanding_amount")),
    "payment_docstatus": frappe.db.get_value("Payment Entry", payment, "docstatus"),
    "payment_unallocated": flt(frappe.db.get_value("Payment Entry", payment, "unallocated_amount")),
    "invoice_issues": check_voucher("Sales Invoice", invoice),
    "payment_issues": check_voucher("Payment Entry", payment),
    "ple_payment": frappe.get_all(
        "Payment Ledger Entry",
        filters={"voucher_no": payment},
        fields=["name", "against_voucher_no", "delinked", "amount"],
        order_by="name",
    ),
    "ple_invoice": frappe.get_all(
        "Payment Ledger Entry",
        filters={"voucher_no": invoice},
        fields=["name", "against_voucher_no", "delinked", "amount"],
        order_by="name",
    ),
}
""",
				"verify-reconcile-race",
				{**base_env},
			)
			self.assertTrue(verify.get("ok"), verify)
			self.assertEqual(verify["invoice_issues"], [], verify)
			self.assertEqual(verify["payment_issues"], [], verify)
			if verify["payment_docstatus"] == 2:
				self.assertEqual(verify["invoice_docstatus"], 1)
				self.assertEqual(verify["invoice_outstanding"], 100, verify)
				self.assertFalse(
					[row for row in verify["ple_payment"] if not row.get("delinked")],
					verify,
				)
			elif verify["payment_docstatus"] == 1:
				self.assertTrue(reconcile_result["ok"], reconcile_result)
				self.assertFalse(cancel_result["ok"], cancel_result)
				self.assertEqual(verify["invoice_outstanding"], 0, verify)
				self.assertTrue(
					[row for row in verify["ple_payment"] if row.get("against_voucher_no") == invoice and not row.get("delinked")],
					verify,
				)
			else:
				self.fail(verify)
		finally:
			cleanup = self.cleanup_settlement_docs(
				[invoice, payment], customer, setup.get("series", {})
			)
			self.assertTrue(cleanup.get("ok"), cleanup)

	def test_real_concurrent_posting_lock_detects_committed_account_change(self):
		created = self.run_worker(
			f"""
name = "SP CONC Account " + frappe.generate_hash(length=8)
parent = frappe.db.get_value("Account", {{"company": {COMPANY!r}, "root_type": "Asset", "is_group": 1}}, "name", order_by="lft desc")
doc = frappe.get_doc({{
    "doctype": "Account", "account_name": name, "parent_account": parent,
    "company": {COMPANY!r}, "root_type": "Asset", "report_type": "Balance Sheet",
    "account_currency": "XBA", "account_type": "Receivable", "is_group": 0,
}}).insert()
frappe.db.commit()
return {{"ok": True, "name": doc.name}}
""",
			"setup-account",
		)
		self.assertTrue(created["ok"], created)
		account = created["name"]
		try:
			ready = self.workdir / "lock-ready"
			release = self.workdir / "lock-release"
			started = self.workdir / "lock-started"
			holder = self.start(
				f"""
account = os.environ["SP_ACCOUNT"]
frappe.db.sql("select name from `tabAccount` where name=%s for update", account)
frappe.db.sql("update `tabAccount` set disabled=1 where name=%s", account)
open(os.environ["SP_READY"], "w").write("1")
while not os.path.exists(os.environ["SP_RELEASE"]):
    time.sleep(0.05)
frappe.db.commit()
return {{"ok": True}}
""",
				"account-holder",
				{"SP_ACCOUNT": account, "SP_READY": str(ready), "SP_RELEASE": str(release)},
			)
			self.wait_for(ready)
			waiter = self.start(
				f"""
from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import locking
open(os.environ["SP_STARTED"], "w").write("1")
try:
    locking.lock_accounts_for_posting([os.environ["SP_ACCOUNT"]])
    return {{"ok": True}}
except Exception as error:
    return {{"ok": False, "error": str(error), "type": type(error).__name__}}
""",
				"account-waiter",
				{"SP_ACCOUNT": account, "SP_STARTED": str(started)},
			)
			self.wait_for(started)
			time.sleep(0.5)
			self.assertIsNone(waiter.poll(), "posting lock must wait for the competing account transaction")
			release.write_text("1", encoding="utf-8")
			holder.communicate(timeout=30)
			waiter_result = self.read_result("account-waiter")
			self.assertFalse(waiter_result["ok"])
			self.assertIn("changed concurrently", waiter_result["error"])
			self.assertIn("هم‌زمان", waiter_result["error"])
			waiter.communicate(timeout=5)
		finally:
			self.run_worker(
				f"""
account = {account!r}
frappe.db.sql("update `tabAccount` set disabled=0 where name=%s", account)
frappe.db.commit()
try:
    frappe.delete_doc("Account", account, force=1, ignore_permissions=True)
    frappe.db.commit()
except Exception as error:
    frappe.db.rollback()
    return {{"ok": True, "cleanup": str(error)}}
""",
				"cleanup-account",
			)

	def test_real_concurrent_account_guard_waits_then_rejects_history_change(self):
		account = frappe.db.sql(
			"select account from `tabGL Entry` where is_cancelled=0 and account is not null limit 1",
			as_list=True,
		)
		# Worker startup is intentionally outside the lock timing; the waiter
		# writes guard-started immediately before entering the guard.
		if not account:
			self.skipTest("no active GL history account available")
		account = account[0][0]
		ready = self.workdir / "guard-ready"
		release = self.workdir / "guard-release"
		holder = self.start(
			f"""
frappe.db.sql("select name from `tabAccount` where name=%s for update", os.environ["SP_ACCOUNT"])
open(os.environ["SP_READY"], "w").write("1")
while not os.path.exists(os.environ["SP_RELEASE"]):
    time.sleep(0.05)
frappe.db.rollback()
return {{"ok": True}}
""",
			"guard-holder",
			{"SP_ACCOUNT": account, "SP_READY": str(ready), "SP_RELEASE": str(release)},
		)
		self.wait_for(ready)
		started = self.workdir / "guard-started"
		waiter = self.start(
			"""
from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import account_guard
doc = frappe.get_doc("Account", os.environ["SP_ACCOUNT"])
old = doc.account_type
doc.account_type = "Payable" if old != "Payable" else "Receivable"
open(os.environ["SP_STARTED"], "w").write("1")
started = time.time()
try:
    account_guard._check_account_change(doc)
    return {"ok": True}
except Exception as error:
    return {"ok": False, "elapsed": time.time() - started, "error": str(error), "type": type(error).__name__}
""",
			"guard-waiter",
			{"SP_ACCOUNT": account, "SP_STARTED": str(started)},
		)
		self.wait_for(started)
		time.sleep(0.5)
		self.assertIsNone(waiter.poll(), "account guard must wait for the account row lock")
		release.write_text("1", encoding="utf-8")
		holder.communicate(timeout=30)
		waiter_result = self.read_result("guard-waiter")
		waiter.communicate(timeout=5)
		self.assertFalse(waiter_result["ok"])
		self.assertGreaterEqual(waiter_result.get("elapsed", 0), 0.3)
		self.assertIn("cannot be changed", waiter_result["error"])

	def test_real_concurrent_same_source_submit_and_cancel_claims(self):
		created = self.run_worker(
			"""
name = "SP CONC DOC " + frappe.generate_hash(length=8)
frappe.db.sql("insert into `tabSmartProcess Accounting Document` (name, creation, modified, modified_by, owner, docstatus) values (%s, now(), now(), 'Administrator', 'Administrator', 0)", name)
frappe.db.commit()
return {"ok": True, "name": name}
""",
			"setup-doc",
		)
		self.assertTrue(created["ok"], created)
		name = created["name"]
		try:
			for action, initial, next_status in (("submit", 0, "1"), ("cancel", 1, "2")):
				ready = self.workdir / f"{action}-ready"
				release = self.workdir / f"{action}-release"
				started = self.workdir / f"{action}-started"
				self.run_worker(
					f"""
frappe.db.sql("update `tabSmartProcess Accounting Document` set docstatus=%s where name=%s", ({initial}, {name!r}))
frappe.db.commit()
return {{"ok": True}}
""",
					f"reset-{action}",
				)
				holder = self.start(
					f"""
from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import posting_guard
doc = frappe._dict(doctype="SmartProcess Accounting Document", name=os.environ["SP_NAME"], flags=frappe._dict())
posting_guard.begin_operation(doc, {action!r})
frappe.db.sql("update `tabSmartProcess Accounting Document` set docstatus=%s where name=%s", ({next_status}, os.environ["SP_NAME"]))
open(os.environ["SP_READY"], "w").write("1")
while not os.path.exists(os.environ["SP_RELEASE"]):
    time.sleep(0.05)
frappe.db.commit()
return {{"ok": True}}
""",
					f"{action}-holder",
					{"SP_NAME": name, "SP_READY": str(ready), "SP_RELEASE": str(release)},
				)
				self.wait_for(ready)
				waiter = self.start(
					f"""
from smartprocess_erpnext_accounting.smartprocess_accounting.integrity import posting_guard
open(os.environ["SP_STARTED"], "w").write("1")
doc = frappe._dict(doctype="SmartProcess Accounting Document", name=os.environ["SP_NAME"], flags=frappe._dict())
try:
    posting_guard.begin_operation(doc, {action!r})
    return {{"ok": True}}
except Exception as error:
    return {{"ok": False, "error": str(error), "type": type(error).__name__}}
""",
					f"{action}-waiter",
					{"SP_NAME": name, "SP_STARTED": str(started)},
				)
				self.wait_for(started)
				time.sleep(0.5)
				self.assertIsNone(waiter.poll(), f"duplicate {action} must wait for the source row lock")
				release.write_text("1", encoding="utf-8")
				holder.communicate(timeout=30)
				waiter_result = self.read_result(f"{action}-waiter")
				waiter.communicate(timeout=5)
				self.assertFalse(waiter_result["ok"])
				self.assertIn("changed status concurrently", waiter_result["error"])
				final = self.run_worker(
					f"""
status = frappe.db.get_value("SmartProcess Accounting Document", {name!r}, "docstatus")
return {{"ok": True, "docstatus": int(status)}}
""",
					f"final-{action}",
				)
				self.assertEqual(final["docstatus"], int(next_status))
		finally:
			self.run_worker(
				f"""
frappe.db.sql("delete from `tabSmartProcess Accounting Document` where name=%s", {name!r})
frappe.db.commit()
return {{"ok": True}}
""",
				"cleanup-doc",
			)
