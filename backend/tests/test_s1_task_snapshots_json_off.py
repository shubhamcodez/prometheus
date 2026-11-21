"""S1 task-snapshots JSON-off cutover foundations (Wave66).

Oracles (8):
1. Flags default off
2. json_off fail-closed without task_snapshots_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes snapshot JSON
5. json_off+sqlite write does not write snapshot JSON
6. latest_snapshot after close_all reloads from SQLite (skips stale JSON)
7. purge under json_off purges SQLite; latest does not resurrect from stale JSON
8. Inventory notes json_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing task-snapshot JSON files. Task-events SQLite remains deferred.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_TASK_SNAPSHOTS_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSON_OFF, None)


def _reset() -> None:
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


def _task(tid: str, *, version: int = 1, sequence: int = 0, status: str = "active") -> dict:
    return {
        "id": tid,
        "status": status,
        "version": version,
        "sequence": sequence,
        "goal": f"goal-{tid}-v{version}",
        "plan": [{"status": status, "goal": "step"}],
    }


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flags_default_off(self) -> None:
        from config import task_snapshots_json_off_enabled, task_snapshots_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "task_snapshots_sqlite": False,
                "task_snapshots_json_off": False,
            },
        ):
            self.assertFalse(task_snapshots_sqlite_enabled())
            self.assertFalse(task_snapshots_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import task_snapshots_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "task_snapshots_sqlite": False,
                "task_snapshots_json_off": True,
            },
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(task_snapshots_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import task_snapshots_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "task_snapshots_sqlite": False,
                "task_snapshots_json_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(task_snapshots_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(task_snapshots_json_off_enabled())


class TaskSnapshotsJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_dual_write_still_writes_json(self) -> None:
        from agents.task_machine import write_snapshot
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_snapshots_sqlite_enabled", return_value=True),
                    patch("config.task_snapshots_json_off_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    snap = write_snapshot(_task("tsk_dual"), reason="keep json")
                    path = (
                        root
                        / "memory"
                        / "task-snapshots"
                        / "tsk_dual"
                        / f"v{snap.version}_{snap.snapshot_id}.json"
                    )
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(body.get("snapshot_id"), snap.snapshot_id)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_task_snapshot(snap.snapshot_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("task_id"), "tsk_dual")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_json_off_write_skips_json(self) -> None:
        from agents.task_machine import latest_snapshot, write_snapshot
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            folder = root / "memory" / "task-snapshots" / "tsk_off"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_snapshots_sqlite_enabled", return_value=True),
                    patch("config.task_snapshots_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    snap = write_snapshot(_task("tsk_off"), reason="sqlite only")
                    self.assertFalse(folder.exists())
                    loaded = latest_snapshot("tsk_off")
                    self.assertIsNotNone(loaded)
                    self.assertEqual(loaded.get("snapshot_id"), snap.snapshot_id)
                    self.assertEqual(
                        (loaded.get("payload") or {}).get("goal"), "goal-tsk_off-v1"
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_task_snapshot(snap.snapshot_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("snapshot_id"), snap.snapshot_id)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_json_off_latest_ignores_stale_json(self) -> None:
        from agents.task_machine import latest_snapshot, write_snapshot
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            folder = root / "memory" / "task-snapshots" / "tsk_reload"
            folder.mkdir(parents=True)
            stale = folder / "v1_snap_stale.json"
            stale.write_text(
                json.dumps(
                    {
                        "snapshot_id": "snap_stale",
                        "task_id": "tsk_reload",
                        "version": 99,
                        "payload": {"goal": "stale json"},
                    }
                ),
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_snapshots_sqlite_enabled", return_value=True),
                    patch("config.task_snapshots_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    snap = write_snapshot(
                        _task("tsk_reload", version=2, sequence=1), reason="reload me"
                    )
                    close_all_for_tests()
                    again = latest_snapshot("tsk_reload")
                    self.assertIsNotNone(again)
                    self.assertEqual(again.get("snapshot_id"), snap.snapshot_id)
                    self.assertNotEqual(again.get("snapshot_id"), "snap_stale")
                    self.assertEqual(
                        (again.get("payload") or {}).get("goal"), "goal-tsk_reload-v2"
                    )
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(stale.is_file())
                    self.assertIn("stale json", stale.read_text(encoding="utf-8"))
            finally:
                close_all_for_tests()

    def test_json_off_purge_does_not_resurrect(self) -> None:
        from agents.task_machine import latest_snapshot, write_snapshot
        from runtime.store_migration import (
            MigrationStore,
            close_all_for_tests,
            purge_product_task_snapshot,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            folder = root / "memory" / "task-snapshots" / "tsk_purge"
            folder.mkdir(parents=True)
            stale = folder / "v1_snap_ghost.json"
            stale.write_text(
                json.dumps(
                    {
                        "snapshot_id": "snap_ghost",
                        "task_id": "tsk_purge",
                        "version": 1,
                        "payload": {"goal": "ghost"},
                    }
                ),
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_snapshots_sqlite_enabled", return_value=True),
                    patch("config.task_snapshots_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    snap = write_snapshot(_task("tsk_purge"), reason="purge me")
                    self.assertFalse(
                        any(folder.glob(f"*{snap.snapshot_id}*.json"))
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_task_snapshot(snap.snapshot_id))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    result = purge_product_task_snapshot(snap.snapshot_id)
                    self.assertTrue(result.get("deleted"))
                    loaded = latest_snapshot("tsk_purge")
                    self.assertIsNone(loaded)
                    self.assertTrue(stale.is_file())  # existing files not wiped
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_task_snapshot(snap.snapshot_id))
                        self.assertEqual(mig.count_task_snapshots(), 0)
                    finally:
                        mig.close()
                    close_all_for_tests()
                    # After reload, purged row must not reappear from stale JSON.
                    again = latest_snapshot("tsk_purge")
                    self.assertIsNone(again)
            finally:
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "memory" / "task-snapshots" / "tsk_inv"
            folder.mkdir(parents=True)
            (folder / "v1_snap_abc.json").write_text(
                '{"snapshot_id":"snap_abc","task_id":"tsk_inv","version":1}',
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertTrue(kinds["task_snapshots"].exists)
            note = kinds["task_snapshots"].note or ""
            self.assertIn("PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF", note)
            self.assertIn("fail-closed", note)


if __name__ == "__main__":
    unittest.main()
