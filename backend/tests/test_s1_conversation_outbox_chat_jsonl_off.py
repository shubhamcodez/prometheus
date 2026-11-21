"""S1 conversation-outbox / chat JSONL-off cutover foundations (Wave54).

Oracles (10):
1. Outbox/chat flags default off
2. Outbox json_off fail-closed without sqlite
3. Chat jsonl_off fail-closed without chat_log_sqlite
4. Env overrides when sqlite parents are on
5. Outbox dual-write (sqlite on, json_off off) still fills process-local deque
6. Outbox json_off skips process-local deque; SQLite peek works
7. Chat dual-write (sqlite on, jsonl_off off) still writes chat JSONL
8. Chat jsonl_off+sqlite commit does not write chat file; SQLite holds message
9. Chat jsonl_off roundtrip after cache clear reloads from SQLite
10. Inventory notes json_off / jsonl_off honesty

Does **not** claim S1/S2 Go, product-default-on, leap, Actions, or wipe of
existing chat / outbox files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_OUTBOX = "PROMETHEUS_CONVERSATION_OUTBOX_SQLITE"
ENV_OUTBOX_OFF = "PROMETHEUS_CONVERSATION_OUTBOX_JSON_OFF"
ENV_CHAT = "PROMETHEUS_CHAT_LOG_SQLITE"
ENV_CHAT_OFF = "PROMETHEUS_CHAT_LOG_JSONL_OFF"


def _clear_env() -> None:
    for key in (ENV_OUTBOX, ENV_OUTBOX_OFF, ENV_CHAT, ENV_CHAT_OFF):
        os.environ.pop(key, None)


def _reset_chat() -> None:
    from memory.chat_log import clear_chat_caches_for_tests
    from memory.conversation_outbox import clear_outbox_for_tests

    clear_chat_caches_for_tests()
    clear_outbox_for_tests()


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset_chat()

    def test_flags_default_off(self) -> None:
        from config import (
            chat_log_jsonl_off_enabled,
            chat_log_sqlite_enabled,
            conversation_outbox_json_off_enabled,
            conversation_outbox_sqlite_enabled,
        )

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "conversation_outbox_sqlite": False,
                "conversation_outbox_json_off": False,
                "chat_log_sqlite": False,
                "chat_log_jsonl_off": False,
            },
        ):
            self.assertFalse(conversation_outbox_sqlite_enabled())
            self.assertFalse(conversation_outbox_json_off_enabled())
            self.assertFalse(chat_log_sqlite_enabled())
            self.assertFalse(chat_log_jsonl_off_enabled())

    def test_outbox_json_off_fail_closed_without_sqlite(self) -> None:
        from config import conversation_outbox_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "conversation_outbox_sqlite": False,
                "conversation_outbox_json_off": True,
            },
        ):
            os.environ[ENV_OUTBOX_OFF] = "1"
            self.assertFalse(conversation_outbox_json_off_enabled())

    def test_chat_jsonl_off_fail_closed_without_sqlite(self) -> None:
        from config import chat_log_jsonl_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "chat_log_sqlite": False,
                "chat_log_jsonl_off": True,
            },
        ):
            os.environ[ENV_CHAT_OFF] = "1"
            self.assertFalse(chat_log_jsonl_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import (
            chat_log_jsonl_off_enabled,
            conversation_outbox_json_off_enabled,
        )

        with patch(
            "config._merged_config",
            return_value={
                "conversation_outbox_sqlite": False,
                "conversation_outbox_json_off": False,
                "chat_log_sqlite": False,
                "chat_log_jsonl_off": False,
            },
        ):
            os.environ[ENV_OUTBOX] = "1"
            os.environ[ENV_OUTBOX_OFF] = "true"
            self.assertTrue(conversation_outbox_json_off_enabled())
            os.environ[ENV_OUTBOX_OFF] = "0"
            self.assertFalse(conversation_outbox_json_off_enabled())

            os.environ[ENV_CHAT] = "1"
            os.environ[ENV_CHAT_OFF] = "true"
            self.assertTrue(chat_log_jsonl_off_enabled())
            os.environ[ENV_CHAT_OFF] = "0"
            self.assertFalse(chat_log_jsonl_off_enabled())


class OutboxJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset_chat()

    def test_dual_write_still_fills_process_local(self) -> None:
        from memory import conversation_outbox as cob
        from memory.conversation_outbox import (
            clear_outbox_for_tests,
            peek_outbox,
            record_committed_message,
        )
        from runtime.conversation_outbox_store import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "conversation_outbox.sqlite"
            clear_outbox_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.conversation_outbox_sqlite_enabled", return_value=True),
                patch("config.conversation_outbox_json_off_enabled", return_value=False),
                patch("runtime.conversation_outbox_store.default_db_path", return_value=db),
            ):
                record_committed_message(
                    "c_dual",
                    {
                        "id": "m_dual",
                        "seq": 1,
                        "role": "user",
                        "state": "completed",
                        "idempotency_key": "k_dual",
                    },
                )
                self.assertEqual(len(cob._BUFFER), 1)
                self.assertEqual(list(cob._BUFFER)[0]["id"], "m_dual")
                self.assertTrue(db.is_file())
                peek = peek_outbox(chat_id="c_dual", after_seq=0)
                self.assertEqual(len(peek), 1)
                clear_outbox_for_tests()
                close_all_for_tests()

    def test_json_off_skips_process_local_uses_sqlite(self) -> None:
        from memory import conversation_outbox as cob
        from memory.conversation_outbox import (
            clear_outbox_for_tests,
            peek_outbox,
            record_committed_message,
        )
        from runtime.conversation_outbox_store import ConversationOutboxStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "conversation_outbox.sqlite"
            clear_outbox_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.conversation_outbox_sqlite_enabled", return_value=True),
                patch("config.conversation_outbox_json_off_enabled", return_value=True),
                patch("runtime.conversation_outbox_store.default_db_path", return_value=db),
            ):
                record_committed_message(
                    "c_off",
                    {
                        "id": "m_off",
                        "seq": 3,
                        "role": "assistant",
                        "state": "completed",
                        "idempotency_key": "k_off",
                    },
                )
                self.assertEqual(len(cob._BUFFER), 0)
                rows = peek_outbox(chat_id="c_off", after_seq=2)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["id"], "m_off")
                clear_outbox_for_tests()
                close_all_for_tests()
                store = ConversationOutboxStore(db)
                try:
                    again = store.after_seq(chat_id="c_off", after_seq=0)
                    self.assertEqual(len(again), 1)
                    self.assertEqual(again[0]["id"], "m_off")
                finally:
                    store.close()


class ChatJsonlOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset_chat()

    def test_dual_write_still_writes_chat_jsonl(self) -> None:
        from memory.chat_log import clear_chat_caches_for_tests, commit_chat_message
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_chat_caches_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=False),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                meta = commit_chat_message(
                    "user",
                    "keep jsonl",
                    chat_id="chat_dual",
                    idempotency_key="run:dual:user",
                )
                path = chats / "chat_dual.json"
                self.assertTrue(path.is_file())
                self.assertIn("keep jsonl", path.read_text(encoding="utf-8"))
                self.assertTrue(db.is_file())
                store = MigrationStore(db)
                try:
                    hit = store.get_chat_message("chat_dual", str(meta["id"]))
                    self.assertIsNotNone(hit)
                finally:
                    store.close()
                clear_chat_caches_for_tests()
                close_all_for_tests()

    def test_jsonl_off_commit_skips_chat_file(self) -> None:
        from memory.chat_log import clear_chat_caches_for_tests, commit_chat_message
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_chat_caches_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=True),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                meta = commit_chat_message(
                    "user",
                    "sqlite only",
                    chat_id="chat_off",
                    idempotency_key="run:off:user",
                )
                path = chats / "chat_off.json"
                self.assertFalse(path.exists())
                self.assertTrue(db.is_file())
                store = MigrationStore(db)
                try:
                    hit = store.get_chat_message("chat_off", str(meta["id"]))
                    self.assertIsNotNone(hit)
                    assert hit is not None
                    self.assertEqual(hit.get("content"), "sqlite only")
                finally:
                    store.close()
                clear_chat_caches_for_tests()
                close_all_for_tests()

    def test_jsonl_off_roundtrip_after_cache_clear(self) -> None:
        from memory.chat_log import (
            clear_chat_caches_for_tests,
            commit_chat_message,
            stored_messages,
        )
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir(parents=True)
            db = root / "runtime" / "store_migration.sqlite"
            clear_chat_caches_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("runtime.store_migration.default_migration_db_path", return_value=db),
                patch("config.chat_log_sqlite_enabled", return_value=True),
                patch("config.chat_log_jsonl_off_enabled", return_value=True),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
            ):
                first = commit_chat_message(
                    "user",
                    "reload me",
                    chat_id="chat_reload",
                    idempotency_key="run:reload:user",
                )
                mid = str(first["id"])
                clear_chat_caches_for_tests()
                close_all_for_tests()
                msgs = stored_messages("chat_reload")
                self.assertEqual(len(msgs), 1)
                self.assertEqual(msgs[0]["id"], mid)
                self.assertEqual(msgs[0]["content"], "reload me")
                self.assertFalse((chats / "chat_reload.json").exists())
                clear_chat_caches_for_tests()
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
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
            self.assertTrue(kinds["chats"].exists)
            self.assertIn("PROMETHEUS_CHAT_LOG_JSONL_OFF", kinds["chats"].note)
            self.assertIn(
                "PROMETHEUS_CONVERSATION_OUTBOX_JSON_OFF",
                report.conversation_outbox.get("json_off_flag", ""),
            )
            self.assertIn("JSON-off", report.conversation_outbox.get("migration_status", ""))


if __name__ == "__main__":
    unittest.main()
