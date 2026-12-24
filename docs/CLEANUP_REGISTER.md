# v1.3.0 Cleanup Register

Baseline: released v1.2.2 (`329e22a3c73a113330b8c83fbd40d44c18fcaab3`).
Scope: remove genuinely unused code, obsolete development artifacts, redundant
implementations, unused presentation and unnecessary UI complexity while
preserving accounting, history, permissions and auditability.

This register records what was removed or consolidated, what was preserved and
why, and the evidence used. Financial data, legacy posting, native backend,
conversions, settlement, health checks and permissions
were not changed.

## Removed code and artifacts

| Item | Evidence | Disposition |
| --- | --- | --- |
| `receipt_config.js: isForeignCurrency` | No call site in source or tests; `isForeignPayer`/`isForeign` cover the flow. | Removed |
| `balance_form.js: refreshConversionValue` | No call site; old DOM prototype removed; stale note in `docs/handoff/TECHNICAL_NOTES.md` corrected. | Removed |
| `conversion_legs.js: restorable`, `mergeLegs`, `isPartyAccountType` | No call sites; conversion form uses `replaceServerRows`/`mergeServerRows` and server validation. | Removed |
| `conversion_form.js: gridForRow` | No call sites; `gridForSide` and `row.parentfield` are used. | Removed |
| `smartprocess_accounting/party_currency_rules.py` | Test-only duplicate of the active `v2_validation` resolver priority. | Removed; tests rewritten against production validation |
| `smartprocess_accounting/invoice_rate_guard.py` | Unwired prototype, imported only by its test; must not activate invoice-rate rejection. | Moved to `tests/invoice_rate_reference.py`; tests and Hypothesis coverage preserved |
| `smartprocess_accounting/repair_draft_conversion_amounts.py` | One-off `erp.local` operator script; no patch, hook, doc or runtime consumer. | Removed (never executed) |
| `smartprocess_accounting/lab_standard_writer_guard.py` | Only used by the removed `docs/phase6-isolated-lab/hooks.lab.py` overlay. | Removed |
| `smartprocess_accounting/company_deletion_lock.py`, `company_deletion_lock_rules.py` | Lab-only `lab.localhost` hybrid lock; production always received a no-op; active deletion blocking lives in `company_deletion_guard.py`/`company_deletion_rules.py`. | Removed; active guards and tests retained |
| `docs/phase6-isolated-lab/` | Retired isolated lab overlay/compose pack, not production code or current documentation. | Removed |
| `tools/lab_gl_ple.sql`, `tools/lab_read_snapshot.py`, `tools/lab_snapshot.sql`, `tools/lab_uninstall_blockers.sql` | Lab-only read helpers for the removed `lab.localhost` environment; no production/docs/test consumer. | Removed |
| Retired DocType list JS (`smartprocess_party_currency_account_list.js`, `smartprocess_currency_conversion_list.js`) | UI only for abandoned/retired paths; DocTypes remain read-only history. | Removed |
| DB/UI lab writer calls in `SmartProcessAccountingDocument` (`_guard_lab_writer`, `_release_lab_writer_lock`) and lab branches in `company_deletion_guard.py` | Production path was inert without lab site/flag. | Removed; all submit/cancel/delete guards remain |
| Cross-app impact row for the laboratory writer lock (`settings.py`/`settings.js`) | Feature removed; no active setting. | Removed |
| Unused helpers: `install.reload_number_display_settings`, `navigation.dock_items`, `shareholder_accounting.suggested_currency`, `semantics.voucher_company`, `semantics.bilingual`, `labels.invoice_kind_label`, `ledger_xlsx.list_party_ledger_currencies`, `payment_entry_builder.allocation_table_rows`, `reconciliation.source_document_of` | No production or test references after import/reference audit. | Removed |
| Unused imports identified by AST scan | Removed from modified modules and stale imports cleaned. | Removed |
| Duplicate `native_rate_fields.js` entries under `doctype_js` for six DocTypes | File is registered once globally via fingerprinted `app_include_js` and is idempotent; direct cold-load browser checks cover all affected forms. | Removed duplicates; kept one global registration |
| CSS selectors `.sp-party-id`, `.sp-kpi-currency` | No renderer or test emits these classes; core Frappe selector rules retained. | Removed |
| `test_company_deletion_lock.py` | Tested only the removed lab-only hybrid lock/race providers; active deletion guarding remains covered by `test_company_deletion_rules.py` and `test_tdr_execution_guard.py`. | Removed with lab lock code; active guard tests retained |
| `invoice_rate_guard` prototype tests | Replaced import target with `tests/invoice_rate_reference.py`; all classification, property-based and inert-hook assertions retained. | Preserved coverage, removed production module |

## Field actions

All fields were inspected from repository JSON, installed metadata, Local custom
fields/property setters and non-empty record counts in an internal
`FIELD_USAGE_MATRIX` (not committed; contains Local counts). Existing metadata
was kept where historical/external use could not be excluded.

| DocType.field | Action | Reason / evidence |
| --- | --- | --- |
| `SmartProcess Accounting Pair.credit_column` | `REMOVE_FROM_METADATA` (replaced by `credit_section`) | Layout-only Column Break; hiding it hid all credit fields and produced an empty «بدهکار» section in flow row editor. New `credit_section` Section Break keeps generic two-sided history and lets flow forms show only the active side. No data column. |
| `SmartProcess Accounting Pair.receipt_payer_exchange_rate` | `DEPRECATE` / `KEEP_HIDDEN` | Hidden legacy child field, cleared by `pair_sides.apply_row`; no active reader. Retained because historical/other-installation values cannot be excluded. |
| `SmartProcess Accounting Settings.enable_multi_currency_party_compatibility` | `KEEP_HIDDEN` (retired, inert) | Abandoned architecture metadata retained for old stored values/upgrade/external consumers; no runtime reader; regression test proves it cannot bypass currency validation. |
| `SmartProcess Accounting Settings.enable_templates` | `KEEP_HIDDEN` | Reserved readonly setting, no runtime reader/UI effect; hidden to remove unused presentation, metadata and stored value preserved. |
| `SmartProcess Accounting Settings.base_currency_rounding_tolerance` | `KEEP_HIDDEN` | Reserved, not used in calculation; hidden but preserved. |
| `SmartProcess Accounting Settings.monetary_display_precision`, `exchange_rate_display_precision` | `KEEP_HIDDEN` | Reserved display settings, no runtime reader; hidden with their section/column, metadata preserved. |
| `SmartProcess Accounting Document.receipt_payer_exchange_rate` | `SHOW_CONDITIONALLY` | Active foreign-currency header rate. Hidden when receiver currency equals Company default currency (rate unconditionally 1); mandatory clearly visible for foreign currency. Server value/precision unchanged. |
| `SmartProcess Accounting Document.settlement_section`, `settlement_summary` | `SHOW_CONDITIONALLY` | Hidden while `enable_payment_entry_settlement=0` and no historical settlement data; shown when enabled or when historical settlement data exists. Data never cleared. |
| `SmartProcess Accounting Document` settlement allocation fields | `KEEP` (conditional by mode) | Manual allocation remains conditional on `settlement_mode='Manual'`; historical data preserved. |
| `SmartProcess Accounting Pair.debit_*` / `credit_*` | `KEEP` | Required for canonical two-sided storage, legacy posting, native Journal Entry/Payment Entry, generic historical Payment display and conversion. Hidden/collapsed dynamically only where irrelevant. |
| `SmartProcess Accounting Pair` payer/receiver summary and mixed/weighted fields | `KEEP` | Used by List view formatters, filters, reports and audit display; technical fields stay hidden from normal input. |
| Optional banking fields (`tracking_number`, `transfer_reference`, `cheque_number`, `cheque_date`, `depositor_name`, `receipt_date`, `source_account_no`, `source_account_holder`, `source_bank`, `bank_reference`, `deposit_identifier`, `bank_name`, `target_account_no`, `target_account_holder`, `target_bank`, `details_note`) | `KEEP` / `MOVE_TO_OPTIONAL_SECTION` (already collapsible) | Preserve historical/business information. `tracking_number`/`bank_reference` feed settlement eligibility; others render in historical details or remain available. `bank_name` and `source_bank` are distinct stored concepts (labels clarified as «نام بانک» and «بانک مبدأ»); values are never merged. Details count as user content. |
| `SmartProcess Accounting Pair.company_amount` (`debit_company_amount`/`credit_company_amount`) | `KEEP`, default grid `SHOW_CONDITIONALLY` | Read-only base equivalent; default grid hides it when base currency duplicates Amount (saved user columns still respected); foreign rows keep it. |
| Retired DocTypes `SmartProcess Party Currency Account`, `SmartProcess Currency Conversion`, `SmartProcess Conversion Row` | `KEEP` (read-only history) | Tables, fields and throwing controllers retained; no write permissions; list UI removed. |
| All other document/pair/settings/conversion fields | `KEEP` | Active financial storage, calculations, technical helpers, reports, explorer, settlement or historical compatibility. |

## UI simplification summary

- Pair row editor uses side sections; Receipt/Transfer row side = credit,
  Payment row side = debit; the counter-side section is hidden instead of
  leaving an empty heading. The generic historical Payment form still renders
  both sides.
- Receipt/Payment/Transfer new forms: settlement controls hidden while disabled,
  base header rate hidden, default grid omits duplicate base-amount column.
- Optional details remain in the native collapsible `details_section` of the
  expanded row; no new optional inputs were added to the main grid.
- Netting keeps its dedicated fields and preview; conversion grids and preview
  remain server-calculated; no hidden required fields were introduced.
- Operation switching and placeholder cleanup now treat accounting values,
  payment fee and every optional banking/reference field as user content.

## Preserved and uncertain items

- Legacy posting infrastructure, native backend, Path A/Path B, conversions,
  settlement/Open Account, reports, Party Account Explorer, health checks,
  account master guard, posting/conversion guards, deletion and uninstall
  guards remain active and were not weakened.
- Public whitelisted APIs (including `get_foreign_side_count` and
  settlement/workbench APIs) were retained because external callers
  cannot be excluded from repository evidence alone.
- `config/desktop.py` and `config/docs.py` remain as standard Frappe app
  scaffolding.
- Historical `docs/archive/` proofs remain; `docs/handoff/` files are marked
  historical/superseded because their old DOM prototype notes are not current.
- Optional Pair details with no server reader are retained as historical
  business data (`receipt_date`, source/target account fields, `target_bank`,
  `details_note`); Local non-empty counts alone were not treated as proof.

## Retired multi-currency-per-account/party architecture

- **Removed runtime:** `party_currency_rules.py`, obsolete list UI scripts, lab
  overlay and lab writer-lock modules, any production reader of
  `enable_multi_currency_party_compatibility` (none existed; tests assert this).
- **Preserved historical/compatibility metadata:** `SmartProcess Party Currency
  Account` DocType/controller/table, hidden inert
  `enable_multi_currency_party_compatibility` setting, archived proof document,
  read/report-only permissions. Existing rows and tables stay untouched.
- **Active guarantees preserved:** `assert_account_matches_posted_currency`,
  `validate_party_ledger_currency`, `assert_one_currency_per_party`,
  `resolve_party_currency`, active default-account selection, native ERPNext
  currency validation, receivable currency guard, Account Master Guard,
  Shareholder/Intermediary currency-specific accounts, Receipt/Balance
  Conversion and Legitimate cross-currency transactions.
- **Regression proof:** `test_abandoned_multi_currency_cleanup.py` and updated
  `test_party_currency_rules.py` cover incompatible account currency, separate
  currency accounts, party restrictions, cross-currency conservation, inert
  retired flag, removed components and preserved retired read-only history; the
  full suite plus isolated clone/migrate fingerprint verifies upgrades preserve
  historical financial data.

## v1.3.2 removal: dedicated migration infrastructure

Removed because environment migration is a temporary external process (OpenClaw)
over standard ERPNext forms and APIs, not a permanent feature of the accounting app:

- DocType `SmartProcess Migration Mapping` (`smartprocess_migration_mapping/`)
- DocType `SmartProcess Migration Target` (`smartprocess_migration_target/`)
- `smartprocess_accounting/migration_registry.py` (`register_migration_source`,
  `record_migration_outcome`, `get_migration_source`, helpers/constants)
- `smartprocess_accounting/test_migration_registry.py`
- `docs/MIGRATION_REGISTRY.md` and current documentation references

Pre-removal Local check: both legacy tables existed and contained **0** rows; no
Custom Field, Property Setter, Report, Workspace/Sidebar/Print/Notification or
other metadata referenced them. Empty tables were not dropped; no financial or
audit data was removed. No replacement structure was added.

## Validation evidence (isolated sites only; Local data untouched until final sync)

- Full Python suite on an isolated restore of the Local v1.2.2 database migrated
  to v1.3.0: 77 modules, 1078 tests, 0 failures, 0 errors, 0 skipped (includes
  Hypothesis property tests).
- JavaScript suites: all 17 test files pass, including the receipt form,
  receipt UI, native rate fields, conversion and settlement tests.
- `compileall` and `tools/check_hardening_ast.py`: pass.
- Upgrade from the v1.2.2 restore: 0 unexpected snapshot differences; all
  financial table fingerprints identical; only DocType metadata changed.
- Upgrade from the archived v1.1.3 Local backup: `bench migrate` succeeded;
  existing financial row counts preserved (Receipt Conversion Leg 14 rows), new
  v1.2.x/v1.3.0 tables and the `source_voucher_type` column created empty, and
  the standard sidebar label synced. No financial data was rewritten.
- Clean install on a new site: app installed at version 1.3.0, two repeated
  `bench migrate` runs succeeded, removed runtime modules are absent, reserved
  settings are present but hidden, and retired tables exist empty.
- Browser checks on the isolated migrated site: RTL/Persian pages render; Receipt,
  Payment, Transfer and Netting forms show active-side rows, optional details
  and hidden base-rate/base-amount defaults; foreign currency shows the header
  rate; optional-only rows keep operation-switch confirmation; historical
  settlement controls are visible when data exists; settings reserved fields are
  hidden; list pagination past 100 rows works; conversion forms, Party Account
  Explorer and Settlement Workbench load without application errors.
