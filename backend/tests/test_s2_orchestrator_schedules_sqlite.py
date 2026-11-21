"""S2 orchestrator-schedules SQLite dual-write foundations (Wave84).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off defer writes orchestrator_schedules.json only (no migration SQLite row)
4. Flag-on dual-write still writes JSON and upserts SQLite
5. Idempotent re-defer (same chat/task/kind replace) keeps one SQLite row
6. stop_schedules soft-disable syncs enabled=False into SQLite
7. Cap/purge removes dropped ids from SQLite on sync
8. Inventory notes dual-write honesty

Does **not** claim S2 Go, product-default-on, JSON-off, leap, or Actions.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


def _reset() -> None:
    try:
        from agents.orchestrator_schedule import clear_schedules_for_tests

        clear_schedules_for_tests()
    except Exception:
        pass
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
        from config import orchestrator_schedules_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"orchestrator_schedules_sqlite": False},
        ):
            self.assertFalse(orchestrator_schedules_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import orchestrator_schedules_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"orchestrator_schedules_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(orchestrator_schedules_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(orchestrator_schedules_sqlite_enabled())


class OrchestratorSchedulesDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_json_only(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            defer_message,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.orchestrator_schedules_sqlite_enabled",
                        return_value=False,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    saved = defer_message(
                        "in 30 minutes check the build",
                        chat_id="c1",
                        now=now,
                    )
                    self.assertTrue(saved and saved.get("id"))
                    path = root / "memory" / "orchestrator_schedules.json"
                    self.assertTrue(path.is_file())
                    self.assertFalse(db.is_file())
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_dual_write_still_writes_json(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            defer_message,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.orchestrator_schedules_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    saved = defer_message(
                        "in 30 minutes check the deploy",
                        chat_id="c1",
                        now=now,
                    )
                    self.assertTrue(saved and saved.get("id"))
                    path = root / "memory" / "orchestrator_schedules.json"
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(len(body), 1)
                    self.assertEqual(body[0]["id"], saved["id"])
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_orchestrator_schedule(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertIn("check the deploy", str(hit.get("task") or ""))
                        self.assertEqual(mig.count_orchestrator_schedules(), 1)
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_idempotent_replace_one_row(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            defer_message,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.orchestrator_schedules_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    first = defer_message(
                        "in 30 minutes check the build",
                        chat_id="c1",
                        now=now,
                    )
                    second = defer_message(
                        "in 45 minutes check the build",
                        chat_id="c1",
                        now=now,
                    )
                    self.assertTrue(first and second)
                    self.assertNotEqual(first["id"], second["id"])
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        # Same chat/task/kind replaces prior enabled row → one kept.
                        self.assertEqual(mig.count_orchestrator_schedules(), 1)
                        self.assertIsNone(mig.get_orchestrator_schedule(first["id"]))
                        self.assertIsNotNone(
                            mig.get_orchestrator_schedule(second["id"])
                        )
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_stop_soft_disable_syncs_sqlite(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            defer_message,
            stop_schedules,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.orchestrator_schedules_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    saved = defer_message(
                        "in 30 minutes check the inbox",
                        chat_id="c1",
                        now=now,
                    )
                    self.assertTrue(saved and saved.get("id"))
                    n = stop_schedules("c1", saved["id"])
                    self.assertEqual(n, 1)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_orchestrator_schedule(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertFalse(bool(hit.get("enabled", True)))
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_sync_purges_dropped_ids(self) -> None:
        from agents.orchestrator_schedule import (
            _save,
            clear_schedules_for_tests,
            defer_message,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.orchestrator_schedules_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    a = defer_message(
                        "in 30 minutes check job a",
                        chat_id="c1",
                        now=now,
                    )
                    b = defer_message(
                        "in 30 minutes check job b",
                        chat_id="c1",
                        now=now,
                    )
                    self.assertTrue(a and b)
                    # Manual save of only b purges a from SQLite via sync.
                    kept = [
                        {
                            "id": b["id"],
                            "chat_id": "c1",
                            "task": "check job b",
                            "kind": "once",
                            "enabled": True,
                            "next_run_at": "2099-01-01T00:00:00+00:00",
                            "created_at": "2026-11-20T12:00:00+00:00",
                        }
                    ]
                    self.assertTrue(_save(kept))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_orchestrator_schedules(), 1)
                        self.assertIsNone(mig.get_orchestrator_schedule(a["id"]))
                        self.assertIsNotNone(mig.get_orchestrator_schedule(b["id"]))
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem = root / "memory"
            mem.mkdir(parents=True)
            path = mem / "orchestrator_schedules.json"
            path.write_text("[]\n", encoding="utf-8")
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("orchestrator_schedules", kinds)
            note = str(kinds["orchestrator_schedules"].note or "")
            self.assertIn("PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE", note)
            self.assertIn("Wave84", note)


if __name__ == "__main__":
    unittest.main()
