"""S1 list_chats SQLite-only enumeration under chat JSONL-off (Wave56).

Oracles (7):
1. Default (jsonl_off off): SQLite-only chat is not listed
2. jsonl_off+sqlite: commit skips file and list_chats includes id
3. Title derived from first user message content
4. File-backed + SQLite-only merge without duplicate ids
5. Reserved / invalid chat ids filtered from SQLite enumeration
6. Roundtrip after cache clear still lists SQLite-only chat
7. Inventory chats note mentions list_chats SQLite-only honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing chat JSONL files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _reset() -> None:
    from memory.chat_log import clear_chat_caches_for_tests
    from runtime.store_migration import close_all_for_tests

    clear_chat_caches_for_tests()
    close_all_for_tests()


class ListChatsSqliteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset()

    def test_default_off_skips_sqlite_only(self) -> None:
        from memory.chat_log import list_chats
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
                        chat_id="ghost_only",
                        message={
                            "id": "m1",
                            "seq": 1,
                            "role": "user",
                            "content": "hidden from list",
                            "state": "completed",
                            "idempotency_key": "k_ghost",
                        },
                        provenance="product",
                    )
                finally:
                    store.close()
                close_all_for_tests()
                ids = {e["id"] for e in list_chats()}
                self.assertNotIn("ghost_only", ids)
                self.assertFalse((chats / "ghost_only.json").exists())
                _reset()

    def test_jsonl_off_lists_sqlite_only(self) -> None:
        from memory.chat_log import clear_chat_caches_for_tests, commit_chat_message, list_chats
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
                    "sqlite list me",
                    chat_id="chat_list_off",
                    idempotency_key="run:list:user",
                )
                self.assertFalse((chats / "chat_list_off.json").exists())
                rows = list_chats()
                ids = {e["id"] for e in rows}
                self.assertIn("chat_list_off", ids)
                hit = next(e for e in rows if e["id"] == "chat_list_off")
                self.assertIn("sqlite list me", hit["title"])
                clear_chat_caches_for_tests()
                close_all_for_tests()

    def test_merge_file_and_sqlite_no_dup(self) -> None:
        from memory.chat_log import commit_chat_message, list_chats
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            (chats / "file_chat.json").write_text(
                json.dumps(
                    {
                        "id": "file_chat",
                        "title": "from file",
                        "messages": [
                            {
                                "id": "fm1",
                                "seq": 1,
                                "role": "user",
                                "content": "file line",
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
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                commit_chat_message(
                    "user",
                    "only sqlite",
                    chat_id="sqlite_chat",
                    idempotency_key="run:merge:user",
                )
                # Same id also in SQLite must not double-list the file chat.
                store = MigrationStore(db)
                try:
                    store.import_chat_message(
                        chat_id="file_chat",
                        message={
                            "id": "sm_file",
                            "seq": 2,
                            "role": "assistant",
                            "content": "mirrored",
                            "state": "completed",
                            "idempotency_key": "k_file_mirror",
                        },
                        provenance="product",
                    )
                finally:
                    store.close()
                close_all_for_tests()
                rows = list_chats()
                ids = [e["id"] for e in rows]
                self.assertEqual(ids.count("file_chat"), 1)
                self.assertEqual(ids.count("sqlite_chat"), 1)
                self.assertIn("file_chat", ids)
                self.assertIn("sqlite_chat", ids)
                _reset()

    def test_filters_reserved_sqlite_ids(self) -> None:
        from memory.chat_log import list_chats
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
            ):
                store = MigrationStore(db)
                try:
                    for cid, mid in (("bookmarks", "b1"), ("ok_chat", "o1")):
                        store.import_chat_message(
                            chat_id=cid,
                            message={
                                "id": mid,
                                "seq": 1,
                                "role": "user",
                                "content": f"body {cid}",
                                "state": "completed",
                                "idempotency_key": f"k_{cid}",
                            },
                            provenance="product",
                        )
                finally:
                    store.close()
                close_all_for_tests()
                ids = {e["id"] for e in list_chats()}
                self.assertNotIn("bookmarks", ids)
                self.assertIn("ok_chat", ids)
                _reset()

    def test_roundtrip_after_cache_clear(self) -> None:
        from memory.chat_log import (
            clear_chat_caches_for_tests,
            commit_chat_message,
            list_chats,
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
                    "persist list",
                    chat_id="chat_reload_list",
                    idempotency_key="run:reload_list:user",
                )
                clear_chat_caches_for_tests()
                close_all_for_tests()
                ids = {e["id"] for e in list_chats()}
                self.assertIn("chat_reload_list", ids)
                self.assertFalse((chats / "chat_reload_list.json").exists())
                _reset()

    def test_inventory_notes_list_chats(self) -> None:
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
            self.assertIn("list_chats", kinds["chats"].note)
            self.assertIn("SQLite-only", kinds["chats"].note)

    def test_list_chat_ids_store_helper(self) -> None:
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "m.sqlite"
            close_all_for_tests()
            store = MigrationStore(db)
            try:
                self.assertEqual(store.list_chat_ids(), [])
                store.import_chat_message(
                    chat_id="z_chat",
                    message={
                        "id": "m1",
                        "seq": 1,
                        "role": "user",
                        "content": "z",
                        "state": "completed",
                        "idempotency_key": "kz",
                    },
                    provenance="product",
                )
                store.import_chat_message(
                    chat_id="a_chat",
                    message={
                        "id": "m2",
                        "seq": 1,
                        "role": "user",
                        "content": "a",
                        "state": "completed",
                        "idempotency_key": "ka",
                    },
                    provenance="product",
                )
                ids = store.list_chat_ids()
                self.assertEqual(ids, ["z_chat", "a_chat"])
            finally:
                store.close()
                close_all_for_tests()


if __name__ == "__main__":
    unittest.main()
