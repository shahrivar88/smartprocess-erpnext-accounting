"""Idempotent migration/source-transfer registry tests.

The registry records source identity, canonical content hash, status/error and
one-to-many target references. It never imports or modifies business documents.
All site tests roll back; the real concurrency test removes only its own
non-financial scratch mapping rows.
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

from smartprocess_erpnext_accounting.smartprocess_accounting import migration_registry as registry
from smartprocess_erpnext_accounting.smartprocess_accounting.doctype.smartprocess_accounting_document.v2_test_support import (
	V2IntegrationTestCase,
)

DOCTYPE = registry.DOCTYPE
TARGET_DOCTYPE = registry.TARGET_DOCTYPE


class TestMigrationRegistry(V2IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self._savepoint = f"sp_migration_registry_test_{frappe.generate_hash(length=8)}"
		frappe.db.savepoint(self._savepoint)
		self.todo1 = self._todo("Migration target one")
		self.todo2 = self._todo("Migration target two")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point=self._savepoint)
		super().tearDown()

	def _todo(self, description):
		return frappe.get_doc(
			{"doctype": "ToDo", "description": f"{description} {frappe.generate_hash(length=8)}", "status": "Open"}
		).insert().name

	def _targets(self):
		return [
			{"target_doctype": "ToDo", "target_document_id": self.todo1},
			{
				"target_doctype": "ToDo",
				"target_document_id": self.todo2,
				"parent_target_id": self.todo1,
			},
		]

	def _register(self, **overrides):
		values = {
			"source_system": "Sepidar",
			"source_company": "SmartProcess",
			"source_doctype": "Sales Invoice",
			"source_document_id": "SI-05-00001",
			"source_revision": "SI-05-00001",
			"source_row_id": "HEADER",
			"source_payload": {"grand_total": 100, "currency": "IRR", "items": [{"row": 1, "amount": 100}]},
			"migration_batch": "B-2027-01-15-01",
			"migration_status": "INSERTED",
			"validation_status": "PENDING",
			"targets": self._targets(),
		}
		values.update(overrides)
		return registry.register_migration_source(**values)

	def test_register_one_to_many_targets_and_idempotent_rerun(self):
		first = self._register()
		self.assertTrue(first["created"])
		self.assertEqual(first["source_system_normalized"], "sepidar")
		self.assertEqual(first["idempotency_key"], registry.compute_idempotency_key(
			"Sepidar", "SmartProcess", "Sales Invoice", "SI-05-00001", "SI-05-00001", "HEADER"
		))
		self.assertEqual(first["source_hash"], registry.canonical_payload_hash(
			{"grand_total": 100, "currency": "IRR", "items": [{"row": 1, "amount": 100}]}
		))
		self.assertEqual(len(first["targets"]), 2)
		self.assertEqual({row["target_document_id"] for row in first["targets"]}, {self.todo1, self.todo2})
		self.assertEqual(frappe.db.count(DOCTYPE), 1)
		self.assertEqual(frappe.db.count(TARGET_DOCTYPE, {"parent": first["name"]}), 2)
		modified = frappe.db.get_value(DOCTYPE, first["name"], "modified")

		# Case/whitespace variant of source system, reordered payload keys and
		# reordered targets are the same event and must not create or update anything.
		reordered_payload = '{"currency":"IRR","items":[{"amount":100,"row":1}],"grand_total":100}'
		second = self._register(
			source_system="  SEPIDAR ",
			source_company="  SmartProcess  ",
			source_payload=reordered_payload,
			validation_status="PASSED",
			targets=list(reversed(self._targets())),
		)
		self.assertFalse(second["created"])
		self.assertEqual(second["name"], first["name"])
		self.assertEqual(second["idempotency_key"], first["idempotency_key"])
		self.assertEqual(second["source_hash"], first["source_hash"])
		self.assertEqual(second["validation_status"], "PENDING", "idempotent rerun must not update stored fields")
		self.assertEqual(second["source_system_normalized"], "sepidar")
		self.assertEqual(frappe.db.count(DOCTYPE), 1)
		self.assertEqual(frappe.db.count(TARGET_DOCTYPE, {"parent": first["name"]}), 2)
		self.assertEqual(frappe.db.get_value(DOCTYPE, first["name"], "modified"), modified)

		by_hash = self._register(source_payload=None, source_hash=first["source_hash"])
		self.assertFalse(by_hash["created"])
		self.assertEqual(by_hash["name"], first["name"])

	def test_content_drift_and_target_change_are_rejected_without_mutation(self):
		created = self._register()
		with self.assertRaisesRegex(frappe.ValidationError, "Content drift|مغایرت محتوای منبع"):
			self._register(source_payload={"grand_total": 101, "currency": "IRR", "items": [{"row": 1, "amount": 101}]})
		with self.assertRaisesRegex(frappe.ValidationError, "Content drift|مغایرت محتوای منبع"):
			self._register(targets=[{"target_doctype": "ToDo", "target_document_id": self.todo1}])
		doc = frappe.get_doc(DOCTYPE, created["name"])
		self.assertEqual(doc.source_hash, created["source_hash"])
		self.assertEqual(frappe.db.count(DOCTYPE), 1)
		self.assertEqual(frappe.db.count(TARGET_DOCTYPE, {"parent": created["name"]}), 2)

	def test_source_company_is_part_of_the_unique_key(self):
		first = self._register()
		other = self._register(source_system="PRE", source_company="Other Company")
		self.assertTrue(other["created"])
		self.assertNotEqual(other["idempotency_key"], first["idempotency_key"])
		self.assertEqual(frappe.db.count(DOCTYPE), 2)
		same_other = self._register(source_system="pre", source_company="Other Company")
		self.assertFalse(same_other["created"])
		self.assertEqual(same_other["name"], other["name"])
		self.assertEqual(frappe.db.count(DOCTYPE), 2)

	def test_revision_and_row_identity_keep_amended_and_child_history(self):
		base = self._register()
		amended = self._register(source_revision="SI-05-00001-A", source_document_id="SI-05-00001-A")
		child = self._register(source_revision="SI-05-00001", source_row_id="row 1")
		self.assertEqual(len({base["idempotency_key"], amended["idempotency_key"], child["idempotency_key"]}), 3)
		self.assertEqual(frappe.db.count(DOCTYPE), 3)
		base_doc = frappe.get_doc(DOCTYPE, base["name"])
		self.assertEqual(base_doc.source_revision, "SI-05-00001")
		self.assertEqual(base_doc.source_row_id, "HEADER")
		self.assertEqual(frappe.db.count(TARGET_DOCTYPE, {"parent": base["name"]}), 2)
		self.assertTrue(amended["created"] and child["created"])

	def test_status_outcome_api_and_immutable_identity(self):
		created = self._register(migration_status="PENDING", validation_status="PENDING", targets=[])
		self.assertEqual(created["targets"], [])
		updated = registry.record_migration_outcome(
			name=created["name"],
			migration_status="FAILED",
			validation_status="FAILED",
			exception_reason="missing source export",
		)
		self.assertEqual(updated["migration_status"], "FAILED")
		self.assertEqual(updated["validation_status"], "FAILED")
		self.assertEqual(updated["exception_reason"], "missing source export")
		by_key = registry.record_migration_outcome(
			idempotency_key=created["idempotency_key"],
			migration_status="EXCLUDED",
			exception_reason="archived in source",
		)
		self.assertEqual(by_key["migration_status"], "EXCLUDED")
		self.assertEqual(by_key["exception_reason"], "archived in source")

		doc = frappe.get_doc(DOCTYPE, created["name"])
		doc.exception_reason = "direct edit"
		with self.assertRaisesRegex(frappe.ValidationError, "immutable|API"):
			doc.save()
		doc = frappe.get_doc(DOCTYPE, created["name"])
		doc.source_hash = "0" * 64
		with self.assertRaisesRegex(frappe.ValidationError, "immutable|API"):
			doc.save()
		with self.assertRaisesRegex(frappe.ValidationError, "permanent audit records"):
			frappe.delete_doc(DOCTYPE, created["name"], ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			registry.record_migration_outcome(name=created["name"], migration_status="BOGUS")
		with self.assertRaises(frappe.ValidationError):
			registry.record_migration_outcome(name="missing-mapping", migration_status="VALIDATED")

	def test_system_generated_documents_are_not_imported_or_targeted(self):
		for system_doctype in sorted(registry.SYSTEM_GENERATED_DOCTYPES):
			with self.subTest(source_doctype=system_doctype):
				with self.assertRaisesRegex(frappe.ValidationError, "System-generated|تولیدشده توسط سیستم"):
					self._register(source_doctype=system_doctype)
				with self.assertRaisesRegex(frappe.ValidationError, "System-generated|تولیدشده توسط سیستم"):
					self._register(
						source_document_id=f"target-{system_doctype}",
						targets=[{"target_doctype": system_doctype, "target_document_id": "ANY"}],
					)
		with self.assertRaisesRegex(frappe.ValidationError, "System-generated|تولیدشده توسط سیستم"):
			frappe.get_doc(
				{
					"doctype": DOCTYPE,
					"source_system": "Sepidar",
					"source_company": "SmartProcess",
					"source_doctype": "GL Entry",
					"source_document_id": "GL-1",
					"source_hash": "a" * 64,
					"migration_status": "EXCLUDED",
				}
			).insert()

	def test_targets_and_hash_validation(self):
		with self.assertRaisesRegex(frappe.ValidationError, "At least one target|حداقل یک مقصد"):
			self._register(targets=[])
		with self.assertRaisesRegex(frappe.ValidationError, "does not exist|یافت نشد"):
			self._register(
				source_document_id="missing-target",
				targets=[{"target_doctype": "ToDo", "target_document_id": "NO-SUCH-TODO"}],
			)
		with self.assertRaises(frappe.ValidationError):
			self._register(
				source_document_id="duplicate-target",
				targets=[
					{"target_doctype": "ToDo", "target_document_id": self.todo1},
					{"target_doctype": "ToDo", "target_document_id": self.todo1},
				],
			)
		with self.assertRaisesRegex(frappe.ValidationError, "SHA-256"):
			self._register(source_document_id="bad-hash", source_hash="not-a-hash")
		good = registry.canonical_payload_hash({"a": 1})
		with self.assertRaisesRegex(frappe.ValidationError, "does not match"):
			self._register(source_document_id="mismatch-hash", source_hash=good)
		with self.assertRaisesRegex(frappe.ValidationError, "Source Payload or Source Hash"):
			self._register(source_document_id="no-content", source_payload=None, source_hash=None)
		# A FAILED/EXCLUDED record may be saved before a target exists, with its error.
		failed = self._register(
			source_document_id="failed-row",
			migration_status="FAILED",
			validation_status="FAILED",
			exception_reason="pending DN (logistics)",
			targets=[],
		)
		self.assertEqual(failed["exception_reason"], "pending DN (logistics)")
		self.assertEqual(failed["migration_status"], "FAILED")

	def test_direct_controller_insert_computes_key_and_hash_validation(self):
		payload_hash = registry.canonical_payload_hash({"x": 1})
		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"source_system": "Manual",
				"source_company": "SmartProcess",
				"source_doctype": "Sales Invoice",
				"source_document_id": "MANUAL-1",
				"source_hash": payload_hash,
				"migration_status": "PENDING",
				"validation_status": "PENDING",
			}
		).insert()
		self.assertEqual(
			doc.idempotency_key,
			registry.compute_idempotency_key("Manual", "SmartProcess", "Sales Invoice", "MANUAL-1", "", "HEADER"),
		)
		self.assertEqual(doc.source_system_normalized, "manual")
		self.assertEqual(doc.source_row_id, "HEADER")

	def test_permissions_are_enforced_by_standard_roles(self):
		created = self._register()
		user = self.create_user(["Accounts User"])
		auditor = self.create_user(["Auditor"])
		manager = self.create_user(["Accounts Manager"])
		frappe.set_user(user)
		self.assertEqual(registry.get_migration_source(idempotency_key=created["idempotency_key"])["name"], created["name"])
		with self.assertRaises(frappe.PermissionError):
			self._register(source_document_id="user-denied")
		with self.assertRaises(frappe.PermissionError):
			registry.record_migration_outcome(name=created["name"], migration_status="VALIDATED")
		frappe.set_user(auditor)
		self.assertEqual(registry.get_migration_source(name=created["name"])["name"], created["name"])
		with self.assertRaises(frappe.PermissionError):
			self._register(source_document_id="auditor-denied")
		frappe.set_user(manager)
		manager_record = self._register(source_document_id="manager-allowed")
		self.assertTrue(manager_record["created"])
		updated = registry.record_migration_outcome(
			name=manager_record["name"], migration_status="VALIDATED", validation_status="PASSED"
		)
		self.assertEqual(updated["migration_status"], "VALIDATED")
		frappe.set_user("Administrator")


class TestMigrationRegistryRealConcurrency(V2IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self._savepoint = f"sp_migration_race_{frappe.generate_hash(length=8)}"
		frappe.db.savepoint(self._savepoint)
		self.workdir = Path(tempfile.mkdtemp(prefix="sp-migration-race-"))
		self.ready_dir = self.workdir / "ready"
		self.ready_dir.mkdir()
		self.release = self.ready_dir / "release"
		self.source_id = f"CONC-{frappe.generate_hash(length=10)}"
		self.idempotency_key = registry.compute_idempotency_key(
			"Sepidar", "SmartProcess", "Sales Invoice", self.source_id, "", "HEADER"
		)

	def tearDown(self):
		try:
			subprocess.run(
				[
					sys.executable,
					"-c",
					MIGRATION_WORKER_PREAMBLE
					+ f"""
rows = frappe.get_all("{DOCTYPE}", filters={{"idempotency_key": {self.idempotency_key!r}}}, pluck="name")
for row in rows:
    frappe.db.sql("delete from `tab{TARGET_DOCTYPE}` where parent=%s", (row,))
if rows:
    frappe.db.sql("delete from `tab{DOCTYPE}` where name in %s", (rows,))
frappe.db.commit()
frappe.destroy()
""",
				],
				cwd=str(self._bench_root()),
				timeout=60,
				check=False,
			)
		finally:
			shutil.rmtree(self.workdir, ignore_errors=True)
			frappe.db.rollback(save_point=self._savepoint)
			super().tearDown()

	def _bench_root(self) -> Path:
		for parent in Path(frappe.get_app_path("frappe")).resolve().parents:
			if (parent / "sites").is_dir():
				return parent
		return Path.cwd()

	def _start_worker(self, number):
		result = self.workdir / f"worker-{number}.json"
		script = (
			MIGRATION_WORKER_PREAMBLE
			+ f"""
ready = os.path.join(os.environ["SP_READY_DIR"], "ready-{number}")
open(ready, "w").write("1")
deadline = time.time() + 20
while not os.path.exists(os.path.join(os.environ["SP_READY_DIR"], "release")):
    if time.time() > deadline:
        raise RuntimeError("timed out waiting for race barrier")
    time.sleep(0.02)
result = register_migration_source(
    source_system="Sepidar",
    source_company="SmartProcess",
    source_doctype="Sales Invoice",
    source_document_id={self.source_id!r},
    source_payload={{"amount": 123, "currency": "IRR"}},
    migration_status="PENDING",
    validation_status="PENDING",
    targets=[],
)
frappe.db.commit()
with open({str(result)!r}, "w", encoding="utf-8") as handle:
    json.dump(result, handle)
frappe.destroy()
"""
		)
		env = os.environ.copy()
		env["SP_READY_DIR"] = str(self.ready_dir)
		env.setdefault("SP_ALLOW_ACCOUNTING_FIXTURES", "1")
		return subprocess.Popen([sys.executable, "-c", script], cwd=str(self._bench_root()), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

	def test_two_real_connections_create_exactly_one_mapping(self):
		workers = [self._start_worker(1), self._start_worker(2)]
		deadline = time.time() + 20
		while not all((self.ready_dir / f"ready-{n}").exists() for n in (1, 2)):
			if time.time() > deadline:
				for process in workers:
					process.kill()
				raise AssertionError("workers did not reach the race barrier")
			time.sleep(0.02)
		self.release.write_text("go")
		for process in workers:
			stdout, stderr = process.communicate(timeout=60)
			self.assertEqual(process.returncode, 0, f"worker failed: {stdout} {stderr}")
		results = [
			json.loads((self.workdir / f"worker-{n}.json").read_text(encoding="utf-8"))
			for n in (1, 2)
		]
		self.assertEqual({row["name"] for row in results}, {results[0]["name"]})
		self.assertEqual(sorted(row["created"] for row in results), [False, True])
		self.assertEqual(self._count_in_fresh_connection(), 1)

	def _count_in_fresh_connection(self):
		script = (
			MIGRATION_WORKER_PREAMBLE
			+ f"""
result = frappe.db.count("{DOCTYPE}", {{"idempotency_key": {self.idempotency_key!r}}})
print("COUNT=" + str(result))
frappe.destroy()
"""
		)
		completed = subprocess.run(
			[sys.executable, "-c", script],
			cwd=str(self._bench_root()),
			timeout=60,
			capture_output=True,
			text=True,
			check=True,
		)
		line = next(line for line in completed.stdout.splitlines() if line.startswith("COUNT="))
		return int(line.split("=", 1)[1])


MIGRATION_WORKER_PREAMBLE = """
import json, os, sys, time
import frappe
frappe.init(site=os.environ.get("SP_TEST_SITE", "erp.local"), sites_path="sites")
frappe.connect()
frappe.flags.in_test = True
frappe.set_user("Administrator")
from smartprocess_erpnext_accounting.smartprocess_accounting.migration_registry import register_migration_source
"""
