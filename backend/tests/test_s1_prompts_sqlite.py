"""S1 prompts/identity SQLite dual-write foundations (Wave69).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off write_identity writes markdown only (no migration SQLite row)
4. Flag-on dual-write still writes markdown and upserts SQLite
5. Idempotent re-write updates one SQLite row (product upsert, not import quarantine)
6. Partial write (soul only) upserts only that kind
7. List product prompts returns dual-written bodies
8. Inventory notes dual-write honesty

Does **not** claim S1 Go, product-default-on, md-off, leap, or Actions.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_PROMPTS_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


def _reset() -> None:
    try:
        from memory.identity import clear_identity_for_tests

        clear_identity_for_tests()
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
        from config import prompts_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"prompts_sqlite": False},
        ):
            self.assertFalse(prompts_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import prompts_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"prompts_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(prompts_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(prompts_sqlite_enabled())


class PromptsDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_markdown_only(self) -> None:
        from memory.identity import clear_identity_for_tests, write_identity
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(soul="# SOUL\noff only\n")
                    soul_path = root / "identity" / "SOUL.md"
                    self.assertTrue(soul_path.is_file())
                    self.assertIn("off only", soul_path.read_text(encoding="utf-8"))
                    self.assertFalse(db.is_file())
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_dual_write_still_writes_markdown(self) -> None:
        from memory.identity import clear_identity_for_tests, write_identity
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(soul="# SOUL\ndual write\n", user="# USER\nalice\n")
                    soul_path = root / "identity" / "SOUL.md"
                    self.assertTrue(soul_path.is_file())
                    self.assertIn("dual write", soul_path.read_text(encoding="utf-8"))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_prompt("soul", "identity/SOUL.md")
                        self.assertIsNotNone(hit)
                        self.assertIn("dual write", hit.get("body") or "")
                        user = mig.get_prompt("user", "identity/USER.md")
                        self.assertIsNotNone(user)
                        self.assertIn("alice", user.get("body") or "")
                        self.assertEqual(mig.count_prompts(), 2)
                    finally:
                        mig.close()
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_rewrite_updates_same_row(self) -> None:
        from memory.identity import clear_identity_for_tests, write_identity
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(soul="# SOUL\nv1\n")
                    write_identity(soul="# SOUL\nv2 rewritten\n")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_prompts(), 1)
                        hit = mig.get_prompt("soul", "identity/SOUL.md")
                        self.assertIsNotNone(hit)
                        self.assertIn("v2 rewritten", hit.get("body") or "")
                        self.assertNotIn("v1\n", hit.get("body") or "")
                    finally:
                        mig.close()
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_partial_write_only_upserts_named_kinds(self) -> None:
        from memory.identity import clear_identity_for_tests, write_identity
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(soul="# SOUL\nonly soul\n")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(mig.count_prompts(), 1)
                        self.assertIsNotNone(mig.get_prompt("soul"))
                        self.assertIsNone(mig.get_prompt("user", "identity/USER.md"))
                    finally:
                        mig.close()
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_list_product_prompts(self) -> None:
        from memory.identity import clear_identity_for_tests, write_identity
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(
                        soul="# SOUL\nlist me\n",
                        memory="# MEMORY\nnote\n",
                    )
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        rows = mig.list_product_prompts()
                        kinds = {r.get("kind") for r in rows}
                        self.assertEqual(kinds, {"soul", "memory"})
                        by_kind = {r["kind"]: r for r in rows}
                        self.assertIn("list me", by_kind["soul"]["body"])
                        self.assertIn("note", by_kind["memory"]["body"])
                    finally:
                        mig.close()
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_inventory_notes_dual_write(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ident = root / "identity"
            ident.mkdir(parents=True)
            (ident / "SOUL.md").write_text("# SOUL\nx\n", encoding="utf-8")
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("prompts", kinds)
            note = kinds["prompts"].note or ""
            self.assertIn("PROMETHEUS_PROMPTS_SQLITE", note)
            self.assertIn("default off", note)
            self.assertEqual(kinds["prompts"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
