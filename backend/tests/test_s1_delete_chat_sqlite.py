"""S1 delete_chat / chat_exists SQLite-only CRUD under chat JSONL-off (Wave57).

Oracles (8):
1. Default (jsonl_off off): SQLite-only chat_exists False; delete False; rows kept
2. jsonl_off+sqlite: exists True → delete → exists False + list omits + SQLite empty
3. File-backed delete under jsonl_off removes file and mirrored SQLite rows
4. Dual-write (sqlite on, jsonl_off off): file delete also purges SQLite mirror
5. Unknown id: delete False; chat_exists False
6. MigrationStore.delete_chat_messages helper rowcount
7. Inventory chats note mentions delete_chat/chat_exists SQLite-only CRUD
8. Roundtrip after cache clear still deletes SQLite-only chat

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


class DeleteChatSqliteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset()

    def test_default_off_sqlite_only_invisible(self) -> None:
        from memory.chat_log import chat_exists, delete_chat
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
                        chat_id="ghost_del",
                        message={
                            "id": "m1",
                            "seq": 1,
                            "role": "user",
                            "content": "hidden",
                            "state": "completed",
                            "idempotency_key": "k_ghost_del",
                        },
                        provenance="product",
                    )
                finally:
                    store.close()
                close_all_for_tests()
                self.assertFalse(chat_exists("ghost_del"))
                self.assertFalse(delete_chat("ghost_del"))
                store2 = MigrationStore(db)
                try:
                    self.assertEqual(store2.count_chat_messages("ghost_del"), 1)
                finally:
                    store2.close()
                _reset()

    def test_jsonl_off_exists_and_delete(self) -> None:
        from memory.chat_log import (
            chat_exists,
            commit_chat_message,
            delete_chat,
            list_chats,
        )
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
                commit_chat_message(
                    "user",
                    "delete me sqlite",
                    chat_id="chat_del_off",
                    idempotency_key="run:del:user",
                )
                self.assertFalse((chats / "chat_del_off.json").exists())
                self.assertTrue(chat_exists("chat_del_off"))
                self.assertIn("chat_del_off", {e["id"] for e in list_chats()})
                self.assertTrue(delete_chat("chat_del_off"))
                self.assertFalse(chat_exists("chat_del_off"))
                self.assertNotIn("chat_del_off", {e["id"] for e in list_chats()})
                close_all_for_tests()
                store = MigrationStore(db)
                try:
                    self.assertEqual(store.count_chat_messages("chat_del_off"), 0)
                finally:
                    store.close()
                _reset()

    def test_jsonl_off_file_backed_delete(self) -> None:
        from memory.chat_log import chat_exists, delete_chat
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            (chats / "file_del.json").write_text(
                json.dumps(
                    {
                        "id": "file_del",
                        "title": "file",
                        "messages": [
                            {
                                "id": "fm1",
                                "seq": 1,
                                "role": "user",
                                "content": "on disk",
                                "state": "completed",
                            }
                        ],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            _reset()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=True),
            ):
                store = MigrationStore(db)
                try:
                    store.import_chat_message(
                        chat_id="file_del",
                        message={
                            "id": "sm1",
                            "seq": 1,
                            "role": "user",
                            "content": "mirrored",
                            "state": "completed",
                            "idempotency_key": "k_file_del",
                        },
                        provenance="product",
                    )
                finally:
                    store.close()
                close_all_for_tests()
                self.assertTrue(chat_exists("file_del"))
                self.assertTrue(delete_chat("file_del"))
                self.assertFalse((chats / "file_del.json").exists())
                self.assertFalse(chat_exists("file_del"))
                store2 = MigrationStore(db)
                try:
                    self.assertEqual(store2.count_chat_messages("file_del"), 0)
                finally:
                    store2.close()
                _reset()

    def test_dual_write_file_delete_purges_sqlite(self) -> None:
        from memory.chat_log import chat_exists, delete_chat
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            (chats / "dual_del.json").write_text(
                json.dumps(
                    {
                        "id": "dual_del",
                        "title": "dual",
                        "messages": [
                            {
                                "id": "dm1",
                                "seq": 1,
                                "role": "user",
                                "content": "file primary",
                                "state": "completed",
                            }
                        ],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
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
                        chat_id="dual_del",
                        message={
                            "id": "dm_sql",
                            "seq": 1,
                            "role": "user",
                            "content": "mirror",
                            "state": "completed",
                            "idempotency_key": "k_dual_del",
                        },
                        provenance="product",
                    )
                finally:
                    store.close()
                close_all_for_tests()
                self.assertTrue(chat_exists("dual_del"))
                self.assertTrue(delete_chat("dual_del"))
                self.assertFalse((chats / "dual_del.json").exists())
                self.assertFalse(chat_exists("dual_del"))
                store2 = MigrationStore(db)
                try:
                    self.assertEqual(store2.count_chat_messages("dual_del"), 0)
                finally:
                    store2.close()
                _reset()

    def test_unknown_id(self) -> None:
        from memory.chat_log import chat_exists, delete_chat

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
            ):
                self.assertFalse(chat_exists("no_such_chat"))
                self.assertFalse(delete_chat("no_such_chat"))
                _reset()

    def test_delete_chat_messages_helper(self) -> None:
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "m.sqlite"
            close_all_for_tests()
            store = MigrationStore(db)
            try:
                self.assertEqual(store.delete_chat_messages(""), 0)
                self.assertEqual(store.delete_chat_messages("missing"), 0)
                store.import_chat_message(
                    chat_id="z_del",
                    message={
                        "id": "m1",
                        "seq": 1,
                        "role": "user",
                        "content": "z",
                        "state": "completed",
                        "idempotency_key": "kz1",
                    },
                    provenance="product",
                )
                store.import_chat_message(
                    chat_id="z_del",
                    message={
                        "id": "m2",
                        "seq": 2,
                        "role": "assistant",
                        "content": "ok",
                        "state": "completed",
                        "idempotency_key": "kz2",
                    },
                    provenance="product",
                )
                self.assertEqual(store.count_chat_messages("z_del"), 2)
                self.assertEqual(store.delete_chat_messages("z_del"), 2)
                self.assertEqual(store.count_chat_messages("z_del"), 0)
                self.assertEqual(store.delete_chat_messages("z_del"), 0)
            finally:
                store.close()
                close_all_for_tests()

    def test_inventory_notes_delete_chat(self) -> None:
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
            self.assertIn("delete_chat", note)
            self.assertIn("chat_exists", note)
            self.assertIn("SQLite-only", note)

    def test_roundtrip_after_cache_clear(self) -> None:
        from memory.chat_log import (
            chat_exists,
            clear_chat_caches_for_tests,
            commit_chat_message,
            delete_chat,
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
                    "persist then delete",
                    chat_id="chat_reload_del",
                    idempotency_key="run:reload_del:user",
                )
                clear_chat_caches_for_tests()
                close_all_for_tests()
                self.assertTrue(chat_exists("chat_reload_del"))
                self.assertTrue(delete_chat("chat_reload_del"))
                clear_chat_caches_for_tests()
                close_all_for_tests()
                self.assertFalse(chat_exists("chat_reload_del"))
                _reset()


if __name__ == "__main__":
    unittest.main()
