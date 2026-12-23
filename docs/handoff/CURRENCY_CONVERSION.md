# Currency Conversion

DocType: `SmartProcess Receipt Conversion`. Primary code under `smartprocess_accounting/`.

## Modes

### 1. From Document (`conversion_mode = Receipt`)

- The stored `conversion_mode` value stays `Receipt` for backward compatibility.
- User picks `source_receipt` (label «سند مبدأ») and `target_currency`. The source may be a submitted **Receipt**, **Payment** or **Transfer**; drafts and cancelled documents are rejected.
- Server loads convertible Receiver/Payer legs (`get_conversion_legs`). Receiver is the Pair debit side, Payer the credit side, for all three operations.
- UI: one standard Frappe Grid (`legs` child table) with row numbers, checkbox, Add/Delete in Draft, row details and column settings.
- One source row side may appear on several Legs: the sum of its conversion amounts is checked against the remaining amount. The main row and fee are identified by the Pair side amount and party, not by account name; a Payment fee is excluded from the payer capacity.
- Submit locks the source document, consumes remaining amounts, and posts GL/PLE. Legacy sources keep `against_voucher` on the source posting; native sources post a native `Journal Entry` through the link records and source detail tokens.
- Common rate option exists only in From Document mode.

### 2. From Balance — normal (`conversion_mode = Balance`, `off_balance_conversion = 0`)

- User picks source Party Type / Party / Account (company currency).
- `get_balance_summary` returns `as_of_balance`, `balance_side`, `max_convertible`, optional target suggestion.
- Direction of posting follows the balance side / allocated source legs (not free user choice).
- Amount must be `> 0` and `<= max_convertible`.
- FIFO allocation over eligible open items (`_allocate` in `balance_conversion.py`).
- Eligible sources today: SmartProcess **Receipt**, **Payment** and **Transfer** posting units with a clear single source row, plus native `Payment Entry`/`Journal Entry` open items linked through `SmartProcess Native Posting Link` when the native backend is enabled (`balance_conversion_sources.py`). Expense and Income sides are excluded from source conversion.
- **Not eligible (max contribution 0):** ambiguous multi-row postings, mixed native/legacy conversion sources, opposite-side open amounts, and native vouchers created outside the SmartProcess posting flow with no link records.

### 3. From Balance — off-balance (`off_balance_conversion = 1`)

- No consumption of prior open items; no `source_posting`.
- User must set `off_balance_side`: stored `Debit` or `Credit`.
- Hard rule (do not change storage values):

| UI label | Stored | Source GL side | Target GL side |
|---|---|---|---|
| مقصد بدهکار | `Debit` | Credit | Debit |
| مقصد بستانکار | `Credit` | Debit | Credit |

- Code: `_off_balance_source` → `side=RECEIVER` if choice `Debit` else `PAYER`; pair `OFF_BALANCE_PAIR`.
- Cap `max_convertible` is not enforced. Balance display is informational (`_display_picture` may return `None` on ledger read errors without blocking off-balance post).

## Keys and consumption

- Unique consumption key: `(source_posting, source_pair, source_side)`.
- Receipt mode and Balance mode must never double-consume the same remainder.
- Active submitted conversions that consume a source block conflicting submits and source cancellation (`assert_no_active_conversions`).

## Fields (Balance header)

Important DocType fields (`smartprocess_receipt_conversion.json`):

- Source: `source_party_type`, `source_party`, `source_account`
- Amounts: `as_of_balance`, `balance_side`, `max_convertible`, `conversion_amount`, `target_rate`, `target_amount`
- Destination: `target_party_type`, `target_party`, `target_account`, `target_currency`
- Flags: `off_balance_conversion`, `off_balance_side`
- HTML hosts: `receiver_conversion_html`, `payer_conversion_html`
- Section: `balance_target_section` (hidden; the native destination Links are moved into table 2 by `balance_form.js`)

## APIs

| Method | Use |
|---|---|
| `balance_conversion_api.get_balance_summary` | Balance panel numbers |
| `receipt_conversion_api.preview_target_amounts` | Live `amount / rate` preview |
| `receipt_conversion_api.make_receipt_conversion` | Receipt-mode factory |
| `receipt_conversion_api.get_conversion_legs` | Receipt-mode grid load |

## Submit / Cancel

- Validate rebuilds legs; submit posts via shared posting pipeline.
- Cancel restores convertible amounts for normal paths; keeps cancelled Conversion as audit history.
- Receipt, Payment and Transfer documents consumed by conversion stay cancel-locked (`smartprocess_accounting_document.py`).

## Known product limits (by design)

- Linked native Journal Entry open items are convertible in normal Balance mode when the native backend is enabled; unlinked manual Journal Entries stay excluded.
- Linked native Payment Entry settlement Receipts are convertible in Balance mode when the native backend is enabled; legacy unlinked Payment Entries stay excluded.
- Balance posting date: today-only (server validation).
