"""S1 task-events JSONL-off cutover foundations (Wave68).

Oracles (8):
1. Flags default off
2. jsonl_off fail-closed without task_events_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, jsonl_off off) still writes event JSONL
5. jsonl_off+sqlite write does not write event JSONL
6. list_task_events after close_all reloads from SQLite (skips stale JSONL)
7. purge under jsonl_off purges SQLite; list does not resurrect from stale JSONL
8. Inventory notes jsonl_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing task-event JSONL files. Distinct from admission_store.task_events.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_TASK_EVENTS_SQLITE"
ENV_JSONL_OFF = "PROMETHEUS_TASK_EVENTS_JSONL_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSONL_OFF, None)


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

    def test_flags_default_off(self) -> None:
        from config import task_events_jsonl_off_enabled, task_events_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "task_events_sqlite": False,
                "task_events_jsonl_off": False,
            },
        ):
            self.assertFalse(task_events_sqlite_enabled())
            self.assertFalse(task_events_jsonl_off_enabled())

    def test_jsonl_off_fail_closed_without_sqlite(self) -> None:
        from config import task_events_jsonl_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "task_events_sqlite": False,
                "task_events_jsonl_off": True,
            },
        ):
            os.environ[ENV_JSONL_OFF] = "1"
            self.assertFalse(task_events_jsonl_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import task_events_jsonl_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "task_events_sqlite": False,
                "task_events_jsonl_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSONL_OFF] = "true"
            self.assertTrue(task_events_jsonl_off_enabled())
            os.environ[ENV_JSONL_OFF] = "0"
            self.assertFalse(task_events_jsonl_off_enabled())


class TaskEventsJsonlOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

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
                    patch("config.task_events_jsonl_off_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    evt = append_task_event(
                        "tsk_dual", "note", {"msg": "keep jsonl"}, sequence=1
                    )
                    path = root / "memory" / "task-events" / "tsk_dual.jsonl"
                    self.assertTrue(path.is_file())
                    line = path.read_text(encoding="utf-8").strip().splitlines()[-1]
                    body = json.loads(line)
                    self.assertEqual(body.get("event_id"), evt.event_id)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_task_event(evt.event_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("task_id"), "tsk_dual")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_jsonl_off_write_skips_jsonl(self) -> None:
        from agents.task_machine import append_task_event, list_task_events
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            path = root / "memory" / "task-events" / "tsk_off.jsonl"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=True),
                    patch("config.task_events_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    evt = append_task_event(
                        "tsk_off", "status_transition", {"from": "a", "to": "b"}, sequence=2
                    )
                    self.assertFalse(path.exists())
                    loaded = list_task_events("tsk_off")
                    self.assertEqual(len(loaded), 1)
                    self.assertEqual(loaded[0].get("event_id"), evt.event_id)
                    self.assertEqual(loaded[0].get("kind"), "status_transition")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_task_event(evt.event_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("event_id"), evt.event_id)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_jsonl_off_list_ignores_stale_jsonl(self) -> None:
        from agents.task_machine import append_task_event, list_task_events
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            folder = root / "memory" / "task-events"
            folder.mkdir(parents=True)
            stale = folder / "tsk_reload.jsonl"
            stale.write_text(
                json.dumps(
                    {
                        "event_id": "evt_stale",
                        "task_id": "tsk_reload",
                        "kind": "note",
                        "sequence": 99,
                        "data": {"msg": "stale jsonl"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=True),
                    patch("config.task_events_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    evt = append_task_event(
                        "tsk_reload", "budget_halt", {"msg": "sqlite"}, sequence=1
                    )
                    close_all_for_tests()
                    again = list_task_events("tsk_reload")
                    self.assertEqual(len(again), 1)
                    self.assertEqual(again[0].get("event_id"), evt.event_id)
                    self.assertNotEqual(again[0].get("event_id"), "evt_stale")
                    self.assertEqual(again[0].get("kind"), "budget_halt")
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(stale.is_file())
                    self.assertIn("stale jsonl", stale.read_text(encoding="utf-8"))
            finally:
                close_all_for_tests()

    def test_jsonl_off_purge_does_not_resurrect(self) -> None:
        from agents.task_machine import append_task_event, list_task_events
        from runtime.store_migration import (
            MigrationStore,
            close_all_for_tests,
            purge_product_task_event,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            folder = root / "memory" / "task-events"
            folder.mkdir(parents=True)
            stale = folder / "tsk_purge.jsonl"
            stale.write_text(
                json.dumps(
                    {
                        "event_id": "evt_ghost",
                        "task_id": "tsk_purge",
                        "kind": "note",
                        "sequence": 1,
                        "data": {"msg": "ghost"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_events_sqlite_enabled", return_value=True),
                    patch("config.task_events_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    evt = append_task_event(
                        "tsk_purge", "note", {"purge": True}, sequence=2
                    )
                    # Product path under jsonl_off must not append the new event id.
                    for child in folder.glob("*.jsonl"):
                        self.assertNotIn(
                            evt.event_id, child.read_text(encoding="utf-8")
                        )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_task_event(evt.event_id))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    result = purge_product_task_event(evt.event_id)
                    self.assertTrue(result.get("deleted"))
                    loaded = list_task_events("tsk_purge")
                    self.assertEqual(loaded, [])
                    self.assertTrue(stale.is_file())  # existing files not wiped
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_task_event(evt.event_id))
                        self.assertEqual(mig.count_task_events(), 0)
                    finally:
                        mig.close()
                    close_all_for_tests()
                    # After reload, purged row must not reappear from stale JSONL.
                    again = list_task_events("tsk_purge")
                    self.assertEqual(again, [])
            finally:
                close_all_for_tests()

    def test_inventory_notes_jsonl_off(self) -> None:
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
            self.assertTrue(kinds["task_events"].exists)
            note = kinds["task_events"].note or ""
            self.assertIn("PROMETHEUS_TASK_EVENTS_JSONL_OFF", note)
            self.assertIn("fail-closed", note)


if __name__ == "__main__":
    unittest.main()
