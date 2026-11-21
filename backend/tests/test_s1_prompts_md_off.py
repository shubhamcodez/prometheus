"""S1 prompts/identity markdown-off cutover foundations (Wave70).

Oracles (8):
1. Flags default off
2. md_off fail-closed without prompts_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, md_off off) still writes markdown
5. md_off+sqlite write does not write identity/*.md
6. read_identity after close_all reloads from SQLite (skips stale markdown)
7. format_identity_for_prompt under md_off uses SQLite (ignores stale .md)
8. Inventory notes md_off honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing identity markdown files.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_PROMPTS_SQLITE"
ENV_MD_OFF = "PROMETHEUS_PROMPTS_MD_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_MD_OFF, None)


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

    def test_flags_default_off(self) -> None:
        from config import prompts_md_off_enabled, prompts_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "prompts_sqlite": False,
                "prompts_md_off": False,
            },
        ):
            self.assertFalse(prompts_sqlite_enabled())
            self.assertFalse(prompts_md_off_enabled())

    def test_md_off_fail_closed_without_sqlite(self) -> None:
        from config import prompts_md_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "prompts_sqlite": False,
                "prompts_md_off": True,
            },
        ):
            os.environ[ENV_MD_OFF] = "1"
            self.assertFalse(prompts_md_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import prompts_md_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "prompts_sqlite": False,
                "prompts_md_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_MD_OFF] = "true"
            self.assertTrue(prompts_md_off_enabled())
            os.environ[ENV_MD_OFF] = "0"
            self.assertFalse(prompts_md_off_enabled())


class PromptsMdOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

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
                    patch("config.prompts_md_off_enabled", return_value=False),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(soul="# SOUL\nkeep md\n")
                    soul_path = root / "identity" / "SOUL.md"
                    self.assertTrue(soul_path.is_file())
                    self.assertIn("keep md", soul_path.read_text(encoding="utf-8"))
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_prompt("soul", "identity/SOUL.md")
                        self.assertIsNotNone(hit)
                        self.assertIn("keep md", hit.get("body") or "")
                    finally:
                        mig.close()
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_md_off_write_skips_markdown(self) -> None:
        from memory.identity import clear_identity_for_tests, read_identity, write_identity
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            soul_path = root / "identity" / "SOUL.md"
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=True),
                    patch("config.prompts_md_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(soul="# SOUL\nmd off body\n", user="# USER\nbob\n")
                    self.assertFalse(soul_path.exists())
                    self.assertFalse((root / "identity" / "USER.md").exists())
                    loaded = read_identity()
                    self.assertIn("md off body", loaded.get("soul") or "")
                    self.assertIn("bob", loaded.get("user") or "")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_prompt("soul", "identity/SOUL.md")
                        self.assertIsNotNone(hit)
                        self.assertIn("md off body", hit.get("body") or "")
                        self.assertEqual(mig.count_prompts(), 2)
                    finally:
                        mig.close()
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_md_off_read_ignores_stale_markdown(self) -> None:
        from memory.identity import clear_identity_for_tests, read_identity, write_identity
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            ident = root / "identity"
            ident.mkdir(parents=True)
            stale = ident / "SOUL.md"
            stale.write_text("# SOUL\nstale markdown on disk\n", encoding="utf-8")
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=True),
                    patch("config.prompts_md_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(soul="# SOUL\nsqlite authoritative\n")
                    close_all_for_tests()
                    again = read_identity()
                    self.assertIn("sqlite authoritative", again.get("soul") or "")
                    self.assertNotIn("stale markdown", again.get("soul") or "")
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(stale.is_file())
                    self.assertIn("stale markdown", stale.read_text(encoding="utf-8"))
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_md_off_format_uses_sqlite(self) -> None:
        from memory.identity import (
            clear_identity_for_tests,
            format_identity_for_prompt,
            write_identity,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "store_migration.sqlite"
            ident = root / "identity"
            ident.mkdir(parents=True)
            (ident / "SOUL.md").write_text(
                "# SOUL\nformat should ignore me\n", encoding="utf-8"
            )
            clear_identity_for_tests()
            close_all_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("memory.identity.data_root", return_value=root),
                    patch("config.prompts_sqlite_enabled", return_value=True),
                    patch("config.prompts_md_off_enabled", return_value=True),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    write_identity(
                        soul="# SOUL\nformat from sqlite\n",
                        user="# USER\ncarol\n",
                    )
                    close_all_for_tests()
                    text = format_identity_for_prompt()
                    self.assertIn("format from sqlite", text)
                    self.assertIn("carol", text)
                    self.assertNotIn("format should ignore me", text)
            finally:
                clear_identity_for_tests()
                close_all_for_tests()

    def test_inventory_notes_md_off(self) -> None:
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
            self.assertIn("PROMETHEUS_PROMPTS_MD_OFF", note)
            self.assertIn("fail-closed", note)


if __name__ == "__main__":
    unittest.main()
