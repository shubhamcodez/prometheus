"""S1 agent-state SQLite dual-write foundations (Wave63).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off save writes agent-state JSON only (no migration SQLite row)
4. Flag-on dual-write still writes JSON and upserts SQLite
5. Idempotent re-save keeps one SQLite row per chat_id
6. delete_state purges SQLite row
7. Re-save after delete recreates SQLite row (no stale resurrection of old goal)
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

ENV_SQLITE = "PROMETHEUS_AGENT_STATE_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


def _reset() -> None:
    try:
        from agents.agent_state import clear_agent_state_for_tests

        clear_agent_state_for_tests()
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
        from config import agent_state_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"agent_state_sqlite": False},
        ):
            self.assertFalse(agent_state_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import agent_state_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"agent_state_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(agent_state_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(agent_state_sqlite_enabled())


class AgentStateDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_json_only(self) -> None:
        from agents.agent_state import clear_agent_state_for_tests, empty_state, save_state
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_off")
                    st["goal"] = "flag off only json"
                    save_state(st)
                    path = chats / "agent-state" / "c_off.json"
                    self.assertTrue(path.is_file())
                    self.assertFalse(db.is_file())
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_dual_write_still_writes_json(self) -> None:
        from agents.agent_state import clear_agent_state_for_tests, empty_state, save_state
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_dual")
                    st["goal"] = "dual write keeps json"
                    save_state(st)
                    path = chats / "agent-state" / "c_dual.json"
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(body.get("goal"), "dual write keeps json")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_agent_state("c_dual")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("goal"), "dual write keeps json")
                        self.assertEqual(mig.count_agent_states(), 1)
                    finally:
                        mig.close()
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_idempotent_resave_one_row(self) -> None:
        from agents.agent_state import clear_agent_state_for_tests, empty_state, save_state
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_idem")
                    st["goal"] = "first"
                    save_state(st)
                    st["goal"] = "second"
                    save_state(st)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_agent_states(), 1)
                        hit = mig.get_agent_state("c_idem")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("goal"), "second")
                        listed = mig.list_product_agent_states()
                        self.assertEqual(len(listed), 1)
                        self.assertEqual(listed[0].get("chat_id"), "c_idem")
                    finally:
                        mig.close()
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_delete_state_purges_sqlite(self) -> None:
        from agents.agent_state import (
            clear_agent_state_for_tests,
            delete_state,
            empty_state,
            save_state,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_purge")
                    st["goal"] = "purge me"
                    save_state(st)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_agent_state("c_purge"))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    self.assertTrue(delete_state("c_purge"))
                    path = chats / "agent-state" / "c_purge.json"
                    self.assertFalse(path.is_file())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_agent_state("c_purge"))
                        self.assertEqual(mig.count_agent_states(), 0)
                    finally:
                        mig.close()
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_resave_after_delete_fresh_row(self) -> None:
        from agents.agent_state import (
            clear_agent_state_for_tests,
            delete_state,
            empty_state,
            save_state,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_fresh")
                    st["goal"] = "old goal"
                    save_state(st)
                    self.assertTrue(delete_state("c_fresh"))
                    st2 = empty_state("c_fresh")
                    st2["goal"] = "new goal"
                    save_state(st2)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_agent_state("c_fresh")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("goal"), "new goal")
                        self.assertNotEqual(hit.get("goal"), "old goal")
                        self.assertEqual(mig.count_agent_states(), 1)
                    finally:
                        mig.close()
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "chats" / "agent-state"
            folder.mkdir(parents=True)
            (folder / "c1.json").write_text(
                '{"chat_id":"c1","goal":"g","status":"idle"}',
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("agent_state", kinds)
            note = kinds["agent_state"].note or ""
            self.assertIn("PROMETHEUS_AGENT_STATE_SQLITE", note)
            self.assertIn("default off", note)
            self.assertEqual(kinds["agent_state"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
