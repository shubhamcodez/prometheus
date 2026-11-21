"""S4 learning-store JSONL-off cutover foundations (Wave74).

Oracles (8):
1. Flags default off
2. jsonl_off fail-closed without learning_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, jsonl_off off) still writes learning JSONL
5. jsonl_off+sqlite write does not write learning/*.jsonl
6. list_* after close_all reloads from SQLite (skips stale JSONL)
7. delete_owner under jsonl_off purges SQLite; list does not resurrect from stale JSONL
8. Inventory notes jsonl_off honesty

Does **not** claim S4 Go, product-default-on, leap, Actions, attested pilot,
or wipe of existing learning JSONL files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_LEARNING_SQLITE"
ENV_JSONL_OFF = "PROMETHEUS_LEARNING_JSONL_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSONL_OFF, None)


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

    def test_flags_default_off(self) -> None:
        from config import learning_jsonl_off_enabled, learning_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "learning_sqlite": False,
                "learning_jsonl_off": False,
            },
        ):
            self.assertFalse(learning_sqlite_enabled())
            self.assertFalse(learning_jsonl_off_enabled())

    def test_jsonl_off_fail_closed_without_sqlite(self) -> None:
        from config import learning_jsonl_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "learning_sqlite": False,
                "learning_jsonl_off": True,
            },
        ):
            os.environ[ENV_JSONL_OFF] = "1"
            self.assertFalse(learning_jsonl_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import learning_jsonl_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "learning_sqlite": False,
                "learning_jsonl_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSONL_OFF] = "true"
            self.assertTrue(learning_jsonl_off_enabled())
            os.environ[ENV_JSONL_OFF] = "0"
            self.assertFalse(learning_jsonl_off_enabled())


class LearningJsonlOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_dual_write_still_writes_jsonl(self) -> None:
        from learning.store import LearningStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            learn = root / "learning"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.learning_sqlite_enabled", return_value=True),
                    patch("config.learning_jsonl_off_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = LearningStore(root=learn)
                    store.append_practice(
                        {
                            "owner_id": "owner_dual",
                            "item_id": "item_dual",
                            "skill_id": "py",
                            "prompt": "keep jsonl",
                        }
                    )
                    path = learn / "practice.jsonl"
                    self.assertTrue(path.is_file())
                    line = path.read_text(encoding="utf-8").strip().splitlines()[-1]
                    body = json.loads(line)
                    self.assertEqual(body.get("item_id"), "item_dual")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_learning_record("practice_item:item_dual")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("owner_id"), "owner_dual")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_jsonl_off_write_skips_jsonl(self) -> None:
        from learning.store import LearningStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            learn = root / "learning"
            db = root / "runtime" / "store_migration.sqlite"
            path = learn / "practice.jsonl"
            close_all_for_tests()
            try:
                with (
                    patch("config.learning_sqlite_enabled", return_value=True),
                    patch("config.learning_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = LearningStore(root=learn)
                    store.append_practice(
                        {
                            "owner_id": "owner_off",
                            "item_id": "item_off",
                            "skill_id": "py",
                            "prompt": "sqlite only",
                        }
                    )
                    self.assertFalse(path.exists())
                    loaded = store.list_practice()
                    self.assertEqual(len(loaded), 1)
                    self.assertEqual(loaded[0].get("item_id"), "item_off")
                    self.assertEqual(loaded[0].get("prompt"), "sqlite only")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_learning_record("practice_item:item_off")
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("item_id"), "item_off")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_jsonl_off_list_ignores_stale_jsonl(self) -> None:
        from learning.store import LearningStore
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            learn = root / "learning"
            db = root / "runtime" / "store_migration.sqlite"
            learn.mkdir(parents=True)
            stale = learn / "practice.jsonl"
            stale.write_text(
                json.dumps(
                    {
                        "owner_id": "owner_reload",
                        "item_id": "item_stale",
                        "skill_id": "py",
                        "prompt": "stale jsonl",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch("config.learning_sqlite_enabled", return_value=True),
                    patch("config.learning_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = LearningStore(root=learn)
                    store.append_practice(
                        {
                            "owner_id": "owner_reload",
                            "item_id": "item_sqlite",
                            "skill_id": "py",
                            "prompt": "from sqlite",
                        }
                    )
                    close_all_for_tests()
                    again = LearningStore(root=learn).list_practice()
                    self.assertEqual(len(again), 1)
                    self.assertEqual(again[0].get("item_id"), "item_sqlite")
                    self.assertNotEqual(again[0].get("item_id"), "item_stale")
                    self.assertEqual(again[0].get("prompt"), "from sqlite")
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(stale.is_file())
                    self.assertIn("stale jsonl", stale.read_text(encoding="utf-8"))
            finally:
                close_all_for_tests()

    def test_jsonl_off_delete_owner_does_not_resurrect(self) -> None:
        from learning.store import LearningStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            learn = root / "learning"
            db = root / "runtime" / "store_migration.sqlite"
            learn.mkdir(parents=True)
            stale = learn / "practice.jsonl"
            stale.write_text(
                json.dumps(
                    {
                        "owner_id": "owner_purge",
                        "item_id": "item_ghost",
                        "skill_id": "py",
                        "prompt": "ghost",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch("config.learning_sqlite_enabled", return_value=True),
                    patch("config.learning_jsonl_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = LearningStore(root=learn)
                    store.append_practice(
                        {
                            "owner_id": "owner_purge",
                            "item_id": "item_purge",
                            "skill_id": "py",
                            "prompt": "purge me",
                        }
                    )
                    store.append_practice(
                        {
                            "owner_id": "owner_keep",
                            "item_id": "item_keep",
                            "skill_id": "py",
                            "prompt": "keep me",
                        }
                    )
                    # Stale seed file may remain; product path must not append new rows.
                    self.assertTrue(stale.is_file())
                    body = stale.read_text(encoding="utf-8")
                    self.assertNotIn("item_purge", body)
                    self.assertNotIn("item_keep", body)
                    report = store.delete_owner("owner_purge")
                    self.assertTrue(report.get("ok"))
                    self.assertEqual(report.get("deleted", {}).get("practice"), 1)
                    practice = store.list_practice()
                    self.assertEqual(len(practice), 1)
                    self.assertEqual(practice[0].get("owner_id"), "owner_keep")
                    self.assertFalse((learn / "tombstones.jsonl").exists())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(
                            mig.get_learning_record("practice_item:item_purge")
                        )
                        kept = mig.get_learning_record("practice_item:item_keep")
                        self.assertIsNotNone(kept)
                        tombs = mig.list_product_learning_records(
                            owner_id="owner_purge", kind="tombstone"
                        )
                        self.assertEqual(len(tombs), 1)
                        self.assertEqual(tombs[0].get("kind"), "learning_delete")
                    finally:
                        mig.close()
                    close_all_for_tests()
                    # After reload, purged row must not reappear from stale JSONL.
                    again = LearningStore(root=learn).list_practice()
                    self.assertEqual(len(again), 1)
                    self.assertEqual(again[0].get("item_id"), "item_keep")
                    self.assertTrue(stale.is_file())  # existing files not wiped
            finally:
                close_all_for_tests()

    def test_inventory_notes_jsonl_off(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "learning"
            folder.mkdir(parents=True)
            (folder / "practice.jsonl").write_text(
                '{"owner_id":"o1","item_id":"i1"}\n',
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("learning", kinds)
            note = kinds["learning"].note or ""
            self.assertIn("PROMETHEUS_LEARNING_JSONL_OFF", note)
            self.assertIn("fail-closed", note)
            self.assertEqual(kinds["learning"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
