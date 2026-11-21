"""S2 schedule-offers SQLite dual-write foundations (Wave86).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off remember writes schedule_offers.json only (no migration SQLite row)
4. Flag-on dual-write still writes JSON and upserts SQLite
5. Idempotent re-offer (same chat) keeps one SQLite row
6. clear_offer removes the chat_id from SQLite on sync
7. Cap/purge removes dropped chat_ids from SQLite on sync
8. Inventory notes dual-write honesty

Does **not** claim S2 Go, product-default-on, JSON-off, leap, or Actions.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_SCHEDULE_OFFERS_SQLITE"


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
        from config import schedule_offers_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"schedule_offers_sqlite": False},
        ):
            self.assertFalse(schedule_offers_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import schedule_offers_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"schedule_offers_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(schedule_offers_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(schedule_offers_sqlite_enabled())


class ScheduleOffersDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_json_only(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.schedule_offers_sqlite_enabled",
                        return_value=False,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check the build", chat_id="c1")
                    path = root / "memory" / "schedule_offers.json"
                    self.assertTrue(path.is_file())
                    self.assertFalse(db.is_file())
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_dual_write_still_writes_json(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.schedule_offers_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check the deploy", chat_id="c1")
                    path = root / "memory" / "schedule_offers.json"
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertIn("c1", body)
                    self.assertIn("check the deploy", str(body["c1"].get("task") or ""))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_schedule_offer("c1")
                        self.assertIsNotNone(hit)
                        self.assertIn("check the deploy", str(hit.get("task") or ""))
                        self.assertEqual(mig.count_schedule_offers(), 1)
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_idempotent_reoffer_one_row(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.schedule_offers_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check the build", chat_id="c1")
                    remember_offer("check the inbox", chat_id="c1")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_schedule_offers(), 1)
                        hit = mig.get_schedule_offer("c1")
                        self.assertIsNotNone(hit)
                        self.assertIn("check the inbox", str(hit.get("task") or ""))
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_clear_offer_syncs_sqlite(self) -> None:
        from agents.orchestrator_schedule import (
            clear_offer,
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.schedule_offers_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check the inbox", chat_id="c1")
                    clear_offer("c1", outcome="declined")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_schedule_offer("c1"))
                        self.assertEqual(mig.count_schedule_offers(), 0)
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_sync_purges_dropped_chat_ids(self) -> None:
        from agents.orchestrator_schedule import (
            _write_offers,
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_schedules_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch(
                        "config.schedule_offers_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check job a", chat_id="c1")
                    remember_offer("check job b", chat_id="c2")
                    kept = {
                        "c2": {
                            "chat_id": "c2",
                            "task": "check job b",
                            "offered_at": "2026-11-20T12:00:00+00:00",
                        }
                    }
                    self.assertTrue(_write_offers(kept))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_schedule_offers(), 1)
                        self.assertIsNone(mig.get_schedule_offer("c1"))
                        self.assertIsNotNone(mig.get_schedule_offer("c2"))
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
            path = mem / "schedule_offers.json"
            path.write_text("{}\n", encoding="utf-8")
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("schedule_offers", kinds)
            note = str(kinds["schedule_offers"].note or "")
            self.assertIn("PROMETHEUS_SCHEDULE_OFFERS_SQLITE", note)
            self.assertIn("Wave86", note)


if __name__ == "__main__":
    unittest.main()
