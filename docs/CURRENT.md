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

## Accounting rules

- ERPNext GL is the only ledger.
- One Account accepts only `Account.account_currency`.
- Separate Accounts with different currencies remain valid.
- The app does not create a parallel balance store.
- The app does not edit Frappe or ERPNext core.

## Retired, kept for compatibility

- `SmartProcess Currency Conversion` and `SmartProcess Conversion Row`
- `SmartProcess Party Currency Account`
- Hidden setting `enable_multi_currency_party_compatibility`
- Executed patches and legacy contract tests

These paths reject new writes. Their tables stay in place.

## Documents

| File | Role |
|---|---|
| `docs/CURRENT.md` | Current product map |
| `docs/handoff/` | Agent transfer pack (status, UI OPEN bugs, test recipes) |
| `docs/v2/` | Design contracts still in force, with status notes |
| `docs/archive/` | Cancelled proofs and obsolete drafts |
| `docs/ROLLBACK.md` | Uninstall and restore |
| `docs/v2/MIGRATION_AND_ROLLBACK.md` | Migration policy |
| `docs/cross-app-impact-standard.md` | Cross-app settings contract |

For the next agent: start at `docs/handoff/NEXT_AGENT_INSTRUCTIONS.md`. Balance UI OPEN items in `docs/handoff/UI_DESIGN_AND_BUGS.md` override older PASS claims.
