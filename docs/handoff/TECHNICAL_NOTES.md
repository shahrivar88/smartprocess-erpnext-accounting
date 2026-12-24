# Technical Notes — v1.3.0

This note describes the current conversion and receipt implementation. Older
handoff notes that named `refreshConversionValue`, `mountNumberControl`,
`payer_conversion_html` or in-cell native control relocation describe a retired
prototype and were removed in v1.3.0.

## Receipt / Payment / Transfer row editor

- `SmartProcess Accounting Pair` has two side sections: `debit_section` and
  `credit_section`. Flow forms show only the active row side under the label
  «اطلاعات حساب و مبلغ»; the header side section is hidden, so no empty
  «بدهکار» heading remains in the expanded row editor.
- The generic two-sided display for historical Payment documents without
  `receipt_payer_account` still shows both sections.
- Optional banking/reference fields live in the collapsible `details_section`.
  `bank_name` (نام بانک) and `source_bank` (بانک مبدأ) are distinct stored
  business values and are not merged.
- Any accounting value, payment fee or optional row detail counts as user
  content. A populated row is neither dropped as a placeholder nor cleared by
  an operation switch without confirmation.
- Base-currency exchange-rate fields are hidden on the header and omitted from
  the default grid; a saved user column layout that explicitly includes a
  column is preserved. Base-currency Base Amount is omitted from the default
  grid because it duplicates Amount, while saved user preferences still win.

## Conversion forms

- Both Receipt and Balance conversion forms use server previews. They never
  compute a final rate or target amount on the client.
- Receipt mode uses independent `payer_rows` and `receiver_rows` grids;
  Balance mode uses one `balance_targets` grid and keeps `legs` as the
  server-owned allocation audit table.
- `preview_target_amounts` and `preview_conversion_sides` return the server
  target amounts; requests are guarded by per-document request counters and
  document identity checks (`frm.doc` replacement on reload is covered).
- Balance mode still supports legacy single-target drafts through the
  backfill into one destination row; submitted and cancelled history is never
  rewritten.
- A Base target currency is rejected by the server; target rate input is kept
  for foreign target currencies only. No currency pair is hard-coded.

## Settlement controls

- `enable_payment_entry_settlement` remains off by default and Open Account
  stays the default. While disabled, settlement inputs are hidden on new flow
  forms. Historical documents that carry settlement data keep the section
  visible for reading; stored values are never cleared by hiding.

## GL vs PLE and source eligibility

- Receipt mode needs a real submitted source Receipt and a `source_posting` on
  each consumed leg.
- Balance normal mode builds legs from eligible open items; SmartProcess
  Payment postings and eligible native open items are supported. Off-balance
  uses `OFF_BALANCE_PAIR` and an empty posting
  (`receipt_conversion_source.py`, `balance_conversion.py`).
- Outstanding policy: convertible amount is min(|GL balance|, sum of eligible
  open PLE), not raw GL alone.
- Conversion cancel restores the convertible remainder for normal mode.

## Test language

- Python fixture suites assert English source messages and pin
  `frappe.local.lang = "en"` in conversion modules when needed; accounting
  code is unchanged.

## Environment

- On Local, `bench build` is unnecessary while `developer_mode` is on; a hard
  reload picks up mounted doctype JS. Public assets still carry content-based
  `?v=` fingerprints from `hooks.py`.
