"""S1 memory-items SQLite dual-write foundations (Wave59).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off persist writes items.jsonl only (no migration SQLite row)
4. Flag-on dual-write still writes items.jsonl and upserts SQLite
5. Idempotent upsert (re-persist same fact → one SQLite row, updated)
6. Non-tombstone delete purges SQLite row
7. Fact tombstone delete marks SQLite tombstoned (not alive list)
8. Inventory notes dual-write honesty

Does **not** claim S1 Go, product-default-on, JSONL-off, leap, or Actions.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_MEMORY_ITEMS_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


def _reset_migration() -> None:
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset_migration()

    def test_flag_default_off(self) -> None:
        from config import memory_items_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"memory_items_sqlite": False},
        ):
            self.assertFalse(memory_items_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import memory_items_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"memory_items_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(memory_items_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(memory_items_sqlite_enabled())


class MemoryItemsDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset_migration()

    def test_flag_off_writes_jsonl_only(self) -> None:
        from memory.store import MemoryStore
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch("config.memory_items_sqlite_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    saved = store.add_fact("flag off only jsonl", key="off")
                    self.assertTrue(saved)
                    self.assertTrue(items.is_file())
                    self.assertFalse(db.is_file())
            finally:
                close_all_for_tests()

    def test_dual_write_still_writes_jsonl(self) -> None:
        from memory.store import MemoryStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch("config.memory_items_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    saved = store.add_fact("dual write keeps jsonl", key="dual")
                    self.assertTrue(saved)
                    self.assertTrue(items.is_file())
                    body = items.read_text(encoding="utf-8")
                    self.assertIn("dual write keeps jsonl", body)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_memory_item(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("text"), "dual write keeps jsonl")
                        self.assertFalse(hit.get("_tombstoned"))
                        self.assertEqual(mig.count_memory_items(), 1)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_idempotent_upsert_on_repersist(self) -> None:
        from memory.store import MemoryStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch("config.memory_items_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    saved = store.add_fact("idempotent upsert", key="idem")
                    self.assertTrue(saved)
                    # Force a second persist of the same rows.
                    with store._lock:
                        store._dirty = True
                    store.persist()
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_memory_items(), 1)
                        hit = mig.get_memory_item(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("text"), "idempotent upsert")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_non_tombstone_delete_purges_sqlite(self) -> None:
        from memory.schemas import Chunk
        from memory.store import MemoryStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch("config.memory_items_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    store.add(
                        Chunk(
                            chunk_id="note_purge",
                            content="ephemeral note",
                            source_type="note",
                            source_id="t",
                            summary="ephemeral note",
                            metadata={},
                        ),
                        [],
                    )
                    store.persist()
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_memory_item("note_purge"))
                    finally:
                        mig.close()
                    # Re-open shared path so delete dual-write can reuse.
                    close_all_for_tests()
                    self.assertTrue(store.delete("note_purge", tombstone=False))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_memory_item("note_purge"))
                        self.assertEqual(mig.count_memory_items(), 0)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_fact_tombstone_marks_sqlite(self) -> None:
        from memory.store import MemoryStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            tombs = root / "memory" / "tombstones.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch("memory.store._tombstones_path", return_value=tombs),
                    patch("config.memory_items_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    saved = store.add_fact("tombstone me", key="tomb")
                    self.assertTrue(saved)
                    fid = saved["id"]
                    self.assertTrue(store.delete(fid, tombstone=True))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_memory_item(fid)
                        self.assertIsNotNone(hit)
                        self.assertTrue(hit.get("_tombstoned"))
                        alive = mig.list_alive_memory_items()
                        self.assertEqual(alive, [])
                        self.assertEqual(mig.count_memory_items(), 1)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem = root / "memory"
            mem.mkdir(parents=True)
            items = mem / "items.jsonl"
            items.write_text(
                '{"id":"m1","text":"x","summary":"x","source_type":"note",'
                '"source_id":"s","metadata":{},"embedding":null}\n',
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("memory_items", kinds)
            note = kinds["memory_items"].note or ""
            self.assertIn("PROMETHEUS_MEMORY_ITEMS_SQLITE", note)
            self.assertIn("default off", note)


if __name__ == "__main__":
    unittest.main()
