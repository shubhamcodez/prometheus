"""S1 approvals JSON-off cutover foundations (Wave55).

Oracles (8):
1. Flags default off
2. json_off fail-closed without approvals_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes pending_approvals.json
5. json_off+sqlite enqueue does not write pending_approvals.json
6. Roundtrip after clear_approvals_for_tests reloads pending from SQLite
7. Resolve under json_off updates SQLite status (not resurrected as pending)
8. Inventory notes json_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing pending_approvals.json files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_APPROVALS_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_APPROVALS_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSON_OFF, None)


def _reset() -> None:
    from agents.hitl import clear_approvals_for_tests

    clear_approvals_for_tests()


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flags_default_off(self) -> None:
        from config import approvals_json_off_enabled, approvals_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"approvals_sqlite": False, "approvals_json_off": False},
        ):
            self.assertFalse(approvals_sqlite_enabled())
            self.assertFalse(approvals_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import approvals_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"approvals_sqlite": False, "approvals_json_off": True},
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(approvals_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import approvals_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={"approvals_sqlite": False, "approvals_json_off": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(approvals_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(approvals_json_off_enabled())


class ApprovalsJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_dual_write_still_writes_json(self) -> None:
        from agents.hitl import clear_approvals_for_tests, enqueue_approval
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = root / "memory" / "pending_approvals.json"
            clear_approvals_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.hitl.data_root", return_value=root),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.approvals_sqlite_enabled", return_value=True),
                patch("config.approvals_json_off_enabled", return_value=False),
            ):
                public = enqueue_approval(
                    kind="shell",
                    summary="keep json",
                    args={"command": "echo hi"},
                    chat_id="c_dual",
                )
                self.assertTrue(json_path.is_file())
                body = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertEqual(body[0]["id"], public["id"])
                store = MigrationStore(db)
                try:
                    hit = store.get_approval(public["id"])
                    self.assertIsNotNone(hit)
                finally:
                    store.close()
                clear_approvals_for_tests()
                close_all_for_tests()

    def test_json_off_enqueue_skips_json(self) -> None:
        from agents.hitl import clear_approvals_for_tests, enqueue_approval, list_pending
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = root / "memory" / "pending_approvals.json"
            clear_approvals_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.hitl.data_root", return_value=root),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.approvals_sqlite_enabled", return_value=True),
                patch("config.approvals_json_off_enabled", return_value=True),
            ):
                public = enqueue_approval(
                    kind="workspace_write",
                    summary="sqlite only",
                    args={"path": "a.txt"},
                    chat_id="c_off",
                )
                self.assertFalse(json_path.exists())
                pending = list_pending(chat_id="c_off")
                self.assertEqual(len(pending), 1)
                self.assertEqual(pending[0]["id"], public["id"])
                store = MigrationStore(db)
                try:
                    hit = store.get_approval(public["id"])
                    self.assertIsNotNone(hit)
                    assert hit is not None
                    self.assertEqual(hit.get("status"), "pending")
                finally:
                    store.close()
                clear_approvals_for_tests()
                close_all_for_tests()

    def test_json_off_roundtrip_after_clear(self) -> None:
        from agents.hitl import clear_approvals_for_tests, enqueue_approval, list_pending
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = root / "memory" / "pending_approvals.json"
            clear_approvals_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.hitl.data_root", return_value=root),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.approvals_sqlite_enabled", return_value=True),
                patch("config.approvals_json_off_enabled", return_value=True),
            ):
                public = enqueue_approval(
                    kind="google",
                    summary="reload me",
                    args={"op": "gmail_send"},
                    chat_id="c_reload",
                )
                aid = public["id"]
                clear_approvals_for_tests()
                close_all_for_tests()
                again = list_pending(chat_id="c_reload")
                self.assertEqual(len(again), 1)
                self.assertEqual(again[0]["id"], aid)
                self.assertEqual(again[0]["summary"], "reload me")
                self.assertFalse(json_path.exists())
                clear_approvals_for_tests()
                close_all_for_tests()

    def test_json_off_resolve_updates_sqlite(self) -> None:
        from agents.hitl import (
            clear_approvals_for_tests,
            enqueue_approval,
            list_pending,
            resolve_approval,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            clear_approvals_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.hitl.data_root", return_value=root),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.approvals_sqlite_enabled", return_value=True),
                patch("config.approvals_json_off_enabled", return_value=True),
            ):
                public = enqueue_approval(
                    kind="shell",
                    summary="deny me",
                    args={"command": "echo x"},
                    chat_id="c_deny",
                    execute=lambda: "ran",
                )
                aid = public["id"]
                denied = resolve_approval(aid, False, chat_id="c_deny")
                self.assertTrue(denied.get("ok"))
                self.assertEqual(len(list_pending(chat_id="c_deny")), 0)
                store = MigrationStore(db)
                try:
                    hit = store.get_approval(aid)
                    self.assertIsNotNone(hit)
                    assert hit is not None
                    self.assertEqual(hit.get("status"), "denied")
                finally:
                    store.close()
                clear_approvals_for_tests()
                close_all_for_tests()
                # After reload, denied row must not reappear as pending.
                self.assertEqual(len(list_pending(chat_id="c_deny")), 0)
                clear_approvals_for_tests()
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem = root / "memory"
            mem.mkdir(parents=True)
            (mem / "pending_approvals.json").write_text("[]\n", encoding="utf-8")
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertTrue(kinds["pending_approvals"].exists)
            self.assertIn("PROMETHEUS_APPROVALS_JSON_OFF", kinds["pending_approvals"].note)


if __name__ == "__main__":
    unittest.main()
