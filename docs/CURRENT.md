# SmartProcess Accounting — current product status

This file is the current architecture map. Design history lives in `docs/v2/` and `docs/archive/`.

## Live operations

- Receipt, Payment, Transfer and Netting on `SmartProcess Accounting Document`
- Currency conversion on `SmartProcess Receipt Conversion` (from a submitted Receipt, Payment or Transfer, or from a balance)
  - Balance mode keeps one source in the header and one or more destination rows in `balance_targets`; `legs` stays the server-owned allocation audit.
  - A v0.8.2 single-target draft or API request is mirrored into one destination row on save; submitted history is never rewritten.
- Receipt mode stores editable rows in `payer_rows` and `receiver_rows`; `legs` is rebuilt as the audit table. A read-only source summary is rendered from server data, and target type/memory are shared with Balance.
- Financial Intermediary as a standard ERPNext Party Type
- Party Account Explorer on standard `GL Entry`
- Live number separator and trailing-zero display
- Currency-specific party accounts on Sales Invoice and Purchase Invoice
- Optional Shareholder current-account paths, all off by default

Document-level Currency Conversion stays in the DocType schema and its Submit stays blocked. New forms also support Netting. The invoice offset in the settlement workbench is a separate Journal Entry flow.

Transfer has its own engine — `transfer_api.py`, `transfer_builder.py`, `transfer_posting.py` and `transfer_contract.py` — over the shared posting infrastructure. In this release it behaves exactly like Receipt in the form, validation, calculation, posting, settlement, correction and reports. The stored `operation_type`, the `SP-TRF-` naming series and every entry point are Transfer's own, so the two can diverge without touching Receipt.

## Shareholder accounting

Shareholder is the native ERPNext Party Type (`account_type = Payable`). Capital stays on standard `Share Transfer`. Current-account movement uses the shared default-accounts row **Shareholder Current** (Payable) and the standard GL `party_type` / `party` columns.

## Party current-account model (1.2.2)

- Shareholder current accounts are independent **Payable** accounts per currency (IRR and USD each have their own account); intermediary current accounts are independent **Receivable** accounts per currency.
- Both debit and credit directions are allowed on the compatible account. Balances stay separated by Company, Party Type, Party, Account and Account Currency.
- Server pre-submit validation (`v2_validation.validate_party`) and the Receipt, Conversion, Settings and Netting UI filters enforce the same Party Type account type as ERPNext core. A mismatched account type is rejected with a bilingual Persian/English error before posting; core Journal Entry / Payment Entry validation is never disabled or bypassed.
- Path A (`enable_payment_entry_settlement=1`) remains Customer/Supplier only. Shareholder and intermediary flows post through native Journal Entries when the flag is on and keep their unchanged legacy posting path when it is off. The flag default remains `0` and Open Account stays the default settlement mode.
- Historical documents, historical account types and historical PLE records are not converted, rewritten or repaired.

Operational keys live on **تنظیمات حسابداری هوشمند → تأثیرات بر سایر ماژول‌ها**. The master key and each child must both be on. Turning a key off does not delete the Custom Field, stored values, or GL.

Schema sync is required before the Settings checks, the Shareholder currency field, and the Receipt `Shareholder` option appear on a site.

## Open-account settlement and native backend

`enable_payment_entry_settlement` is the single opt-in gate for the native accounting backend. It defaults to off. When off, Receipt, Payment, Transfer and Netting keep the legacy Path B posting-unit path, conversion uses legacy SmartProcess postings, and historical documents are unchanged. A site must enable the switch after migrate to use native posting.

When on:

- Path A posts one standard `Payment Entry` for one Customer or Supplier row against one Bank or Cash account. Auto, Manual, and Open modes stay on that Payment Entry. The workbench later allocates through standard Payment Reconciliation.
- Complex flows post standard `Journal Entry` documents: multi-row documents, payment fees, non-cash account transfers, Netting and eligible conversions. Multiple posting dates create one Journal Entry per date. All created documents and link rows live in one savepoint; any failure rolls back the whole posting.
- Every native voucher is linked through `SmartProcess Native Posting Link`. Links are generated only by accounting postings and are read-only audit records for runtime users; direct creation, update and deletion are rejected.
- Linked native vouchers are protected by document hooks: direct cancel, delete, amend and non-reconciliation modification are rejected. Standard Payment Reconciliation reference updates remain allowed through ERPNext's reconciliation flag, and source cancellation passes an internal matching flag so only the SmartProcess document can drive native cancellation.
- Conversion source and Balance mode recognize native `Payment Entry` and native `Journal Entry` open items when every active source leg is native. Consumption uses the link rows and source detail tokens, so legacy and native conversions share one consumption calculation and cannot double-consume a source. Legacy `SmartProcess Accounting Posting` sources keep the legacy posting path and `against_voucher` behavior.
- Cancelling a SmartProcess document cancels all linked native vouchers atomically while keeping the audit links. Correction uses the same cancel-and-amend lifecycle as legacy documents.
- The standard workbench handles advances, partial settlement, FIFO allocation, exchange gain/loss and Open Account for native vouchers.

Limits that stay in force:

- Path A submits at most one `Payment Entry` per request. Multi-row Receipt or Payment creates native `Journal Entry` document(s), not multiple Payment Entries.
- A conversion source that mixes native and legacy source legs falls back to the legacy posting path; historical documents and conversions are never migrated or rewritten.
- Offset requires the same Company, the same currency, and the same exchange rate on both sides. Multi-currency offset is off.
- Historical SmartProcess credits without a Payment Entry appear on `Unallocatable Credits`. The report does not change those documents.
- Schema sync is required for `SmartProcess Native Posting Link` and `SmartProcess Receipt Conversion Leg.source_voucher_type` before enabling the backend on a site.

## Common Party rates

The app aligns the automatic Common Party Journal Entry when both party accounts use the same invoice currency. The default source is the invoice conversion rate. Settings live on SmartProcess Accounting Settings, tab نرخ ارز و تبدیل. The hook does not change manual Journal Entries or SmartProcess offset entries.

## Accounting integrity safeguards (1.2.1, verified and extended in 1.2.2)

`smartprocess_accounting/integrity/` adds permanent, app-owned protection:

- Account master guard hooks (`Account` before_validate/validate/on_trash) block
  unsafe changes to `account_type`, `account_currency`, `company`,
  `root_type`/`report_type`, `is_group`, classification-changing parent moves
  and `account_category` when GL/PLE/Advance history or submitted/cancelled
  documents exist. No Administrator bypass exists.
- Incremental voucher-scoped validation runs after Submit, Cancel, Amend and
  Reconciliation for native Payment Entry, Journal Entry, Sales Invoice,
  Purchase Invoice, Unreconcile Payment, Payment Reconciliation and SmartProcess
  documents/postings/conversions. It uses stored PLE `account_type` semantics
  and savepoint rollback. It never scans the full ledger during normal posting.
- Conversion safety validates account/party/company/currency consistency,
  historical mixed stored account types, remaining balances and effective
  exchange rates in Receipt and Balance conversion plus settlement/offset
  consumers. Nothing is rewritten or repaired automatically.
- Read-only health check reports five categories (active PLE on cancelled
  vouchers, GL/PLE mismatches, historical account type/currency inconsistencies,
  orphan references/amendment chains, duplicate postings/broken native links).
  It respects permissions and Company access, is available via POST API and a
  Settings button, and has configurable periodic scheduling
  (`enable_periodic_accounting_health_check`, default off).

### 1.2.1 UI, list and concurrency changes

- Party titles resolve from the stored party type + ID through
  `party_titles.py` (permission-aware, batched); the list client requests
  operation party titles in sequential batches of at most 100 names and ignores
  stale or failed batch responses.
- The operational document lists default to active documents (`docstatus != 2`)
  and expose standard «اسناد فعال», «اسناد لغوشده» and «همه اسناد» views.
  Saved user filters/layouts and direct links/amend/audit access are unchanged.
- Display labels swap for operation types without changing stored values:
  `Transfer` displays «تهاتر», `Netting` displays «انتقال», and the sidebar item
  under «عملیات» is «عملیات بانکی». Global Frappe/ERPNext translations and
  financial values/routes/DocTypes/APIs are unchanged.
- New Receipt/Payment/Transfer forms and new Financial Intermediary forms show
  one untouched editable row. Existing, amended, submitted, populated,
  conversion/source-generated and audit/settings grids are excluded; the
  placeholder never reaches preview totals and is dropped before saving once
  real rows exist.
- Settlement workbench appends its body below the native page-form controls
  (so Company/Party Type/Party/Account/Currency stay visible and editable),
  disables actions until their prerequisites are met, clears stale allocations
  on filter changes, keeps FIFO proposals read-only until Apply, separates
  legacy unallocatable credits, and reloads entries after Unreconcile.
- Posting/cancel operations lock accounts in sorted order and then lock the
  source document row; a concurrent submit/cancel of the same document is
  rejected after the row lock instead of posting twice. MariaDB error 1020 on
  a changed account row is reported as a concurrent account change.
- Standard Payment Reconciliation locks the Payment Entry/Journal Entry and
  invoice rows involved, in sorted order, before locking the Account row. This
  matches Frappe's document-before-account save order and prevents deadlocks
  with a concurrent cancellation of the same payment or invoice.

See `docs/ACCOUNTING_INTEGRITY.md` for the rules, field scope, limits and
non-repair policy.

## Cleanup and simplification (1.3.0)

- Removed obsolete runtime prototypes/utilities: `party_currency_rules.py`, the test-only invoice-rate classifier moved to `tests/invoice_rate_reference.py`, the operator-only `repair_draft_conversion_amounts.py`, the lab-only `lab_standard_writer_guard.py`, the lab hybrid lock modules `company_deletion_lock.py`/`company_deletion_lock_rules.py`, the `docs/phase6-isolated-lab/` overlay, and old list scripts of retired DocTypes.
- Active company deletion guards, uninstall guards, account master guard, posting guard, health check and accounting history protections remain in place; the experimental lab lock was never active on production sites.
- Receipt/Payment/Transfer row editor now uses explicit Debit/Credit sections; flow forms show only the active side under «اطلاعات حساب و مبلغ», removing the empty «بدهکار» heading while preserving the generic two-sided historical Payment display.
- Base-currency header exchange rate and duplicate base-amount grid column are omitted by default; saved user column preferences still apply. Settlement controls stay hidden while the native settlement feature is disabled and historical settlement data remains visible. Optional banking/reference details and payment fees count as user content for placeholder handling and operation switching.
- Reserved Settings fields (`enable_templates`, `base_currency_rounding_tolerance`, `monetary_display_precision`, `exchange_rate_display_precision`) remain in metadata but are hidden; `enable_multi_currency_party_compatibility` remains hidden/read-only and inert. No compatibility flag can bypass currency validation.
- Retired `SmartProcess Party Currency Account` and `SmartProcess Currency Conversion` tables and read-only controllers stay for history; their legacy list UI scripts were removed. See `docs/CLEANUP_REGISTER.md`.

## Corrective fix (1.3.1)

- Receipt/Payment/Transfer row content detection in `receipt/receipt_validation_ui.js` is field-type-aware: any non-whitespace text in identifiers, references, account numbers, notes, dates and other optional text fields counts as user content, including zero-only strings (`"0"`, `"0000"`, `"0.0"`) and Persian/Arabic zero digits. Numeric fields keep zero as empty/default.
- Untouched automatic row defaults (recipient type, mirrored currency, posting date, base/header exchange rate, zero amount/fee, suggested account/currency, company amount) are not user content; intentional non-default rates are. Preview payload filtering, placeholder cleanup, save validation, row events and operation switching share the same detection, so partially completed rows stay editable and block save with validation issues instead of being silently dropped.
- Verified the v1.3.0 removal of duplicate `native_rate_fields.js` `doctype_js` registrations did not break Sales Invoice, Purchase Invoice, Payment Entry, Sales Order or Purchase Order. It did expose a Quotation-only script concatenation regression (CRM's Quotation script ends without `;`, SmartProcess Logistics' starts with an IIFE). `doctype_js["Quotation"]` now registers the semicolon-only `public/js/doctype_script_boundary.js`, restoring Quotation without re-adding duplicate `native_rate_fields.js` execution. Surviving company deletion, accounting integrity and uninstall guards remain active.
- No schema, field, historical data or architecture changes.

## Corrective hardening (1.3.2)

- Dedicated migration infrastructure from v1.2.2 was removed: the two migration DocTypes, registry APIs/helpers, tests and `docs/MIGRATION_REGISTRY.md`. Local verification before removal found both legacy tables present with 0 records; empty tables were left in place without DROP and no data was deleted. Environment migration is an external temporary process (OpenClaw) over standard ERPNext forms/APIs; no replacement registry exists in the app.
- Receipt conversion common rate: `common_rate.lockRows()` now runs on real form refresh/toggle/apply paths and before preview; row rates are read-only while common rate is on, header rate is synchronized to rows before preview, and server submit remains authoritative.
- `build_party_item_ledger_xlsx` rejects requested currency/account currency mismatches, validates all selected accounts share one currency, and labels one-sided date range in subtitle and filename instead of "all dates". Export limits apply to actual output rows (including split invoice components) and stop before building a complete oversized combined export.
- Immutable-ledger cancellation checks in `conversion_guard`, `voucher_invariants` and health checks detect residual account-currency balances as well as company-currency residuals; health check distinguishes GL/PLE account amounts with `account_currency_precision`.
- Scheduled health logs contain only timestamp, run id, summary and finding group counts (no document IDs, parties or amounts). Hardening AST checks any whitelist containing GET against an explicit allowlist. CI workflows pin actions to full SHAs, use read-only token permissions and install pinned Hypothesis for pure regression tests.
- Removed demonstrably unused helpers/SOURCE_QUERY_PATH/operationTypeOptions/assert_operation_ready_to_post; Transfer source picker label is now «تهاتر با». `balances.py` and `ledger_xlsx.py` remain because they are documented reusable helpers pending external-consumer confirmation.
- No database columns dropped, no historical data repaired/rewritten, no accounting settings or numbering changed.

## Keyboard amount entry (1.3.3)

- Receipt, Payment and Transfer amount cells handle Enter through `public/js/accounting_grid_input.js` and `receipt/receipt_enter.js`. Enter commits the current amount through the existing Frappe field control, moves to the next existing row amount in an intermediate row, or adds one row through the existing guarded Add Row path for a valid positive amount in the last row. The existing `rowAdded` inheritance supplies party type, party, account, currency, date and rate; amount, description, fee and banking details are not copied.
- Empty, zero and invalid amounts never add a row; repeated Enter events and asynchronous row rendering are guarded. The new amount field is focused after the inherited row is ready. Persian/Arabic digits are normalized for the Enter commit while RTL, Tab navigation, manual Add Row and read-only/submitted/cancelled documents are preserved.
- Enter-generated trailing rows are marked as untouched placeholders against their inherited snapshot, so the existing pre-save `dropPlaceholderRows()` removes only that untouched row. Manually edited or partially completed rows remain user content and keep blocking save with validation issues. Operation switching rebases only untouched Enter placeholders. No schema, accounting, currency, GL/PLE, settlement or settings change.

## Release 1.3.4

- Party Account Explorer resolves native `Journal Entry` and `Payment Entry` rows to the original SmartProcess business document through persisted `SmartProcess Native Posting Link` records (`native_sources.py`), matching exact native document/detail identifiers, side and amount, with company isolation and readable-source checks. Ambiguous or unreliable links fall back to the actual native posting document; manual Journal Entry and direct native documents are never given a synthetic Journal Entry. The right-side document link/type/number reflect the original form, the left-side accounting link opens the real GL voucher, and the details dialog renders the original form's business rows with the linked source row highlighted and opens the original document. Legacy Posting/Conversion, invoice, return and direct native relationships are preserved; ledger amounts, rows, filters, sorting, pagination, exports and historical links are unchanged.
- Balance conversion `off_balance_conversion`: enabling it on an editable Balance form sets the UI default `off_balance_side = Credit` («مقصد بستانکار»); a manual `Debit` choice is preserved across refresh, preview, amount/rate changes, async summary loading and `fillMax()`. `fillMax()` no longer copies `balance_side` over the destination nature. Disabling clears as before; submitted documents and conversion formulas/validation are untouched.
- Banking operation list: `SmartProcess Accounting Document` list display and column chooser expose only the curated 18-field allowlist with unique Persian labels (default excludes optional `company`, `general_reference`, `payment_fee_total`), preserving valid saved column order/widths and removing only invalid/excluded selections without deleting DocFields, database columns or mutating shared metadata or other lists. Runtime custom fields and property setters are filtered client-side for this list only; values for Receipt, Payment, Transfer and Netting, mixed-currency, weighted-rate, fee and zero cases remain honest. `source_document_query.get_operation_list_party_titles` also resolves Netting parties from the real netting fields when pair rows are unavailable. No stored summary backfill or historical rewrite was needed; all 561 Local stored summaries matched Pair recomputation.

## Accounting rules

- ERPNext GL is the only ledger.
- One Account accepts only `Account.account_currency`.
- Separate Accounts with different currencies remain valid.
- The app does not create a parallel balance store.
- The app does not edit Frappe or ERPNext core.

## Retired, kept for compatibility

- `SmartProcess Currency Conversion` and `SmartProcess Conversion Row`
- `SmartProcess Party Currency Account`
- Hidden inert setting `enable_multi_currency_party_compatibility` and hidden reserved Settings fields (`enable_templates`, `base_currency_rounding_tolerance`, `monetary_display_precision`, `exchange_rate_display_precision`)
- Executed patches and legacy contract tests
- Legacy pair field `receipt_payer_exchange_rate` on the child table (hidden, deprecated; flow canonicalization clears it)

These paths reject new writes. Their tables and stored values stay in place. The abandoned multi-currency-per-account/party architecture has no active runtime code, query, API, list UI or compatibility flag path; historical rows and retired DocType metadata remain readable.

## Documents

| File | Role |
|---|---|
| `docs/CURRENT.md` | Current product map |
| `docs/handoff/` | Agent transfer pack (status, UI OPEN bugs, test recipes) |
| `docs/v2/` | Design contracts still in force, with status notes |
| `docs/archive/` | Cancelled proofs and obsolete drafts |
| `docs/ROLLBACK.md` | Uninstall and restore |
| `docs/v2/MIGRATION_AND_ROLLBACK.md` | Migration policy |
| `docs/CLEANUP_REGISTER.md` | v1.3.0 cleanup register and later removals/evidence |
| `docs/cross-app-impact-standard.md` | Cross-app settings contract |

For current work start with this file and `README.md`; `docs/handoff/` is a historical handoff pack and its old UI notes do not override current contracts. The current product version is **1.3.4**.
