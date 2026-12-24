# Migration and source-transfer registry (1.2.2)

`SmartProcess Migration Mapping` and its child table `SmartProcess Migration Target` record the stable audit relationship between one source event and one or more ERPNext target documents. The registry only records source identity, content hash, status/error and target references. It does **not** import, create, convert or modify business documents.

## Identity and idempotency

The unique database key is `idempotency_key`, a SHA-256 digest computed by the server from the complete source identity:

`source_system (case-folded, whitespace-normalized)`, `source_company`, `source_doctype`, `source_document_id`, `source_revision`, `source_row_id`.

- `source_company` is always part of the key.
- `source_system` is stored as supplied, while `source_system_normalized` and the key use the normalized value, so `Sepidar`, `sepidar` and ` Sepidar ` refer to the same system.
- `source_revision` and `source_row_id` separate amended versions and child rows; each version/row is its own immutable mapping record.
- `source_row_id` defaults to `HEADER`.
- Repeating the same source identity, payload hash and target set returns the existing mapping (`created: false`) without changing it (including `modified`).
- Repeating the same identity with a different payload hash or target set raises a content-drift error and leaves the existing record unchanged.
- A unique index on `idempotency_key` prevents duplicates at database level. `register_migration_source` also serializes concurrent requests for one key with a MariaDB advisory lock, then confirms the existing row.

## Content hash

`source_hash` is required and is either supplied as a 64-character lowercase SHA-256 hex digest or computed by the API from `source_payload`. A JSON string payload is parsed so key order does not change the hash. When both are supplied, they must match.

## Status, error and immutability

- `migration_status`: `PENDING`, `IN_PROGRESS`, `INSERTED`, `VALIDATED`, `FAILED`, `EXCLUDED`, `ARCHIVED`
- `validation_status`: `PENDING`, `PASSED`, `FAILED`, `WAIVED`
- `exception_reason` stores the reason/error for failed, waived or excluded records.
- `INSERTED` and `VALIDATED` require at least one existing target row.
- Identity, content, batch and target rows are immutable after insert. Only `record_migration_outcome` can change the three outcome fields; direct form/API edits are rejected. Deletion is rejected and not granted to any role.
- Source and target DocTypes that are generated ledger/posting artefacts (`GL Entry`, `Payment Ledger Entry`, `Advance Payment Ledger Entry`, `Stock Ledger Entry`, `SmartProcess Accounting Posting`, `SmartProcess Native Posting Link`) are rejected so system-generated documents are regenerated rather than reimported.

## Standard APIs

All APIs are POST-only whitelisted methods in `smartprocess_erpnext_accounting.smartprocess_accounting.migration_registry`; they use standard DocType permissions:

- `register_migration_source(...)` — create or confirm one mapping. Requires create permission; Accounts Manager and System Manager have it.
- `record_migration_outcome(name=..., idempotency_key=..., migration_status=..., validation_status=..., exception_reason=...)` — update outcome fields only. Requires write permission.
- `get_migration_source(name=..., idempotency_key=...)` — read one mapping with targets. Requires read permission.

Accounts User and Auditor are read-only; no role has delete permission. Direct controller inserts also compute the key and validate the same rules.

## Scope and limits

- The registry is metadata only. A migration harness must create target documents through normal ERPNext workflows and then register the mapping.
- There is no real PRE/Sepidar transfer, no source-system connector, no automatic reconciliation and no automatic conversion of historical documents.
- Schema sync (`bench migrate`) is required on an upgraded site to create the two DocTypes and the unique index.
- Existing v1.2.1 historical PLE discrepancies are not repaired or rewritten; see `docs/ACCOUNTING_INTEGRITY.md`.
