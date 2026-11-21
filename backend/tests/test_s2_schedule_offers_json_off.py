"""S2 schedule-offers JSON-off cutover foundations (Wave87).

Oracles (8):
1. Flags default off
2. json_off fail-closed without schedule_offers_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes schedule_offers.json
5. json_off+sqlite remember does not write schedule_offers.json
6. Roundtrip after clear reloads from SQLite (skips stale JSON)
7. clear_offer under json_off updates SQLite; reload stays cleared
8. Inventory notes json_off honesty

Does **not** claim S2 Go, product-default-on, leap, Actions, or wipe of
existing schedule_offers.json files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_SCHEDULE_OFFERS_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF"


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
            schedule_offers_json_off_enabled,
            schedule_offers_sqlite_enabled,
        )

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "schedule_offers_sqlite": False,
                "schedule_offers_json_off": False,
            },
        ):
            self.assertFalse(schedule_offers_sqlite_enabled())
            self.assertFalse(schedule_offers_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import schedule_offers_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "schedule_offers_sqlite": False,
                "schedule_offers_json_off": True,
            },
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(schedule_offers_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import schedule_offers_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "schedule_offers_sqlite": False,
                "schedule_offers_json_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(schedule_offers_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(schedule_offers_json_off_enabled())


class ScheduleOffersJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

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
            path = root / "memory" / "schedule_offers.json"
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
                        "config.schedule_offers_json_off_enabled",
                        return_value=False,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check the deploy", chat_id="c1")
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertIn("c1", body)
                    self.assertIn("check the deploy", str(body["c1"].get("task") or ""))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_schedule_offer("c1")
                        self.assertIsNotNone(hit)
                        self.assertEqual(mig.count_schedule_offers(), 1)
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_json_off_remember_skips_json(self) -> None:
        from agents.orchestrator_schedule import (
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            path = root / "memory" / "schedule_offers.json"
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
                        "config.schedule_offers_json_off_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check the build", chat_id="c1")
                    self.assertFalse(path.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_schedule_offer("c1")
                        self.assertIsNotNone(hit)
                        self.assertIn("check the build", str(hit.get("task") or ""))
                        self.assertEqual(mig.count_schedule_offers(), 1)
                    finally:
                        mig.close()
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_json_off_roundtrip_ignores_stale_json(self) -> None:
        from agents.orchestrator_schedule import (
            _read_offers,
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            path = root / "memory" / "schedule_offers.json"
            # Stale JSON must be ignored when json_off is armed.
            path.write_text(
                json.dumps(
                    {
                        "ghost": {
                            "chat_id": "ghost",
                            "task": "stale offer",
                            "offered_at": "2099-01-01T00:00:00+00:00",
                        }
                    }
                ),
                encoding="utf-8",
            )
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
                        "config.schedule_offers_json_off_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check the inbox", chat_id="c1")
                    clear_schedules_for_tests()
                    close_all_for_tests()
                    with (
                        patch("config.data_root", return_value=root),
                        patch(
                            "config.schedule_offers_sqlite_enabled",
                            return_value=True,
                        ),
                        patch(
                            "config.schedule_offers_json_off_enabled",
                            return_value=True,
                        ),
                        patch(
                            "runtime.store_migration.default_migration_db_path",
                            return_value=db,
                        ),
                    ):
                        data = _read_offers()
                        self.assertIn("c1", data)
                        self.assertNotIn("ghost", data)
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(path.is_file())
                    body = path.read_text(encoding="utf-8")
                    self.assertIn("ghost", body)
                    self.assertNotIn("c1", body)
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_json_off_clear_does_not_resurrect(self) -> None:
        from agents.orchestrator_schedule import (
            _read_offers,
            clear_offer,
            clear_schedules_for_tests,
            remember_offer,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            path = root / "memory" / "schedule_offers.json"
            path.write_text(
                json.dumps(
                    {
                        "ghost": {
                            "chat_id": "ghost",
                            "task": "ghost offer",
                            "offered_at": "2099-01-01T00:00:00+00:00",
                        }
                    }
                ),
                encoding="utf-8",
            )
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
                        "config.schedule_offers_json_off_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    remember_offer("check job stop", chat_id="c1")
                    clear_offer("c1", outcome="declined")
                    # Stale seed file may remain; product path must not rewrite.
                    self.assertTrue(path.is_file())
                    body = path.read_text(encoding="utf-8")
                    self.assertIn("ghost", body)
                    self.assertNotIn("c1", body)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_schedule_offer("c1"))
                        self.assertIsNone(mig.get_schedule_offer("ghost"))
                        self.assertEqual(mig.count_schedule_offers(), 0)
                    finally:
                        mig.close()
                    clear_schedules_for_tests()
                    close_all_for_tests()
                    with (
                        patch("config.data_root", return_value=root),
                        patch(
                            "config.schedule_offers_sqlite_enabled",
                            return_value=True,
                        ),
                        patch(
                            "config.schedule_offers_json_off_enabled",
                            return_value=True,
                        ),
                        patch(
                            "runtime.store_migration.default_migration_db_path",
                            return_value=db,
                        ),
                    ):
                        data = _read_offers()
                        self.assertNotIn("c1", data)
                        self.assertNotIn("ghost", data)
            finally:
                clear_schedules_for_tests()
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            (root / "memory" / "schedule_offers.json").write_text(
                "{}\n", encoding="utf-8"
            )
            report = inventory_json_stores(root)
            kinds = {item.kind: item for item in report.files}
            self.assertIn("schedule_offers", kinds)
            note = kinds["schedule_offers"].note or ""
            self.assertIn("PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF", note)
            self.assertIn("fail-closed", note)
            self.assertIn("Wave87", note)
            self.assertIn("Wave86", note)


if __name__ == "__main__":
    unittest.main()
