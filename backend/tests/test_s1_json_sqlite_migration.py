"""S1 JSON→SQLite store migration foundations (PR-08 / §18.3 launch slice).

Covers:

1. migration_000 inventory is read-only (source stamps unchanged)
2. backup copies files + MANIFEST; originals intact
3. tasks.json → AdmissionStore preserves ids; idempotent re-run
4. unsafe/corrupt rows quarantine; readable history preserved
5. crash/resume mid-import (partial then complete → no dupes)
6. dual-read prefers SQLite after import, falls back to JSON
7. effect ledger import into migration DB; source unchanged
8. conversation outbox noted as process-local (no fake file migration)
9. WAL + schema on migration DB; reopen durability

Does **not** claim S1 Go, product writer cutover, chat-log migration,
always-on graph_checkpoint, leap, or Actions.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path


def _write_tasks(root: Path, tasks: list[dict]) -> Path:
    path = root / "memory" / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"tasks": tasks}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def _write_ledger(root: Path, rows: list[dict]) -> Path:
    path = root / "effects" / "ledger.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows)
    if body:
        body += "\n"
    path.write_text(body, encoding="utf-8")
    return path


def _stamp(path: Path) -> tuple[int, int, str]:
    from runtime.store_migration import _sha256_file

    st = path.stat()
    return int(st.st_mtime_ns), int(st.st_size), _sha256_file(path)


class Migration000InventoryTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_inventory_read_only_and_outbox_note(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tasks = _write_tasks(
                root,
                [
                    {
                        "id": "tsk_a",
                        "goal": "patch",
                        "status": "active",
                        "owner": "prometheus",
                        "chat_id": "c1",
                    }
                ],
            )
            ledger = _write_ledger(
                root,
                [
                    {
                        "id": "e1",
                        "idempotency_key": "ik-1",
                        "channel": "google",
                        "operation": "send",
                        "status": "succeeded",
                    }
                ],
            )
            before_t = _stamp(tasks)
            before_l = _stamp(ledger)
            report = inventory_json_stores(root)
            self.assertEqual(report.migration_step, "migration_000")
            kinds = {f.kind: f for f in report.files}
            self.assertTrue(kinds["tasks"].exists)
            self.assertEqual(kinds["tasks"].record_count, 1)
            self.assertTrue(kinds["effect_ledger"].exists)
            self.assertEqual(kinds["effect_ledger"].record_count, 1)
            self.assertFalse(kinds["pending_approvals"].exists)
            self.assertFalse(report.conversation_outbox.get("durable_file"))
            self.assertIn("process-local", report.conversation_outbox.get("implementation", ""))
            self.assertIn(
                "conversation_outbox_store",
                report.conversation_outbox.get("sqlite_store", ""),
            )
            self.assertEqual(_stamp(tasks), before_t)
            self.assertEqual(_stamp(ledger), before_l)
            self.assertTrue(report.checksum)

    def test_backup_copies_without_mutating_source(self) -> None:
        from runtime.store_migration import backup_json_stores, run_migration_000

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "data"
            root.mkdir()
            tasks = _write_tasks(
                root,
                [{"id": "tsk_b", "goal": "x", "status": "complete", "owner": "local"}],
            )
            before = _stamp(tasks)
            backup = Path(td) / "backup"
            manifest = backup_json_stores(root, backup)
            self.assertEqual(manifest["migration_step"], "migration_000")
            self.assertTrue((backup / "MANIFEST.json").is_file())
            self.assertTrue((backup / "memory" / "tasks.json").is_file())
            self.assertEqual(_stamp(tasks), before)
            out = run_migration_000(
                root,
                backup_dir=Path(td) / "backup2",
                migration_db=Path(td) / "mig.sqlite",
            )
            self.assertTrue(out["ok"])
            self.assertTrue(out["run_id"].startswith("mig_"))


class Migration001TaskImportTests(unittest.TestCase):
    def tearDown(self) -> None:
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.store_migration import close_all_for_tests

        clear_admission_stores_for_tests()
        close_all_for_tests()

    def test_import_preserves_ids_and_is_idempotent(self) -> None:
        from runtime.admission_store import AdmissionStore
        from runtime.store_migration import import_legacy_tasks

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = _write_tasks(
                root,
                [
                    {
                        "id": "tsk_keep",
                        "goal": "Search memory",
                        "status": "active",
                        "owner": "prometheus",
                        "chat_id": "chat_9",
                        "run_id": "run_1",
                        "version": 3,
                    },
                    {
                        "id": "tsk_done",
                        "goal": "done already",
                        "status": "complete",
                        "owner": "local",
                    },
                ],
            )
            before = _stamp(path)
            store = AdmissionStore(root / "admission.sqlite")
            try:
                first = import_legacy_tasks(path, admission=store, enqueue_outbox=False)
                self.assertEqual(first.imported, 2)
                self.assertEqual(first.deduped, 0)
                self.assertEqual(first.quarantined, 0)
                self.assertTrue(first.source_unchanged)
                row = store.get_task("tsk_keep")
                self.assertIsNotNone(row)
                assert row is not None
                self.assertEqual(row["id"], "tsk_keep")
                self.assertEqual(row["status"], "running")
                self.assertEqual(row["spec"]["idempotency_key"], "legacy:task:tsk_keep")
                self.assertEqual(row["spec"]["conversation_id"], "chat_9")
                second = import_legacy_tasks(path, admission=store, enqueue_outbox=False)
                self.assertEqual(second.imported, 0)
                self.assertEqual(second.deduped, 2)
                self.assertEqual(_stamp(path), before)
            finally:
                store.close()

    def test_unsafe_status_quarantined(self) -> None:
        from runtime.admission_store import AdmissionStore
        from runtime.store_migration import MigrationStore, import_legacy_tasks

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = _write_tasks(
                root,
                [
                    {"id": "tsk_ok", "goal": "ok", "status": "pending", "owner": "local"},
                    {"id": "tsk_bad", "goal": "bad", "status": "unknown", "owner": "local"},
                    {"goal": "no id", "status": "active"},
                ],
            )
            admission = AdmissionStore(root / "admission.sqlite")
            migration = MigrationStore(root / "mig.sqlite")
            try:
                result = import_legacy_tasks(
                    path, admission=admission, migration=migration, enqueue_outbox=False
                )
                self.assertEqual(result.imported, 1)
                self.assertEqual(result.quarantined, 2)
                self.assertIsNotNone(admission.get_task("tsk_ok"))
                self.assertIsNone(admission.get_task("tsk_bad"))
                self.assertTrue(result.source_unchanged)
            finally:
                admission.close()
                migration.close()

    def test_crash_resume_no_dupes(self) -> None:
        from runtime.admission_store import AdmissionStore
        from runtime.store_migration import import_legacy_tasks

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = _write_tasks(
                root,
                [
                    {"id": "tsk_1", "goal": "one", "status": "active", "owner": "a"},
                    {"id": "tsk_2", "goal": "two", "status": "active", "owner": "a"},
                    {"id": "tsk_3", "goal": "three", "status": "blocked", "owner": "a"},
                ],
            )
            store = AdmissionStore(root / "admission.sqlite")
            try:
                # Partial: admit first row only (simulate crash after 1).
                partial = {
                    "tasks": [
                        {"id": "tsk_1", "goal": "one", "status": "active", "owner": "a"},
                    ]
                }
                partial_path = root / "memory" / "tasks_partial.json"
                partial_path.write_text(json.dumps(partial), encoding="utf-8")
                first = import_legacy_tasks(partial_path, admission=store, enqueue_outbox=False)
                self.assertEqual(first.imported, 1)
                # Resume with full file.
                second = import_legacy_tasks(path, admission=store, enqueue_outbox=False)
                self.assertEqual(second.imported, 2)
                self.assertEqual(second.deduped, 1)
                self.assertEqual(store.get_task("tsk_1")["id"], "tsk_1")
                self.assertEqual(store.get_task("tsk_2")["id"], "tsk_2")
                self.assertEqual(store.get_task("tsk_3")["status"], "blocked")
                # Full re-run: all deduped.
                third = import_legacy_tasks(path, admission=store, enqueue_outbox=False)
                self.assertEqual(third.imported, 0)
                self.assertEqual(third.deduped, 3)
            finally:
                store.close()

    def test_dual_read_prefers_sqlite(self) -> None:
        from runtime.admission_store import AdmissionStore
        from runtime.store_migration import dual_read_task, import_legacy_tasks

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = _write_tasks(
                root,
                [{"id": "tsk_dual", "goal": "dual", "status": "paused", "owner": "local"}],
            )
            store = AdmissionStore(root / "admission.sqlite")
            try:
                # Before import: JSON only.
                pre = dual_read_task("tsk_dual", admission=store, tasks_path=path)
                self.assertIsNotNone(pre)
                assert pre is not None
                self.assertEqual(pre["_source"], "json")
                import_legacy_tasks(path, admission=store, enqueue_outbox=False)
                post = dual_read_task("tsk_dual", admission=store, tasks_path=path)
                self.assertIsNotNone(post)
                assert post is not None
                self.assertEqual(post["_source"], "sqlite")
                self.assertEqual(post["status"], "blocked")  # paused → blocked
            finally:
                store.close()


class Migration001EffectImportTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_effect_ledger_import_idempotent(self) -> None:
        from runtime.store_migration import MigrationStore, import_effect_ledger

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = _write_ledger(
                root,
                [
                    {
                        "id": "eff_1",
                        "idempotency_key": "send:1",
                        "channel": "google",
                        "operation": "send",
                        "status": "succeeded",
                    },
                    {
                        "id": "eff_2",
                        "idempotency_key": "send:2",
                        "channel": "mcp",
                        "operation": "call",
                        "status": "unknown",
                    },
                ],
            )
            before = _stamp(path)
            store = MigrationStore(root / "mig.sqlite")
            try:
                self.assertEqual(store.journal_mode(), "wal")
                self.assertEqual(store.schema_version(), 2)
                first = import_effect_ledger(path, migration=store)
                self.assertEqual(first.imported, 2)
                self.assertTrue(first.source_unchanged)
                self.assertEqual(store.count_effects(), 2)
                second = import_effect_ledger(path, migration=store)
                self.assertEqual(second.imported, 0)
                self.assertEqual(second.deduped, 2)
                self.assertEqual(store.count_effects(), 2)
                hit = store.get_effect("send:1")
                self.assertIsNotNone(hit)
                assert hit is not None
                self.assertEqual(hit["status"], "succeeded")
                self.assertEqual(_stamp(path), before)
            finally:
                store.close()

    def test_run_migration_001_end_to_end(self) -> None:
        from runtime.admission_store import AdmissionStore
        from runtime.store_migration import run_migration_001

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "data"
            root.mkdir()
            tasks = _write_tasks(
                root,
                [{"id": "tsk_e2e", "goal": "e2e", "status": "active", "owner": "local"}],
            )
            ledger = _write_ledger(
                root,
                [
                    {
                        "id": "eff_e2e",
                        "idempotency_key": "e2e:1",
                        "channel": "google",
                        "operation": "send",
                        "status": "failed",
                    }
                ],
            )
            before_t = _stamp(tasks)
            before_l = _stamp(ledger)
            out = run_migration_001(root)
            self.assertTrue(out["ok"])
            self.assertEqual(out["tasks"]["imported"], 1)
            self.assertEqual(out["effects"]["imported"], 1)
            self.assertEqual(_stamp(tasks), before_t)
            self.assertEqual(_stamp(ledger), before_l)
            # Reopen admission DB — row survives.
            store = AdmissionStore(Path(out["admission_db"]))
            try:
                row = store.get_task("tsk_e2e")
                self.assertIsNotNone(row)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
