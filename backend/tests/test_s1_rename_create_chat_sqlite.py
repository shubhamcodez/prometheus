"""S1 rename_chat / create_new_chat under chat JSONL-off (Wave58).

Oracles (8):
1. Default (jsonl_off off): create_new_chat still writes a JSONL file
2. jsonl_off+sqlite: create_new_chat skips file, meta exists, list shows id
3. jsonl_off: rename_chat updates SQLite-only title (survives cache clear)
4. jsonl_off: empty create → exists → delete → gone (meta-only CRUD)
5. Default off: rename_chat on SQLite-only id fails (unknown chat)
6. MigrationStore upsert/get/delete_chat_meta helpers
7. Inventory chats note mentions rename_chat/create_new_chat SQLite meta
8. Roundtrip: create + rename + list after cache clear keeps title

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing chat JSONL files on flag arm.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _reset() -> None:
    from memory.chat_log import clear_chat_caches_for_tests
    from runtime.store_migration import close_all_for_tests

    clear_chat_caches_for_tests()
    close_all_for_tests()


class RenameCreateChatSqliteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset()

    def test_default_create_writes_file(self) -> None:
        from memory.chat_log import create_new_chat

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            _reset()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=False),
            ):
                cid = create_new_chat()
                self.assertTrue((chats / f"{cid}.json").is_file())
                _reset()

    def test_jsonl_off_create_skips_file_lists(self) -> None:
        from memory.chat_log import chat_exists, create_new_chat, list_chats
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            _reset()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=True),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                cid = create_new_chat()
                self.assertFalse((chats / f"{cid}.json").exists())
                self.assertTrue(chat_exists(cid))
                ids = {e["id"] for e in list_chats()}
                self.assertIn(cid, ids)
                store = MigrationStore(db)
                try:
                    meta = store.get_chat_meta(cid)
                    self.assertIsNotNone(meta)
                    assert meta is not None
                    self.assertEqual(meta.get("title"), "New chat")
                finally:
                    store.close()
                close_all_for_tests()
                _reset()

    def test_jsonl_off_rename_sqlite_only(self) -> None:
        from memory.chat_log import (
            clear_chat_caches_for_tests,
            commit_chat_message,
            list_chats,
            rename_chat,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            _reset()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=True),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                commit_chat_message(
                    "user",
                    "first line for title",
                    chat_id="chat_ren",
                    idempotency_key="run:ren:user",
                )
                self.assertFalse((chats / "chat_ren.json").exists())
                out = rename_chat("chat_ren", "My Renamed Chat")
                self.assertTrue(out.get("ok"))
                self.assertEqual(out.get("title"), "My Renamed Chat")
                clear_chat_caches_for_tests()
                close_all_for_tests()
                rows = {e["id"]: e for e in list_chats()}
                self.assertIn("chat_ren", rows)
                self.assertEqual(rows["chat_ren"]["title"], "My Renamed Chat")
                _reset()

    def test_jsonl_off_empty_create_delete(self) -> None:
        from memory.chat_log import chat_exists, create_new_chat, delete_chat, list_chats

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            _reset()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=True),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                cid = create_new_chat()
                self.assertTrue(chat_exists(cid))
                self.assertTrue(delete_chat(cid))
                self.assertFalse(chat_exists(cid))
                self.assertNotIn(cid, {e["id"] for e in list_chats()})
                _reset()

    def test_default_off_rename_sqlite_only_fails(self) -> None:
        from memory.chat_log import rename_chat
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            _reset()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=False),
            ):
                store = MigrationStore(db)
                try:
                    store.import_chat_message(
                        chat_id="ghost_ren",
                        message={
                            "id": "m1",
                            "seq": 1,
                            "role": "user",
                            "content": "hidden",
                            "state": "completed",
                            "idempotency_key": "k_ghost_ren",
                        },
                        provenance="product",
                    )
                finally:
                    store.close()
                close_all_for_tests()
                out = rename_chat("ghost_ren", "Nope")
                self.assertFalse(out.get("ok"))
                self.assertEqual(out.get("error"), "unknown chat")
                _reset()

    def test_migration_store_chat_meta_helpers(self) -> None:
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "m.sqlite"
            close_all_for_tests()
            store = MigrationStore(db)
            try:
                self.assertFalse(store.upsert_chat_meta(""))
                self.assertIsNone(store.get_chat_meta("missing"))
                self.assertEqual(store.delete_chat_meta("missing"), 0)
                self.assertTrue(store.upsert_chat_meta("c_meta", title="Alpha"))
                hit = store.get_chat_meta("c_meta")
                self.assertIsNotNone(hit)
                assert hit is not None
                self.assertEqual(hit.get("title"), "Alpha")
                self.assertEqual(store.count_chat_meta("c_meta"), 1)
                self.assertIn("c_meta", store.list_chat_ids())
                self.assertTrue(store.upsert_chat_meta("c_meta", title="Beta"))
                self.assertEqual(store.get_chat_meta("c_meta").get("title"), "Beta")
                self.assertEqual(store.delete_chat_meta("c_meta"), 1)
                self.assertIsNone(store.get_chat_meta("c_meta"))
                self.assertEqual(store.count_chat_meta(), 0)
            finally:
                store.close()
                close_all_for_tests()

    def test_inventory_notes_rename_create(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            (chats / "c1.json").write_text(
                json.dumps({"id": "c1", "title": "t", "messages": []}) + "\n",
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            note = kinds["chats"].note
            self.assertIn("rename_chat", note)
            self.assertIn("create_new_chat", note)
            self.assertIn("SQLite", note)

    def test_roundtrip_create_rename_list(self) -> None:
        from memory.chat_log import (
            clear_chat_caches_for_tests,
            create_new_chat,
            list_chats,
            rename_chat,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            _reset()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=True),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                cid = create_new_chat()
                out = rename_chat(cid, "Persisted Title")
                self.assertTrue(out.get("ok"))
                clear_chat_caches_for_tests()
                close_all_for_tests()
                rows = {e["id"]: e for e in list_chats()}
                self.assertIn(cid, rows)
                self.assertEqual(rows[cid]["title"], "Persisted Title")
                self.assertFalse((chats / f"{cid}.json").exists())
                _reset()


if __name__ == "__main__":
    unittest.main()
