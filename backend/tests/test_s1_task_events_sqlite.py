"""S1 task-events SQLite dual-write foundations (Wave67).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off write writes event JSONL only (no migration SQLite row)
4. Flag-on dual-write still writes JSONL and upserts SQLite
5. Two events for one task yield two immutable SQLite rows
6. list_product_task_events returns sequence order
7. delete helper purges one SQLite row (product JSONL path unchanged)
8. Inventory notes dual-write honesty

Does **not** claim S1 Go, product-default-on, JSONL-off, leap, or Actions.
Distinct from admission_store.task_events.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_TASK_EVENTS_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


def _reset() -> None:
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_default_off(self) -> None:
        from config import task_events_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"task_events_sqlite": False},
        ):
            self.assertFalse(task_events_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import task_events_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"task_events_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(task_events_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(task_events_sqlite_enabled())


class TaskEventsDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_jsonl_only(self) -> None:
        from agents.task_machine import append_task_event
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    evt = append_task_event("tsk_off", "note", {"msg": "flag off"}, sequence=1)
                    path = root / "memory" / "task-events" / "tsk_off.jsonl"
                    self.assertTrue(path.is_file())
                    body = path.read_text(encoding="utf-8").strip()
                    self.assertIn(evt.event_id, body)
                    self.assertFalse(db.is_file())
            finally:
                close_all_for_tests()

    def test_dual_write_still_writes_jsonl(self) -> None:
        from agents.task_machine import append_task_event
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    evt = append_task_event(
                        "tsk_dual", "status_transition", {"from": "a", "to": "b"}, sequence=2
                    )
                    path = root / "memory" / "task-events" / "tsk_dual.jsonl"
                    self.assertTrue(path.is_file())
                    line = path.read_text(encoding="utf-8").strip().splitlines()[-1]
                    body = json.loads(line)
                    self.assertEqual(body.get("event_id"), evt.event_id)
                    self.assertEqual(body.get("task_id"), "tsk_dual")
                    self.assertEqual(body.get("kind"), "status_transition")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_task_event(evt.event_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("task_id"), "tsk_dual")
                        self.assertEqual(hit.get("kind"), "status_transition")
                        self.assertEqual(hit.get("data", {}).get("from"), "a")
                        self.assertEqual(mig.count_task_events(), 1)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_two_events_two_rows(self) -> None:
        from agents.task_machine import append_task_event
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    a = append_task_event("tsk_many", "note", {"n": 1}, sequence=1)
                    b = append_task_event("tsk_many", "budget_halt", {"n": 2}, sequence=2)
                    self.assertNotEqual(a.event_id, b.event_id)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_task_events(task_id="tsk_many"), 2)
                        listed = mig.list_product_task_events(task_id="tsk_many")
                        self.assertEqual(len(listed), 2)
                        ids = {row.get("event_id") for row in listed}
                        self.assertEqual(ids, {a.event_id, b.event_id})
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_list_events_sequence_order(self) -> None:
        from agents.task_machine import append_task_event
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    first = append_task_event("tsk_ord", "note", {"i": 0}, sequence=0)
                    later = append_task_event(
                        "tsk_ord", "status_transition", {"i": 1}, sequence=5
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        listed = mig.list_product_task_events(task_id="tsk_ord")
                        self.assertEqual(len(listed), 2)
                        self.assertEqual(listed[0].get("event_id"), first.event_id)
                        self.assertEqual(listed[0].get("sequence"), 0)
                        self.assertEqual(listed[1].get("event_id"), later.event_id)
                        self.assertEqual(listed[1].get("sequence"), 5)
                        self.assertEqual(listed[1].get("kind"), "status_transition")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_purge_sqlite_row(self) -> None:
        from agents.task_machine import append_task_event
        from runtime.store_migration import (
            MigrationStore,
            close_all_for_tests,
            purge_product_task_event,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    evt = append_task_event("tsk_purge", "note", {"purge": True}, sequence=1)
                    path = root / "memory" / "task-events" / "tsk_purge.jsonl"
                    self.assertTrue(path.is_file())
                    result = purge_product_task_event(evt.event_id)
                    self.assertTrue(result.get("deleted"))
                    self.assertTrue(path.is_file())  # dual-write purge does not delete JSONL
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_task_event(evt.event_id))
                        self.assertEqual(mig.count_task_events(), 0)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "memory" / "task-events"
            folder.mkdir(parents=True)
            (folder / "tsk_inv.jsonl").write_text(
                '{"event_id":"evt_abc","task_id":"tsk_inv","kind":"note","sequence":1}\n',
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("task_events", kinds)
            note = kinds["task_events"].note or ""
            self.assertIn("PROMETHEUS_TASK_EVENTS_SQLITE", note)
            self.assertIn("default off", note)
            self.assertEqual(kinds["task_events"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
