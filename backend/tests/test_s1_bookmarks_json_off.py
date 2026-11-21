"""S1 bookmarks JSON-off cutover foundations (Wave62).

Oracles (8):
1. Flags default off
2. json_off fail-closed without bookmarks_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes bookmarks.json
5. json_off+sqlite add does not write bookmarks.json
6. Roundtrip after clear_bookmarks_for_tests reloads from SQLite (skips JSON)
7. Remove under json_off purges SQLite; reload does not resurrect
8. Inventory notes json_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing bookmarks.json files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_BOOKMARKS_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_BOOKMARKS_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSON_OFF, None)


def _reset() -> None:
    try:
        from memory.bookmarks import clear_bookmarks_for_tests

        clear_bookmarks_for_tests()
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
        from config import bookmarks_json_off_enabled, bookmarks_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"bookmarks_sqlite": False, "bookmarks_json_off": False},
        ):
            self.assertFalse(bookmarks_sqlite_enabled())
            self.assertFalse(bookmarks_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import bookmarks_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"bookmarks_sqlite": False, "bookmarks_json_off": True},
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(bookmarks_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import bookmarks_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={"bookmarks_sqlite": False, "bookmarks_json_off": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(bookmarks_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(bookmarks_json_off_enabled())


class BookmarksJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_dual_write_still_writes_json(self) -> None:
        from memory.bookmarks import add_bookmark, clear_bookmarks_for_tests
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = root / "memory" / "bookmarks.json"
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch("config.bookmarks_json_off_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    rec = add_bookmark("c1", "keep json", title="dual")
                    self.assertTrue(rec.get("id"))
                    self.assertTrue(json_path.is_file())
                    body = json.loads(json_path.read_text(encoding="utf-8"))
                    self.assertEqual(body[0]["content"], "keep json")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_bookmark(rec["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("content"), "keep json")
                    finally:
                        mig.close()
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_json_off_add_skips_json(self) -> None:
        from memory.bookmarks import add_bookmark, clear_bookmarks_for_tests, list_bookmarks
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = root / "memory" / "bookmarks.json"
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch("config.bookmarks_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    rec = add_bookmark("c_off", "sqlite only", title="off")
                    self.assertTrue(rec.get("id"))
                    self.assertFalse(json_path.exists())
                    listed = list_bookmarks()
                    self.assertEqual(len(listed), 1)
                    self.assertEqual(listed[0]["content"], "sqlite only")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_bookmark(rec["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("content"), "sqlite only")
                    finally:
                        mig.close()
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_json_off_roundtrip_after_clear(self) -> None:
        from memory.bookmarks import (
            add_bookmark,
            clear_bookmarks_for_tests,
            list_bookmarks,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = root / "memory" / "bookmarks.json"
            # Stale JSON must be ignored when json_off is armed.
            json_path.write_text(
                '[{"id":"stale","chat_id":"c","title":"stale","content":"stale json",'
                '"created_at":1}]',
                encoding="utf-8",
            )
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch("config.bookmarks_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    public = add_bookmark("c_reload", "reload me", title="reload")
                    bid = public["id"]
                    clear_bookmarks_for_tests()
                    close_all_for_tests()
                    again = list_bookmarks()
                    self.assertEqual(len(again), 1)
                    self.assertEqual(again[0]["id"], bid)
                    self.assertEqual(again[0]["content"], "reload me")
                    texts = [r.get("content") for r in again]
                    self.assertNotIn("stale json", texts)
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(json_path.is_file())
                    self.assertIn("stale json", json_path.read_text(encoding="utf-8"))
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_json_off_remove_purges_sqlite(self) -> None:
        from memory.bookmarks import (
            add_bookmark,
            clear_bookmarks_for_tests,
            list_bookmarks,
            remove_bookmark,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            json_path = root / "memory" / "bookmarks.json"
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch("config.bookmarks_json_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    rec = add_bookmark("c_deny", "purge me", title="purge")
                    bid = rec["id"]
                    self.assertFalse(json_path.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_bookmark(bid))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    self.assertTrue(remove_bookmark(bid))
                    self.assertEqual(len(list_bookmarks()), 0)
                    self.assertFalse(json_path.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_bookmark(bid))
                        self.assertEqual(mig.count_bookmarks(), 0)
                    finally:
                        mig.close()
                    clear_bookmarks_for_tests()
                    close_all_for_tests()
                    # After reload, purged row must not reappear.
                    self.assertEqual(len(list_bookmarks()), 0)
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem = root / "memory"
            mem.mkdir(parents=True)
            (mem / "bookmarks.json").write_text(
                '[{"id":"b1","chat_id":"c","title":"t","content":"x","created_at":1}]',
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertTrue(kinds["bookmarks"].exists)
            note = kinds["bookmarks"].note or ""
            self.assertIn("PROMETHEUS_BOOKMARKS_JSON_OFF", note)
            self.assertIn("fail-closed", note)


if __name__ == "__main__":
    unittest.main()
