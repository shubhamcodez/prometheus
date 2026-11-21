"""S4 learning-store SQLite dual-write foundations (Wave73).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off append writes JSONL only (no migration SQLite row)
4. Flag-on dual-write still writes JSONL and upserts SQLite
5. Practice + assessment + progress yield three SQLite rows
6. delete_owner purges owner SQLite rows and mirrors tombstone
7. list_product_learning_records returns dual-written bodies
8. Inventory notes dual-write honesty

Does **not** claim S4 Go, product-default-on, JSONL-off, attested pilot,
leap, or Actions.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_LEARNING_SQLITE"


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
        from config import learning_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"learning_sqlite": False},
        ):
            self.assertFalse(learning_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import learning_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"learning_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(learning_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(learning_sqlite_enabled())


class LearningDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_jsonl_only(self) -> None:
        from learning.store import LearningStore
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            learn = root / "learning"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch("config.learning_sqlite_enabled", return_value=False),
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
                            "prompt": "flag off only",
                        }
                    )
                    self.assertTrue((learn / "practice.jsonl").is_file())
                    self.assertFalse(db.is_file())
            finally:
                close_all_for_tests()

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
                            "prompt": "dual write",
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
                        self.assertEqual(hit.get("prompt"), "dual write")
                        self.assertEqual(mig.count_learning_records(), 1)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_three_kinds_three_rows(self) -> None:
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
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = LearningStore(root=learn)
                    store.append_practice(
                        {
                            "owner_id": "owner_many",
                            "item_id": "item_many",
                            "skill_id": "py",
                        }
                    )
                    store.append_assessment(
                        {
                            "owner_id": "owner_many",
                            "assessment_id": "assess_many",
                            "skill_id": "py",
                            "passed": True,
                        }
                    )
                    store.append_progress(
                        {
                            "owner_id": "owner_many",
                            "assessment_id": "assess_many",
                            "skill_id": "py",
                            "kind": "mastery_evidence",
                            "passed": True,
                        }
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(
                            mig.count_learning_records(owner_id="owner_many"), 3
                        )
                        listed = mig.list_product_learning_records(
                            owner_id="owner_many"
                        )
                        self.assertEqual(len(listed), 3)
                        kinds = {row.get("_kind") for row in listed}
                        self.assertEqual(
                            kinds, {"practice", "assessments", "progress"}
                        )
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_delete_owner_purges_sqlite_and_mirrors_tombstone(self) -> None:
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
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = LearningStore(root=learn)
                    store.append_practice(
                        {
                            "owner_id": "owner_del",
                            "item_id": "item_del",
                            "skill_id": "py",
                        }
                    )
                    store.append_practice(
                        {
                            "owner_id": "owner_keep",
                            "item_id": "item_keep",
                            "skill_id": "py",
                        }
                    )
                    report = store.delete_owner("owner_del")
                    self.assertTrue(report.get("ok"))
                    self.assertEqual(report.get("deleted", {}).get("practice"), 1)
                    practice = store.list_practice()
                    self.assertEqual(len(practice), 1)
                    self.assertEqual(practice[0].get("owner_id"), "owner_keep")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertIsNone(
                            mig.get_learning_record("practice_item:item_del")
                        )
                        kept = mig.get_learning_record("practice_item:item_keep")
                        self.assertIsNotNone(kept)
                        tombs = mig.list_product_learning_records(
                            owner_id="owner_del", kind="tombstone"
                        )
                        self.assertEqual(len(tombs), 1)
                        self.assertEqual(
                            tombs[0].get("kind"), "learning_delete"
                        )
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_list_product_learning_records(self) -> None:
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
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = LearningStore(root=learn)
                    store.append_assessment(
                        {
                            "owner_id": "owner_list",
                            "assessment_id": "assess_list",
                            "skill_id": "js",
                            "passed": False,
                        }
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        rows = mig.list_product_learning_records(
                            kind="assessments"
                        )
                        self.assertEqual(len(rows), 1)
                        self.assertEqual(rows[0].get("assessment_id"), "assess_list")
                        self.assertEqual(rows[0].get("_kind"), "assessments")
                        self.assertEqual(
                            rows[0].get("_record_id"), "assessment:assess_list"
                        )
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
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
            self.assertIn("PROMETHEUS_LEARNING_SQLITE", note)
            self.assertIn("default off", note)
            self.assertEqual(kinds["learning"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
