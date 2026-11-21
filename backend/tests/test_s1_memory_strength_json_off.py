"""S1 memory-strength JSON-off cutover foundations (Wave83).

Oracles (8):
1. Flags default off
2. json_off fail-closed without memory_strength_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes strength.json
5. json_off+sqlite reinforce does not write strength.json
6. Roundtrip after close_all reloads from SQLite (skips stale strength.json)
7. Forget under json_off updates SQLite; reload does not resurrect
8. Inventory notes json_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing strength.json files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_MEMORY_STRENGTH_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_MEMORY_STRENGTH_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSON_OFF, None)


def _reset() -> None:
    try:
        from memory.store import clear_strength_cache_for_tests

        clear_strength_cache_for_tests()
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
            memory_strength_json_off_enabled,
            memory_strength_sqlite_enabled,
        )

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "memory_strength_sqlite": False,
                "memory_strength_json_off": False,
            },
        ):
            self.assertFalse(memory_strength_sqlite_enabled())
            self.assertFalse(memory_strength_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import memory_strength_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "memory_strength_sqlite": False,
                "memory_strength_json_off": True,
            },
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(memory_strength_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import memory_strength_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "memory_strength_sqlite": False,
                "memory_strength_json_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(memory_strength_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(memory_strength_json_off_enabled())


class MemoryStrengthJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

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
                        "config.memory_strength_json_off_enabled",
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
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_json_off_reinforce_skips_json(self) -> None:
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
                        "config.memory_strength_json_off_enabled",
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
                    self.assertFalse(strength.exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_memory_strength("c_off")
                        self.assertIsNotNone(hit)
                        self.assertGreater(
                            float(hit.get("strength") or 0), 1.0
                        )
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_json_off_roundtrip_ignores_stale_json(self) -> None:
        from memory.schemas import Chunk
        from memory.store import (
            MemoryStore,
            clear_strength_cache_for_tests,
            _read_strength_file,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            strength = root / "memory" / "strength.json"
            db = root / "runtime" / "store_migration.sqlite"
            # Stale JSON must be ignored when json_off is armed.
            strength.write_text(
                json.dumps(
                    {
                        "stale": {
                            "strength": 99.0,
                            "last_used": 1.0,
                            "uses": 9,
                        }
                    }
                ),
                encoding="utf-8",
            )
            close_all_for_tests()
            clear_strength_cache_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch(
                        "config.memory_strength_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "config.memory_strength_json_off_enabled",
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
                            chunk_id="c_reload",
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
                    clear_strength_cache_for_tests()
                    mapped = _read_strength_file()
                    self.assertIn("c_reload", mapped)
                    self.assertNotIn("stale", mapped)
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(strength.is_file())
                    body = strength.read_text(encoding="utf-8")
                    self.assertIn("stale", body)
                    self.assertNotIn("c_reload", body)
            finally:
                close_all_for_tests()
                clear_strength_cache_for_tests()

    def test_json_off_forget_does_not_resurrect(self) -> None:
        from memory.schemas import Chunk
        from memory.store import (
            MemoryStore,
            clear_strength_cache_for_tests,
            _read_strength_file,
        )
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir(parents=True)
            items = root / "memory" / "items.jsonl"
            strength = root / "memory" / "strength.json"
            db = root / "runtime" / "store_migration.sqlite"
            strength.write_text(
                json.dumps(
                    {
                        "ghost": {
                            "strength": 50.0,
                            "last_used": 1.0,
                            "uses": 5,
                        }
                    }
                ),
                encoding="utf-8",
            )
            close_all_for_tests()
            clear_strength_cache_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.store._items_path", return_value=items),
                    patch(
                        "config.memory_strength_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "config.memory_strength_json_off_enabled",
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
                    # Stale seed file may remain; product path must not rewrite.
                    self.assertTrue(strength.is_file())
                    body = strength.read_text(encoding="utf-8")
                    self.assertIn("ghost", body)
                    self.assertNotIn("c_forget", body)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(mig.get_memory_strength("c_forget"))
                        self.assertIsNone(mig.get_memory_strength("ghost"))
                        self.assertEqual(mig.count_memory_strength(), 0)
                    finally:
                        mig.close()
                    close_all_for_tests()
                    clear_strength_cache_for_tests()
                    # After reload, forgotten id stays gone; ghost ignored.
                    mapped = _read_strength_file()
                    self.assertNotIn("c_forget", mapped)
                    self.assertNotIn("ghost", mapped)
            finally:
                close_all_for_tests()
                clear_strength_cache_for_tests()

    def test_inventory_notes_json_off(self) -> None:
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
            self.assertIn("PROMETHEUS_MEMORY_STRENGTH_JSON_OFF", note)
            self.assertIn("fail-closed", note)
            self.assertIn("Wave83", note)
            self.assertEqual(kinds["memory_strength"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
