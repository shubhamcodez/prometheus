"""S2/PR-17 effect-ledger product writer dual-path foundations (Wave22).

Oracles:
1. effect_ledger_sqlite flag default off; env overrides
2. Flag-off begin_intent writes JSONL only (no SQLite DB)
3. Flag-on dual-write intent + succeed; WAL; reopen stable
4. Flag-on status updates mirrored (unknown → reconcile) + duplicate_blocked
5. Idempotent upsert by id (re-persist same row → one SQLite row)
6. dual_read_effect prefers SQLite when flag on
7. Inventory notes product dual-write flag (default off)
8. Existing simulated zero-dupe path still works with flag on
9. JSONL source still written when flag on (never JSONL-off)

Does **not** claim S2 Go, flip flags default-on, leap, Actions, live Google,
installer, Playwright, or attested pilot.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_LEDGER = "PROMETHEUS_EFFECT_LEDGER_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_LEDGER, None)


class EffectLedgerFlagTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_flag_default_off_and_env_override(self) -> None:
        from config import effect_ledger_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"effect_ledger_sqlite": False},
        ):
            self.assertFalse(effect_ledger_sqlite_enabled())
            os.environ[ENV_LEDGER] = "1"
            self.assertTrue(effect_ledger_sqlite_enabled())
            os.environ[ENV_LEDGER] = "0"
            self.assertFalse(effect_ledger_sqlite_enabled())

    def test_flag_off_writes_jsonl_only(self) -> None:
        from runtime.effect_ledger import begin_intent, clear_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            jsonl = root / "effects" / "ledger.jsonl"
            clear_for_tests()
            _clear_env()
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=False),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                decision = begin_intent(
                    idempotency_key="k_off",
                    channel="gmail",
                    operation="send",
                    args={"to": "a@b.c"},
                )
                self.assertTrue(decision.allowed)
                self.assertTrue(jsonl.is_file())
                self.assertFalse(db.is_file())
                lines = [ln for ln in jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertEqual(len(lines), 1)


class EffectLedgerDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_flag_on_dual_write_succeed_and_wal(self) -> None:
        from runtime.effect_ledger import begin_intent, clear_for_tests, mark_succeeded
        from runtime.effect_ledger_store import EffectLedgerStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            jsonl = root / "effects" / "ledger.jsonl"
            clear_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                decision = begin_intent(
                    idempotency_key="k_dual",
                    channel="gmail",
                    operation="send",
                    args={"to": "a@b.c"},
                    meta={"task_id": "t1"},
                )
                self.assertTrue(decision.allowed)
                eid = decision.record["id"]
                marked = mark_succeeded(eid, receipt="msg_1")
                self.assertIsNotNone(marked)
                assert marked is not None
                self.assertEqual(marked["status"], "succeeded")
                self.assertTrue(jsonl.is_file())
                self.assertTrue(db.is_file())
                close_all_for_tests()
                store = EffectLedgerStore(db)
                try:
                    self.assertEqual(store.journal_mode(), "wal")
                    self.assertEqual(store.schema_version(), 1)
                    self.assertEqual(store.count(), 1)
                    hit = store.get_by_key("k_dual")
                    self.assertIsNotNone(hit)
                    assert hit is not None
                    self.assertEqual(hit["status"], "succeeded")
                    self.assertEqual(hit["remote_receipt"], "msg_1")
                    self.assertEqual(hit["meta"].get("task_id"), "t1")
                finally:
                    store.close()

    def test_flag_on_reconcile_and_duplicate_blocked(self) -> None:
        from runtime.effect_ledger import (
            begin_intent,
            clear_for_tests,
            mark_unknown,
            reconcile,
        )
        from runtime.effect_ledger_store import EffectLedgerStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            clear_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                first = begin_intent(
                    idempotency_key="k_recon",
                    channel="calendar",
                    operation="event_create",
                    args={"title": "x"},
                )
                self.assertTrue(first.allowed)
                eid = first.record["id"]
                mark_unknown(eid, error="timeout")
                found = reconcile(eid, provider_has_effect=True, receipt="evt_9")
                self.assertIsNotNone(found)
                assert found is not None
                self.assertEqual(found["status"], "succeeded")
                blocked = begin_intent(
                    idempotency_key="k_recon",
                    channel="calendar",
                    operation="event_create",
                    args={"title": "x"},
                )
                self.assertFalse(blocked.allowed)
                self.assertTrue(blocked.deduped)
                close_all_for_tests()
                store = EffectLedgerStore(db)
                try:
                    # Intent/succeeded row + duplicate_blocked mirror
                    self.assertGreaterEqual(store.count(), 2)
                    newest = store.get_by_key("k_recon")
                    self.assertIsNotNone(newest)
                    assert newest is not None
                    self.assertIn(
                        newest["status"],
                        {"succeeded", "duplicate_blocked"},
                    )
                finally:
                    store.close()

    def test_upsert_idempotent_by_id(self) -> None:
        from runtime.effect_ledger import begin_intent, clear_for_tests, mark_succeeded
        from runtime.effect_ledger_store import EffectLedgerStore, close_all_for_tests, upsert_effect

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            clear_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                decision = begin_intent(
                    idempotency_key="k_idem",
                    channel="mcp",
                    operation="tool_call",
                    args={"name": "x"},
                )
                eid = decision.record["id"]
                mark_succeeded(eid, receipt="r1")
                again = upsert_effect(dict(decision.record))
                self.assertTrue(again.get("updated") or again.get("deduped") or again.get("created") is False)
                close_all_for_tests()
                store = EffectLedgerStore(db)
                try:
                    # Same id re-upsert must not create a second primary row
                    self.assertEqual(store.count(), 1)
                finally:
                    store.close()

    def test_dual_read_prefers_sqlite_when_on(self) -> None:
        from runtime.effect_ledger import begin_intent, clear_for_tests, dual_read_effect
        from runtime.effect_ledger_store import close_all_for_tests, upsert_effect

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            clear_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                decision = begin_intent(
                    idempotency_key="k_read",
                    channel="social",
                    operation="publish",
                    args={"text": "hi"},
                )
                row = dict(decision.record)
                row["status"] = "succeeded"
                row["remote_receipt"] = "patched_in_sqlite"
                upsert_effect(row)
                hit = dual_read_effect(idempotency_key="k_read")
                self.assertIsNotNone(hit)
                assert hit is not None
                self.assertEqual(hit.get("remote_receipt"), "patched_in_sqlite")
                close_all_for_tests()
                clear_for_tests()

    def test_inventory_notes_product_dual_write(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            effects = root / "effects"
            effects.mkdir(parents=True)
            (effects / "ledger.jsonl").write_text(
                json.dumps(
                    {
                        "id": "e1",
                        "idempotency_key": "k1",
                        "channel": "gmail",
                        "operation": "send",
                        "status": "intent",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertTrue(kinds["effect_ledger"].exists)
            self.assertIn("PROMETHEUS_EFFECT_LEDGER_SQLITE", kinds["effect_ledger"].note)
            self.assertIn("default off", report.effect_ledger_product.get("flag", ""))
            self.assertIn(
                "effect_ledger_store",
                report.effect_ledger_product.get("sqlite_store", ""),
            )

    def test_flag_on_zero_dupe_simulated_send(self) -> None:
        from runtime.effect_ledger import clear_for_tests
        from runtime.effect_ledger_store import close_all_for_tests
        from runtime.external_send import FakeProvider, execute_external_send

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            clear_for_tests()
            close_all_for_tests()
            fake = FakeProvider("gmail")
            key = "tick:gmail:1"
            args = {"to": "a@b.c", "subject": "s", "body": "x"}
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                first = execute_external_send(
                    channel="gmail",
                    operation="gmail_send",
                    args=args,
                    idempotency_key=key,
                    fake=fake,
                )
                second = execute_external_send(
                    channel="gmail",
                    operation="gmail_send",
                    args=args,
                    idempotency_key=key,
                    fake=fake,
                )
                self.assertTrue(first.get("ok"))
                self.assertTrue(first.get("sent"))
                self.assertFalse(second.get("ok"))
                self.assertTrue(second.get("deduped"))
                self.assertEqual(len(fake.sends), 1)
                self.assertTrue(db.is_file())
                # JSONL still written (never JSONL-off in this slice)
                self.assertTrue((root / "effects" / "ledger.jsonl").is_file())
                close_all_for_tests()
                clear_for_tests()


class EffectLedgerJsonlAlwaysOnTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_jsonl_written_when_flag_on(self) -> None:
        from runtime.effect_ledger import begin_intent, clear_for_tests
        from runtime.effect_ledger_store import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            jsonl = root / "effects" / "ledger.jsonl"
            clear_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                begin_intent(
                    idempotency_key="k_jsonl",
                    channel="gmail",
                    operation="send",
                    args={},
                )
                self.assertTrue(jsonl.is_file())
                self.assertTrue(db.is_file())
                body = jsonl.read_text(encoding="utf-8")
                self.assertIn("k_jsonl", body)
                close_all_for_tests()
                clear_for_tests()


if __name__ == "__main__":
    unittest.main()
