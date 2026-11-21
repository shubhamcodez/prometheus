"""S1 agent-state JSON-off cutover foundations (Wave64).

Oracles (8):
1. Flags default off
2. json_off fail-closed without agent_state_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes agent-state JSON
5. json_off+sqlite save does not write agent-state JSON
6. Roundtrip after clear_agent_state_for_tests reloads from SQLite (skips JSON)
7. delete_state under json_off purges SQLite; reload does not resurrect
8. Inventory notes json_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing agent-state JSON files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_AGENT_STATE_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_AGENT_STATE_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSON_OFF, None)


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

    def test_flags_default_off(self) -> None:
        from config import agent_state_json_off_enabled, agent_state_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"agent_state_sqlite": False, "agent_state_json_off": False},
        ):
            self.assertFalse(agent_state_sqlite_enabled())
            self.assertFalse(agent_state_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import agent_state_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"agent_state_sqlite": False, "agent_state_json_off": True},
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(agent_state_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import agent_state_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={"agent_state_sqlite": False, "agent_state_json_off": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(agent_state_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(agent_state_json_off_enabled())


class AgentStateJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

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
                    patch("config.agent_state_json_off_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_dual")
                    st["goal"] = "keep json"
                    save_state(st)
                    path = chats / "agent-state" / "c_dual.json"
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(body.get("goal"), "keep json")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_agent_state("c_dual")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("goal"), "keep json")
                    finally:
                        mig.close()
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_json_off_save_skips_json(self) -> None:
        from agents.agent_state import (
            clear_agent_state_for_tests,
            empty_state,
            load_state,
            save_state,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            path = chats / "agent-state" / "c_off.json"
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=True),
                    patch("config.agent_state_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_off")
                    st["goal"] = "sqlite only"
                    save_state(st)
                    self.assertFalse(path.exists())
                    loaded = load_state("c_off")
                    self.assertEqual(loaded.get("goal"), "sqlite only")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_agent_state("c_off")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("goal"), "sqlite only")
                    finally:
                        mig.close()
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_json_off_roundtrip_after_clear(self) -> None:
        from agents.agent_state import (
            clear_agent_state_for_tests,
            empty_state,
            load_state,
            save_state,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            state_dir = chats / "agent-state"
            state_dir.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = state_dir / "c_reload.json"
            # Stale JSON must be ignored when json_off is armed.
            json_path.write_text(
                '{"chat_id":"c_reload","goal":"stale json","status":"idle"}',
                encoding="utf-8",
            )
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=True),
                    patch("config.agent_state_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_reload")
                    st["goal"] = "reload me"
                    save_state(st)
                    clear_agent_state_for_tests()
                    close_all_for_tests()
                    again = load_state("c_reload")
                    self.assertEqual(again.get("goal"), "reload me")
                    self.assertNotEqual(again.get("goal"), "stale json")
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(json_path.is_file())
                    self.assertIn("stale json", json_path.read_text(encoding="utf-8"))
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_json_off_delete_purges_sqlite(self) -> None:
        from agents.agent_state import (
            clear_agent_state_for_tests,
            delete_state,
            empty_state,
            load_state,
            save_state,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = chats / "agent-state" / "c_deny.json"
            clear_agent_state_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("agents.agent_state.chats_dir", return_value=chats),
                    patch("config.agent_state_sqlite_enabled", return_value=True),
                    patch("config.agent_state_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    st = empty_state("c_deny")
                    st["goal"] = "purge me"
                    save_state(st)
                    self.assertFalse(json_path.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_agent_state("c_deny"))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    self.assertTrue(delete_state("c_deny"))
                    loaded = load_state("c_deny")
                    self.assertEqual(loaded.get("goal") or "", "")
                    self.assertFalse(json_path.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_agent_state("c_deny"))
                        self.assertEqual(mig.count_agent_states(), 0)
                    finally:
                        mig.close()
                    clear_agent_state_for_tests()
                    close_all_for_tests()
                    # After reload, purged row must not reappear.
                    again = load_state("c_deny")
                    self.assertEqual(again.get("goal") or "", "")
            finally:
                clear_agent_state_for_tests()
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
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
            self.assertTrue(kinds["agent_state"].exists)
            note = kinds["agent_state"].note or ""
            self.assertIn("PROMETHEUS_AGENT_STATE_JSON_OFF", note)
            self.assertIn("fail-closed", note)


if __name__ == "__main__":
    unittest.main()
