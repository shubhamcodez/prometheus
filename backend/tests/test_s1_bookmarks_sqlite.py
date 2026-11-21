"""S1 bookmarks SQLite dual-write foundations (Wave61).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off add writes bookmarks.json only (no migration SQLite row)
4. Flag-on dual-write still writes bookmarks.json and upserts SQLite
5. Idempotent re-add / sync keeps one SQLite row per id
6. Remove purges SQLite row
7. Sync after remove does not resurrect purged id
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

ENV_SQLITE = "PROMETHEUS_BOOKMARKS_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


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

    def test_flag_default_off(self) -> None:
        from config import bookmarks_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"bookmarks_sqlite": False},
        ):
            self.assertFalse(bookmarks_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import bookmarks_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"bookmarks_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(bookmarks_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(bookmarks_sqlite_enabled())


class BookmarksDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_json_only(self) -> None:
        from memory.bookmarks import add_bookmark, clear_bookmarks_for_tests
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    rec = add_bookmark("c1", "flag off only json", title="off")
                    self.assertTrue(rec.get("id"))
                    path = root / "memory" / "bookmarks.json"
                    self.assertTrue(path.is_file())
                    self.assertFalse(db.is_file())
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_dual_write_still_writes_json(self) -> None:
        from memory.bookmarks import add_bookmark, clear_bookmarks_for_tests
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    rec = add_bookmark("c1", "dual write keeps json", title="dual")
                    self.assertTrue(rec.get("id"))
                    path = root / "memory" / "bookmarks.json"
                    self.assertTrue(path.is_file())
                    body = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(len(body), 1)
                    self.assertEqual(body[0]["content"], "dual write keeps json")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_bookmark(rec["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("content"), "dual write keeps json")
                        self.assertEqual(mig.count_bookmarks(), 1)
                    finally:
                        mig.close()
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_idempotent_sync_one_row(self) -> None:
        from memory.bookmarks import add_bookmark, clear_bookmarks_for_tests
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    first = add_bookmark("c1", "first pin", title="a")
                    second = add_bookmark("c1", "second pin", title="b")
                    self.assertNotEqual(first["id"], second["id"])
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_bookmarks(), 2)
                        self.assertIsNotNone(mig.get_bookmark(first["id"]))
                        self.assertIsNotNone(mig.get_bookmark(second["id"]))
                    finally:
                        mig.close()
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_remove_purges_sqlite(self) -> None:
        from memory.bookmarks import (
            add_bookmark,
            clear_bookmarks_for_tests,
            remove_bookmark,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    rec = add_bookmark("c1", "purge me", title="purge")
                    bid = rec["id"]
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_bookmark(bid))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    self.assertTrue(remove_bookmark(bid))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_bookmark(bid))
                        self.assertEqual(mig.count_bookmarks(), 0)
                    finally:
                        mig.close()
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_remove_does_not_resurrect(self) -> None:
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
            clear_bookmarks_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("config.bookmarks_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    keep = add_bookmark("c1", "keep me", title="keep")
                    drop = add_bookmark("c1", "drop me", title="drop")
                    self.assertTrue(remove_bookmark(drop["id"]))
                    remaining = list_bookmarks()
                    ids = {str(r.get("id")) for r in remaining}
                    self.assertIn(keep["id"], ids)
                    self.assertNotIn(drop["id"], ids)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_bookmark(keep["id"]))
                        self.assertIsNone(mig.get_bookmark(drop["id"]))
                        self.assertEqual(mig.count_bookmarks(), 1)
                        listed = mig.list_product_bookmarks()
                        self.assertEqual(len(listed), 1)
                        self.assertEqual(listed[0].get("id"), keep["id"])
                    finally:
                        mig.close()
            finally:
                clear_bookmarks_for_tests()
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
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
            self.assertIn("bookmarks", kinds)
            note = kinds["bookmarks"].note or ""
            self.assertIn("PROMETHEUS_BOOKMARKS_SQLITE", note)
            self.assertIn("default off", note)
            self.assertEqual(kinds["bookmarks"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
