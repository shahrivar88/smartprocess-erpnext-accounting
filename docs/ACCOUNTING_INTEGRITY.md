# Accounting integrity safeguards (1.2.1, extended in 1.2.2)

This document describes the permanent safeguards added on top of the v1.2.0
baseline. The implementation is app-owned. It does not edit or monkey-patch
Frappe or ERPNext core.

## 1. Account master protection

Supported hooks on `Account`:

- `before_validate` and `validate`: `integrity/account_guard.py`
- `on_trash`: `integrity/account_guard.py`

The guard runs before native Account validation and locks the affected Account
row(s) in deterministic name order. A change is rejected only when it is
unsafe:

| Property | Rule |
|---|---|
| `account_type` | Any change is blocked when the account (or a group subtree) has accounting history. |
| `account_currency` | Blocked with accounting history, including cancelled GL/PLE history. |
| `company` | Always blocked on an existing account. |
| `root_type` / `report_type` | Blocked when the account or a descendant has accounting history. |
| `is_group` | Blocked when the account or a descendant has accounting history. |
| `parent_account` | Moving a group/account to a parent that changes root/report type is blocked with history. Same-classification restructuring remains allowed. |
| `account_category` | Blocked with accounting history. |

History includes every GL Entry row (cancelled or active), every Payment Ledger
Entry row (delinked or active), Advance Payment Ledger Entry rows linked to the
account through GL entries, and submitted/cancelled Sales Invoice, Purchase
Invoice, Payment Entry, Journal Entry, SmartProcess Accounting Document and
SmartProcess Receipt Conversion references.

Legitimate maintenance stays allowed on unused accounts (name, number, parent
within the same classification, type/currency before first use, disable/freeze,
tax metadata). Native Account validations still run.

Messages contain both Persian and English text. There is no role, user or
Administrator bypass in the app.

## 2. GL/PLE integrity

`integrity/voucher_invariants.py` and `integrity/posting_guard.py` validate the
affected vouchers after Submit, Cancel, Amend and Reconciliation. Hooks cover:

- `Payment Entry`, `Journal Entry`, `Sales Invoice`, `Purchase Invoice`
- `Unreconcile Payment`
- `Payment Reconciliation` (including standard Desk `reconcile` calls)
- `SmartProcess Accounting Document`, `SmartProcess Accounting Posting`,
  `SmartProcess Receipt Conversion`

Stored PLE semantics are normalized to GL debit-positive amounts:

- `Receivable`: canonical amount = stored `amount`
- `Payable`: canonical amount = stored `amount * -1`

The validator compares the canonical active PLE sum with active GL rows per
voucher, company, account, party and currency. It distinguishes:

- normal cancellation reversals,
- immutable-ledger reversal pairs that net to zero,
- exchange gain/loss journals,
- advances and reconciliation references (which may point to another voucher),
- actual corruption: balanced GL/PLE mismatch, active PLE rows on a cancelled
  voucher, stored account type/currency disagreeing with the current master, or
  a missing/non-cancelled amendment source.

Additions use savepoints. A validation failure rolls back the complete ledger
change for the document (or native voucher) before raising. The validator is
voucher-scoped: it never scans the whole ledger during normal transactions and
does not block a valid unrelated voucher because of historical discrepancies in
another account.

## 3. Currency conversion safety

`integrity/conversion_guard.py` and the conversion services validate:

- company, party, account, account currency and party ledger currency,
- stored PLE account type and currency consistency for the account,
- active PLE rows on cancelled vouchers for the same party/account scope,
- remaining convertible amount and positive, exact effective exchange rate,
- party/account type compatibility.

Balance conversion reads open items using each row's stored `account_type`
semantics. If an account has historical mixed stored types or stored rows that
disagree with the current Account master, conversion is blocked with a clear
bilingual error. Settlement workbench, offset and open-invoice consumers use the
same account safety check.

The app never silently rewrites amounts, rates, account types or historical
ledger rows; no automatic repair exists.

## 4. Accounting health check

`integrity/health.py` and `integrity/health_checks.py` provide a read-only check
with these findings:

1. `active_ple_on_cancelled_vouchers`
2. `gl_ple_mismatches` grouped by company, party, account and currency
3. `historical_account_inconsistencies` (stored PLE type/currency, mixed
   historical types, GL currency and company mismatches)
4. `orphan_ledger_references` (missing voucher/against voucher/account/party)
   and `broken_amendment_chains`
5. `duplicate_postings` and `broken_native_posting_links`

Permissions and company access are enforced server-side. Manual execution is
available through the POST API
`smartprocess_erpnext_accounting.smartprocess_accounting.integrity.health.run_accounting_health_check`
and the «بررسی سلامت حسابداری» button on SmartProcess Accounting Settings.

Periodic checks use the standard daily scheduler hook
`run_scheduled_accounting_health_check`. Configuration lives in SmartProcess
Accounting Settings:

- `enable_periodic_accounting_health_check` (Check, default `0`)
- `accounting_health_check_frequency` (`روزانه` / `هفتگی` / `ماهانه`, default
  weekly)
- `accounting_health_check_last_run` (read-only timestamp)

The scheduled run writes only the last-run timestamp and an Error Log entry when
findings exist. It never changes ledger, account, amount, rate or document data.

## 5. Concurrency and lock order

- Account rows are locked in deterministic sorted name order by both the Account
  guard and posting/reconciliation paths, preventing a master change from racing
  a posting on the same ledger account.
- After account locks, Submit/Cancel hooks lock the source document row and
  re-check the committed `docstatus`. A duplicate concurrent submit/cancel waits
  for the first transaction and then aborts without creating a second voucher,
  posting or link.
- A MariaDB error 1020 raised when a locked account changed after the posting
  snapshot is converted to the same bilingual concurrent-change validation
  error. No partial commit, orphan link or retry with stale master semantics is
  allowed.
- Standard Payment Reconciliation locks the involved voucher/invoice rows in
  sorted order before the Account row (matching Frappe's document-then-account
  save order), so reconciliation and cancellation of the same payment or
  invoice serialize without deadlock; a losing reconciliation rolls back
  atomically and leaves the ledger unchanged.
- Tests use real separate database connections (subprocess workers) for account
  master vs posting, account guard against historical changes, concurrent
  same-source submit/cancel claims, and reconciliation vs payment cancellation
  on isolated scratch rows.

## 6. Limits and operation notes

- Direct database writes (`frappe.db.set_value`/SQL) and framework escape
  flags such as `ignore_validate` can bypass document hooks. The app does not
  patch core to intercept them. The health check detects their consequences.
- The 85 historical PLE records from the confirmed incident are not repaired or
  rewritten by this code. Historical discrepancies are reported and blocked
  when a conversion or account risk touches them.
- Schema sync is required for the three Settings fields before using the
  periodic check or settings button.
- Hook changes require a worker restart or `bench clear-cache` on the site.
- Standard Payment Reconciliation validation runs after the core reconcile call
  with a savepoint created before its first reference/PLE rewrite; a validation
  failure rolls back the reconciliation transaction.
- Release manifests, immutable tags and GitHub publication are handled by the
  protected Release Gate workflow; no historical ledger or business document is
  changed by a release.
