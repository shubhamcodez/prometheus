"""S2 orchestrator-schedules JSON-off cutover foundations (Wave85).

Oracles (8):
1. Flags default off
2. json_off fail-closed without orchestrator_schedules_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes orchestrator_schedules.json
5. json_off+sqlite defer does not write orchestrator_schedules.json
6. Roundtrip after clear reloads from SQLite (skips stale JSON)
7. stop_schedules under json_off updates SQLite; reload stays disabled
8. Inventory notes json_off honesty

Does **not** claim S2 Go, product-default-on, leap, Actions, schedule_offers
dual-write, or wipe of existing orchestrator_schedules.json files.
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
ENV_JSON_OFF = "PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSON_OFF, None)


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

    def test_flags_default_off(self) -> None:
        from config import (
            orchestrator_schedules_json_off_enabled,
            orchestrator_schedules_sqlite_enabled,
        )

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "orchestrator_schedules_sqlite": False,
                "orchestrator_schedules_json_off": False,
            },
        ):
            self.assertFalse(orchestrator_schedules_sqlite_enabled())
            self.assertFalse(orchestrator_schedules_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import orchestrator_schedules_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "orchestrator_schedules_sqlite": False,
                "orchestrator_schedules_json_off": True,
            },
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(orchestrator_schedules_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import orchestrator_schedules_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "orchestrator_schedules_sqlite": False,
                "orchestrator_schedules_json_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(orchestrator_schedules_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(orchestrator_schedules_json_off_enabled())


class OrchestratorSchedulesJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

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
            path = root / "memory" / "orchestrator_schedules.json"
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
                        "config.orchestrator_schedules_json_off_enabled",
                        return_value=False,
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
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(len(body), 1)
                    self.assertEqual(body[0]["id"], saved["id"])
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_orchestrator_schedule(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(mig.count_orchestrator_schedules(), 1)
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_json_off_defer_skips_json(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            defer_message,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            path = root / "memory" / "orchestrator_schedules.json"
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
                        "config.orchestrator_schedules_json_off_enabled",
                        return_value=True,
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
                    self.assertFalse(path.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_orchestrator_schedule(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertIn("check the build", str(hit.get("task") or ""))
                        self.assertEqual(mig.count_orchestrator_schedules(), 1)
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_json_off_roundtrip_ignores_stale_json(self) -> None:
        from agents.orchestrator_schedule import (
            _load,
            clear_schedules_for_tests,
            defer_message,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            path = root / "memory" / "orchestrator_schedules.json"
            # Stale JSON must be ignored when json_off is armed.
            path.write_text(
                json.dumps(
                    [
                        {
                            "id": "stale",
                            "chat_id": "ghost",
                            "task": "stale task",
                            "kind": "once",
                            "enabled": True,
                            "next_run_at": "2099-01-01T00:00:00+00:00",
                            "created_at": "2020-01-01T00:00:00+00:00",
                        }
                    ]
                ),
                encoding="utf-8",
            )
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
                        "config.orchestrator_schedules_json_off_enabled",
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
                    clear_schedules_for_tests()
                    close_all_for_tests()
                    # Re-open under same patches after cache clear.
                    with (
                        patch("config.data_root", return_value=root),
                        patch(
                            "config.orchestrator_schedules_sqlite_enabled",
                            return_value=True,
                        ),
                        patch(
                            "config.orchestrator_schedules_json_off_enabled",
                            return_value=True,
                        ),
                        patch(
                            "runtime.store_migration.default_migration_db_path",
                            return_value=db,
                        ),
                    ):
                        rows = _load()
                        ids = {str(row.get("id") or "") for row in rows}
                        self.assertIn(saved["id"], ids)
                        self.assertNotIn("stale", ids)
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(path.is_file())
                    body = path.read_text(encoding="utf-8")
                    self.assertIn("stale", body)
                    self.assertNotIn(saved["id"], body)
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_json_off_stop_does_not_resurrect(self) -> None:
        from agents.orchestrator_schedule import (
            _load,
            clear_schedules_for_tests,
            defer_message,
            stop_schedules,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            path = root / "memory" / "orchestrator_schedules.json"
            path.write_text(
                json.dumps(
                    [
                        {
                            "id": "ghost",
                            "chat_id": "ghost",
                            "task": "ghost task",
                            "kind": "once",
                            "enabled": True,
                            "next_run_at": "2099-01-01T00:00:00+00:00",
                            "created_at": "2020-01-01T00:00:00+00:00",
                        }
                    ]
                ),
                encoding="utf-8",
            )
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
                        "config.orchestrator_schedules_json_off_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    saved = defer_message(
                        "in 30 minutes check job stop",
                        chat_id="c1",
                        now=now,
                    )
                    self.assertTrue(saved and saved.get("id"))
                    n = stop_schedules("c1", saved["id"])
                    self.assertEqual(n, 1)
                    # Stale seed file may remain; product path must not rewrite.
                    self.assertTrue(path.is_file())
                    body = path.read_text(encoding="utf-8")
                    self.assertIn("ghost", body)
                    self.assertNotIn(saved["id"], body)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_orchestrator_schedule(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertFalse(bool(hit.get("enabled", True)))
                        self.assertIsNone(mig.get_orchestrator_schedule("ghost"))
                    finally:
                        mig.close()
                    clear_schedules_for_tests()
                    close_all_for_tests()
                    with (
                        patch("config.data_root", return_value=root),
                        patch(
                            "config.orchestrator_schedules_sqlite_enabled",
                            return_value=True,
                        ),
                        patch(
                            "config.orchestrator_schedules_json_off_enabled",
                            return_value=True,
                        ),
                        patch(
                            "runtime.store_migration.default_migration_db_path",
                            return_value=db,
                        ),
                    ):
                        rows = _load()
                        by_id = {
                            str(row.get("id") or ""): row for row in rows
                        }
                        self.assertIn(saved["id"], by_id)
                        self.assertFalse(
                            bool(by_id[saved["id"]].get("enabled", True))
                        )
                        self.assertNotIn("ghost", by_id)
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            (root / "memory" / "orchestrator_schedules.json").write_text(
                "[]\n", encoding="utf-8"
            )
            report = inventory_json_stores(root)
            kinds = {item.kind: item for item in report.files}
            self.assertIn("orchestrator_schedules", kinds)
            note = kinds["orchestrator_schedules"].note or ""
            self.assertIn("PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF", note)
            self.assertIn("fail-closed", note)
            self.assertIn("Wave85", note)
            self.assertIn("Wave84", note)


if __name__ == "__main__":
    unittest.main()
