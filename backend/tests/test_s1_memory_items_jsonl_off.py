"""S1 memory-items JSONL-off cutover foundations (Wave60).

Oracles (8):
1. Flags default off
2. jsonl_off fail-closed without memory_items_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, jsonl_off off) still writes items.jsonl
5. jsonl_off+sqlite persist does not write items.jsonl
6. Roundtrip: new MemoryStore().load() reloads from SQLite (skips JSONL)
7. Delete under jsonl_off purges SQLite; reload does not resurrect
8. Inventory notes jsonl_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing items.jsonl files.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_MEMORY_ITEMS_SQLITE"
ENV_JSONL_OFF = "PROMETHEUS_MEMORY_ITEMS_JSONL_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSONL_OFF, None)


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

    def test_flags_default_off(self) -> None:
        from config import memory_items_jsonl_off_enabled, memory_items_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "memory_items_sqlite": False,
                "memory_items_jsonl_off": False,
            },
        ):
            self.assertFalse(memory_items_sqlite_enabled())
            self.assertFalse(memory_items_jsonl_off_enabled())

    def test_jsonl_off_fail_closed_without_sqlite(self) -> None:
        from config import memory_items_jsonl_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "memory_items_sqlite": False,
                "memory_items_jsonl_off": True,
            },
        ):
            os.environ[ENV_JSONL_OFF] = "1"
            self.assertFalse(memory_items_jsonl_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import memory_items_jsonl_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "memory_items_sqlite": False,
                "memory_items_jsonl_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSONL_OFF] = "true"
            self.assertTrue(memory_items_jsonl_off_enabled())
            os.environ[ENV_JSONL_OFF] = "0"
            self.assertFalse(memory_items_jsonl_off_enabled())


class MemoryItemsJsonlOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset_migration()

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
                    patch("config.memory_items_jsonl_off_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    saved = store.add_fact("keep jsonl", key="dual")
                    self.assertTrue(saved)
                    self.assertTrue(items.is_file())
                    self.assertIn("keep jsonl", items.read_text(encoding="utf-8"))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_memory_item(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("text"), "keep jsonl")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_jsonl_off_persist_skips_jsonl(self) -> None:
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
                    patch("config.memory_items_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    saved = store.add_fact("sqlite only", key="off")
                    self.assertTrue(saved)
                    self.assertFalse(items.exists())
                    facts = store.list_facts()
                    self.assertEqual(len(facts), 1)
                    self.assertEqual(facts[0]["text"], "sqlite only")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_memory_item(saved["id"])
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("text"), "sqlite only")
                        self.assertFalse(hit.get("_tombstoned"))
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_jsonl_off_roundtrip_after_reload(self) -> None:
        from memory.store import MemoryStore
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            # Stale JSONL must be ignored when jsonl_off is armed.
            items.write_text(
                '{"id":"stale","text":"stale jsonl","summary":"s","source_type":"note",'
                '"source_id":"s","metadata":{},"embedding":null}\n',
                encoding="utf-8",
            )
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch("config.memory_items_sqlite_enabled", return_value=True),
                    patch("config.memory_items_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    saved = store.add_fact("reload me", key="reload")
                    self.assertTrue(saved)
                    fid = saved["id"]
                    close_all_for_tests()
                    again = MemoryStore()
                    n = again.load()
                    self.assertGreaterEqual(n, 1)
                    facts = again.list_facts()
                    texts = [f.get("text") for f in facts]
                    self.assertIn("reload me", texts)
                    self.assertNotIn("stale jsonl", texts)
                    hit = again._chunk(fid)
                    self.assertIsNotNone(hit)
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(items.is_file())
                    self.assertIn("stale jsonl", items.read_text(encoding="utf-8"))
            finally:
                close_all_for_tests()

    def test_jsonl_off_delete_purges_sqlite(self) -> None:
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
                    patch("config.memory_items_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    store.add(
                        Chunk(
                            chunk_id="note_gone",
                            content="ephemeral note",
                            source_type="note",
                            source_id="t",
                            summary="ephemeral note",
                            metadata={},
                        ),
                        [],
                    )
                    store.persist()
                    self.assertFalse(items.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNotNone(mig.get_memory_item("note_gone"))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    self.assertTrue(store.delete("note_gone", tombstone=False))
                    self.assertFalse(items.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_memory_item("note_gone"))
                    finally:
                        mig.close()
                    close_all_for_tests()
                    again = MemoryStore()
                    again.load()
                    self.assertIsNone(again._chunk("note_gone"))
            finally:
                close_all_for_tests()

    def test_inventory_notes_jsonl_off(self) -> None:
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
            self.assertIn("PROMETHEUS_MEMORY_ITEMS_JSONL_OFF", note)
            self.assertIn("fail-closed", note)


if __name__ == "__main__":
    unittest.main()
