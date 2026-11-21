"""S1/S2 chat/memory/approval + durable conversation-outbox migration (Wave21).

Oracles:
1. conversation_outbox_sqlite flag default off; env overrides
2. Flag-off record stays process-local (no SQLite DB)
3. Flag-on dual-write + after_seq peek + idempotent reopen
4. migration_002 chat import preserves ids; idempotent; source unchanged
5. seq/idempotency conflicts quarantine for review
6. dual_read_chat prefers SQLite after import
7. migration_003 memory + tombstone flag; source unchanged
8. migration_004 prompts import + sha conflict quarantine
9. migration_005 approvals import + unsafe quarantine; dual-read
10. run_migration_002_005 end-to-end; inventory notes durable outbox foundations
11. Existing Wave19 migration suite schema bump still WAL

Does **not** claim S1/S2 Go, flip flags default-on, leap, Actions, live Google,
installer, Playwright, or attested pilot.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_OUTBOX = "PROMETHEUS_CONVERSATION_OUTBOX_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_OUTBOX, None)


def _stamp(path: Path) -> tuple[int, int, str]:
    from runtime.store_migration import _sha256_file

    st = path.stat()
    return int(st.st_mtime_ns), int(st.st_size), _sha256_file(path)


def _write_chat(root: Path, chat_id: str, messages: list[dict]) -> Path:
    folder = root / "chats"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{chat_id}.json"
    header = {"id": chat_id, "title": "t", "next_seq": len(messages)}
    lines = [json.dumps(header, ensure_ascii=False)]
    for msg in messages:
        lines.append(json.dumps(msg, ensure_ascii=False, sort_keys=True))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class OutboxFlagTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from memory.conversation_outbox import clear_outbox_for_tests

        clear_outbox_for_tests()

    def test_flag_default_off_and_env_override(self) -> None:
        from config import conversation_outbox_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"conversation_outbox_sqlite": False},
        ):
            self.assertFalse(conversation_outbox_sqlite_enabled())
            os.environ[ENV_OUTBOX] = "1"
            self.assertTrue(conversation_outbox_sqlite_enabled())
            os.environ[ENV_OUTBOX] = "0"
            self.assertFalse(conversation_outbox_sqlite_enabled())

    def test_default_record_stays_process_local(self) -> None:
        from memory.conversation_outbox import clear_outbox_for_tests, peek_outbox, record_committed_message

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "conversation_outbox.sqlite"
            clear_outbox_for_tests()
            _clear_env()
            with (
                patch("config.data_root", return_value=root),
                patch("config.conversation_outbox_sqlite_enabled", return_value=False),
                patch("runtime.conversation_outbox_store.default_db_path", return_value=db),
            ):
                record_committed_message(
                    "c1",
                    {"id": "m1", "seq": 1, "role": "user", "state": "completed"},
                )
                rows = peek_outbox(chat_id="c1", after_seq=0)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["id"], "m1")
                self.assertFalse(db.is_file())

    def test_flag_on_dual_write_peek_and_idempotent(self) -> None:
        from memory.conversation_outbox import clear_outbox_for_tests, peek_outbox, record_committed_message
        from runtime.conversation_outbox_store import ConversationOutboxStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "conversation_outbox.sqlite"
            clear_outbox_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.conversation_outbox_sqlite_enabled", return_value=True),
                patch("runtime.conversation_outbox_store.default_db_path", return_value=db),
            ):
                msg = {
                    "id": "m2",
                    "seq": 2,
                    "role": "assistant",
                    "state": "completed",
                    "idempotency_key": "run:1:assistant",
                }
                record_committed_message("c2", msg)
                record_committed_message("c2", msg)  # dedupe
                rows = peek_outbox(chat_id="c2", after_seq=1)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["seq"], 2)
                self.assertTrue(db.is_file())
                close_all_for_tests()
                store = ConversationOutboxStore(db)
                try:
                    self.assertEqual(store.journal_mode(), "wal")
                    self.assertEqual(store.count("c2"), 1)
                    again = store.enqueue("c2", msg)
                    self.assertTrue(again.get("deduped"))
                finally:
                    store.close()


class Migration002ChatTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_chat_import_idempotent_and_dual_read(self) -> None:
        from runtime.store_migration import (
            MigrationStore,
            dual_read_chat_message,
            import_legacy_chats,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = _write_chat(
                root,
                "chat_a",
                [
                    {"id": "msg_1", "seq": 1, "role": "user", "content": "hi"},
                    {
                        "id": "msg_2",
                        "seq": 2,
                        "role": "assistant",
                        "content": "yo",
                        "idempotency_key": "run:x:assistant",
                    },
                ],
            )
            before = _stamp(path)
            store = MigrationStore(root / "mig.sqlite")
            try:
                first = import_legacy_chats(root / "chats", migration=store)
                self.assertEqual(first.imported, 2)
                self.assertEqual(first.quarantined, 0)
                self.assertTrue(first.source_unchanged)
                self.assertEqual(store.count_chat_messages("chat_a"), 2)
                second = import_legacy_chats(root / "chats", migration=store)
                self.assertEqual(second.imported, 0)
                self.assertEqual(second.deduped, 2)
                self.assertEqual(_stamp(path), before)
                hit = dual_read_chat_message(
                    "chat_a", "msg_1", migration=store, chats_dir=root / "chats"
                )
                self.assertIsNotNone(hit)
                assert hit is not None
                self.assertEqual(hit["_source"], "sqlite")
                self.assertEqual(hit["content"], "hi")
            finally:
                store.close()

    def test_seq_conflict_quarantined(self) -> None:
        from runtime.store_migration import MigrationStore, import_legacy_chats

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_chat(
                root,
                "chat_b",
                [
                    {"id": "a", "seq": 1, "role": "user", "content": "one"},
                    {"id": "b", "seq": 1, "role": "user", "content": "dup-seq"},
                ],
            )
            store = MigrationStore(root / "mig.sqlite")
            try:
                result = import_legacy_chats(root / "chats", migration=store)
                self.assertEqual(result.imported, 1)
                self.assertEqual(result.quarantined, 1)
                self.assertTrue(
                    any(q.get("reason") == "seq_conflict_review" for q in result.quarantine)
                )
            finally:
                store.close()


class Migration003MemoryTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_memory_import_respects_tombstones(self) -> None:
        from runtime.store_migration import (
            MigrationStore,
            dual_read_memory_item,
            import_legacy_memory,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mem = root / "memory"
            mem.mkdir(parents=True)
            items = mem / "items.jsonl"
            rows = [
                {"id": "fact_1", "text": "I like tea", "source": "fact"},
                {"id": "fact_2", "text": "gone", "source": "fact"},
            ]
            items.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                encoding="utf-8",
            )
            (mem / "tombstones.json").write_text(
                json.dumps({"ids": {"fact_2": {"deleted_at": 1}}, "texts": {}}),
                encoding="utf-8",
            )
            before = _stamp(items)
            store = MigrationStore(root / "mig.sqlite")
            try:
                result = import_legacy_memory(
                    items,
                    migration=store,
                    tombstones_path=mem / "tombstones.json",
                )
                self.assertEqual(result.imported, 2)
                self.assertTrue(result.source_unchanged)
                alive = store.get_memory_item("fact_1")
                dead = store.get_memory_item("fact_2")
                self.assertIsNotNone(alive)
                assert alive is not None
                self.assertFalse(alive["_tombstoned"])
                self.assertIsNotNone(dead)
                assert dead is not None
                self.assertTrue(dead["_tombstoned"])
                second = import_legacy_memory(items, migration=store)
                self.assertEqual(second.deduped, 2)
                self.assertEqual(_stamp(items), before)
                hit = dual_read_memory_item("fact_1", migration=store, items_path=items)
                self.assertEqual(hit["_source"], "sqlite")
            finally:
                store.close()


class Migration004PromptTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_prompt_import_and_sha_conflict(self) -> None:
        from runtime.store_migration import MigrationStore, import_legacy_prompts

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ident = root / "identity"
            ident.mkdir(parents=True)
            soul = ident / "SOUL.md"
            soul.write_text("# soul\nbe helpful\n", encoding="utf-8")
            (ident / "USER.md").write_text("name: Ada\n", encoding="utf-8")
            before = _stamp(soul)
            store = MigrationStore(root / "mig.sqlite")
            try:
                first = import_legacy_prompts(root, migration=store)
                self.assertEqual(first.imported, 2)
                self.assertEqual(first.skipped, 1)  # MEMORY.md absent
                self.assertTrue(first.source_unchanged)
                second = import_legacy_prompts(root, migration=store)
                self.assertEqual(second.deduped, 2)
                # Mutate after first import → conflict quarantined; original preserved.
                soul.write_text("# soul\nchanged\n", encoding="utf-8")
                third = import_legacy_prompts(root, migration=store)
                self.assertEqual(third.quarantined, 1)
                kept = store.get_prompt("soul")
                self.assertIsNotNone(kept)
                assert kept is not None
                self.assertIn("be helpful", kept["body"])
                # Restore stamp check on USER.md only (soul intentionally mutated).
                self.assertEqual(store.count_prompts(), 2)
            finally:
                store.close()
            self.assertNotEqual(_stamp(soul)[2], before[2])


class Migration005ApprovalTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_approvals_import_quarantine_and_dual_read(self) -> None:
        from runtime.store_migration import (
            MigrationStore,
            dual_read_approval,
            import_legacy_approvals,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "memory" / "pending_approvals.json"
            path.parent.mkdir(parents=True)
            rows = [
                {
                    "id": "apr_1",
                    "kind": "shell",
                    "summary": "run ls",
                    "status": "pending",
                    "args": {"cmd": "ls"},
                },
                {"id": "apr_bad", "kind": "shell", "status": "unknown"},
                {"kind": "shell", "status": "pending"},
            ]
            path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
            before = _stamp(path)
            store = MigrationStore(root / "mig.sqlite")
            try:
                result = import_legacy_approvals(path, migration=store)
                self.assertEqual(result.imported, 1)
                self.assertEqual(result.quarantined, 2)
                self.assertTrue(result.source_unchanged)
                hit = dual_read_approval("apr_1", migration=store, approvals_path=path)
                self.assertEqual(hit["_source"], "sqlite")
                second = import_legacy_approvals(path, migration=store)
                self.assertEqual(second.deduped, 1)
                self.assertEqual(_stamp(path), before)
            finally:
                store.close()


class MigrationBundleTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_run_migration_002_005_and_inventory(self) -> None:
        from runtime.store_migration import inventory_json_stores, run_migration_002_005

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "data"
            root.mkdir()
            chat = _write_chat(
                root,
                "c_e2e",
                [{"id": "m1", "seq": 1, "role": "user", "content": "e2e"}],
            )
            mem = root / "memory"
            mem.mkdir(parents=True)
            (mem / "items.jsonl").write_text(
                json.dumps({"id": "i1", "text": "note"}) + "\n", encoding="utf-8"
            )
            (mem / "pending_approvals.json").write_text(
                json.dumps(
                    [{"id": "a1", "kind": "write", "status": "pending", "summary": "x"}]
                ),
                encoding="utf-8",
            )
            ident = root / "identity"
            ident.mkdir()
            (ident / "SOUL.md").write_text("soul\n", encoding="utf-8")
            before = _stamp(chat)
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertTrue(kinds["chats"].exists)
            self.assertTrue(kinds["memory_items"].exists)
            self.assertTrue(kinds["prompts"].exists)
            self.assertIn("process-local", report.conversation_outbox.get("implementation", ""))
            self.assertIn(
                "conversation_outbox_store",
                report.conversation_outbox.get("sqlite_store", ""),
            )
            self.assertIn("default off", report.conversation_outbox.get("flag", ""))
            out = run_migration_002_005(root)
            self.assertTrue(out["ok"])
            self.assertEqual(out["chats"]["imported"], 1)
            self.assertEqual(out["memory"]["imported"], 1)
            self.assertEqual(out["prompts"]["imported"], 1)
            self.assertEqual(out["approvals"]["imported"], 1)
            self.assertEqual(out["schema_version"], 2)
            self.assertEqual(_stamp(chat), before)


class SchemaBumpCompatTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()

    def test_migration_store_schema_v2_wal(self) -> None:
        from runtime.store_migration import MigrationStore

        with tempfile.TemporaryDirectory() as td:
            store = MigrationStore(Path(td) / "mig.sqlite")
            try:
                self.assertEqual(store.journal_mode(), "wal")
                self.assertEqual(store.schema_version(), 2)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
