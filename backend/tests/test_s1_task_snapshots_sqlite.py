"""S1 task-snapshots SQLite dual-write foundations (Wave65).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off write writes snapshot JSON only (no migration SQLite row)
4. Flag-on dual-write still writes JSON and upserts SQLite
5. Two writes for one task yield two immutable SQLite rows
6. latest_task_snapshot returns highest version/sequence
7. delete helper purges one SQLite row (product JSON path unchanged)
8. Inventory notes dual-write honesty

Does **not** claim S1 Go, product-default-on, JSON-off, leap, or Actions.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_TASK_SNAPSHOTS_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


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

    def test_flag_default_off(self) -> None:
        from config import task_snapshots_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"task_snapshots_sqlite": False},
        ):
            self.assertFalse(task_snapshots_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import task_snapshots_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"task_snapshots_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(task_snapshots_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(task_snapshots_sqlite_enabled())


class TaskSnapshotsDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_json_only(self) -> None:
        from agents.task_machine import write_snapshot
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_snapshots_sqlite_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    snap = write_snapshot(_task("tsk_off"), reason="flag off")
                    path = (
                        root
                        / "memory"
                        / "task-snapshots"
                        / "tsk_off"
                        / f"v{snap.version}_{snap.snapshot_id}.json"
                    )
                    self.assertTrue(path.is_file())
                    self.assertFalse(db.is_file())
            finally:
                close_all_for_tests()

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
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    snap = write_snapshot(_task("tsk_dual"), reason="dual")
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
                    self.assertEqual(body.get("task_id"), "tsk_dual")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_task_snapshot(snap.snapshot_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("task_id"), "tsk_dual")
                        self.assertEqual(hit.get("payload", {}).get("goal"), "goal-tsk_dual-v1")
                        self.assertEqual(mig.count_task_snapshots(), 1)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_two_snapshots_two_rows(self) -> None:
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
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    a = write_snapshot(_task("tsk_many", version=1, sequence=0))
                    b = write_snapshot(_task("tsk_many", version=2, sequence=1))
                    self.assertNotEqual(a.snapshot_id, b.snapshot_id)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_task_snapshots(task_id="tsk_many"), 2)
                        listed = mig.list_product_task_snapshots(task_id="tsk_many")
                        self.assertEqual(len(listed), 2)
                        ids = {row.get("snapshot_id") for row in listed}
                        self.assertEqual(ids, {a.snapshot_id, b.snapshot_id})
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_latest_snapshot_from_sqlite(self) -> None:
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
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_snapshot(_task("tsk_lat", version=1, sequence=0, status="active"))
                    later = write_snapshot(
                        _task("tsk_lat", version=3, sequence=4, status="paused")
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.latest_task_snapshot("tsk_lat")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("snapshot_id"), later.snapshot_id)
                        self.assertEqual(hit.get("version"), 3)
                        self.assertEqual(hit.get("status"), "paused")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_purge_sqlite_row(self) -> None:
        from agents.task_machine import write_snapshot
        from runtime.store_migration import (
            MigrationStore,
            close_all_for_tests,
            purge_product_task_snapshot,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("agents.task_machine._data_root", return_value=root),
                    patch("config.task_snapshots_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    snap = write_snapshot(_task("tsk_purge"), reason="purge")
                    path = (
                        root
                        / "memory"
                        / "task-snapshots"
                        / "tsk_purge"
                        / f"v{snap.version}_{snap.snapshot_id}.json"
                    )
                    self.assertTrue(path.is_file())
                    result = purge_product_task_snapshot(snap.snapshot_id)
                    self.assertTrue(result.get("deleted"))
                    self.assertTrue(path.is_file())  # dual-write purge does not delete JSON
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_task_snapshot(snap.snapshot_id))
                        self.assertEqual(mig.count_task_snapshots(), 0)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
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
            self.assertIn("task_snapshots", kinds)
            note = kinds["task_snapshots"].note or ""
            self.assertIn("PROMETHEUS_TASK_SNAPSHOTS_SQLITE", note)
            self.assertIn("default off", note)
            self.assertEqual(kinds["task_snapshots"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
