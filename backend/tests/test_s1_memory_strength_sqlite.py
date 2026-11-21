"""S1 memory-strength SQLite dual-write foundations (Wave82).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off reinforce writes strength.json only (no migration SQLite row)
4. Flag-on dual-write still writes strength.json and upserts SQLite
5. Idempotent re-reinforce updates the same SQLite row
6. Forget purges SQLite row while rewriting strength.json
7. list_product_memory_strength returns dual-written overlay map
8. Inventory notes memory_strength_sqlite honesty

Does **not** claim S1 Go, product-default-on, JSON-off, leap, or Actions.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_MEMORY_STRENGTH_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


def _reset() -> None:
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
        from config import memory_strength_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"memory_strength_sqlite": False},
        ):
            self.assertFalse(memory_strength_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import memory_strength_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"memory_strength_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(memory_strength_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(memory_strength_sqlite_enabled())


class MemoryStrengthDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_json_only(self) -> None:
        from memory.schemas import Chunk
        from memory.store import MemoryStore
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            strength = root / "memory" / "strength.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch(
                        "config.memory_strength_sqlite_enabled",
                        return_value=False,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    store.add(
                        Chunk(
                            chunk_id="c_off",
                            content="alpha token",
                            source_type="chat",
                            source_id="s",
                        ),
                        [1.0, 0.0],
                    )
                    store.search(
                        [1.0, 0.0], top_k=1, query_text="alpha", reinforce=True
                    )
                    self.assertTrue(strength.is_file())
                    self.assertFalse(db.is_file())
            finally:
                close_all_for_tests()

    def test_dual_write_still_writes_json(self) -> None:
        from memory.schemas import Chunk
        from memory.store import MemoryStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            strength = root / "memory" / "strength.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch(
                        "config.memory_strength_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    store.add(
                        Chunk(
                            chunk_id="c_dual",
                            content="alpha token",
                            source_type="chat",
                            source_id="s",
                        ),
                        [1.0, 0.0],
                    )
                    store.search(
                        [1.0, 0.0], top_k=1, query_text="alpha", reinforce=True
                    )
                    self.assertTrue(strength.is_file())
                    side = json.loads(strength.read_text(encoding="utf-8"))
                    self.assertIn("c_dual", side)
                    live = float(side["c_dual"]["strength"])
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_memory_strength("c_dual")
                        self.assertIsNotNone(hit)
                        self.assertEqual(float(hit.get("strength") or 0), live)
                        self.assertEqual(mig.count_memory_strength(), 1)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_idempotent_rereinforce_updates_same_row(self) -> None:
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
                    patch(
                        "config.memory_strength_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    store.add(
                        Chunk(
                            chunk_id="c_idem",
                            content="alpha token",
                            source_type="chat",
                            source_id="s",
                        ),
                        [1.0, 0.0],
                    )
                    store.search(
                        [1.0, 0.0], top_k=1, query_text="alpha", reinforce=True
                    )
                    store.search(
                        [1.0, 0.0], top_k=1, query_text="alpha", reinforce=True
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_memory_strength(), 1)
                        hit = mig.get_memory_strength("c_idem")
                        self.assertIsNotNone(hit)
                        self.assertGreaterEqual(float(hit.get("strength") or 0), 3.0)
                        self.assertGreaterEqual(int(hit.get("uses") or 0), 2)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_forget_purges_sqlite_row(self) -> None:
        from memory.schemas import Chunk
        from memory.store import MemoryStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            strength = root / "memory" / "strength.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch(
                        "config.memory_strength_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    store.add(
                        Chunk(
                            chunk_id="c_forget",
                            content="alpha token",
                            source_type="chat",
                            source_id="s",
                        ),
                        [1.0, 0.0],
                    )
                    store.search(
                        [1.0, 0.0], top_k=1, query_text="alpha", reinforce=True
                    )
                    store._forget_strength("c_forget")
                    side = json.loads(strength.read_text(encoding="utf-8"))
                    self.assertNotIn("c_forget", side)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_memory_strength("c_forget"))
                        self.assertEqual(mig.count_memory_strength(), 0)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_list_product_memory_strength_map(self) -> None:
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
                    patch(
                        "config.memory_strength_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = MemoryStore()
                    store.add(
                        Chunk(
                            chunk_id="c_list",
                            content="alpha token",
                            source_type="chat",
                            source_id="s",
                        ),
                        [1.0, 0.0],
                    )
                    store.search(
                        [1.0, 0.0], top_k=1, query_text="alpha", reinforce=True
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        mapped = mig.list_product_memory_strength()
                        self.assertIn("c_list", mapped)
                        self.assertGreater(
                            float(mapped["c_list"].get("strength") or 0), 1.0
                        )
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_inventory_notes_strength_sqlite(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            (root / "memory" / "strength.json").write_text(
                '{"c1":{"strength":2.0,"last_used":1.0,"uses":1}}',
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {item.kind: item for item in report.files}
            self.assertIn("memory_strength", kinds)
            note = kinds["memory_strength"].note or ""
            self.assertIn("PROMETHEUS_MEMORY_STRENGTH_SQLITE", note)
            self.assertIn("Wave82", note)
            self.assertTrue(kinds["memory_strength"].exists)
            self.assertEqual(kinds["memory_strength"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
