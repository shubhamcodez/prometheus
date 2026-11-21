"""S2 effect-ledger JSONL-off cutover foundations (Wave53).

Oracles (9):
1. Flags default off (safe JSONL-primary path)
2. jsonl_off fail-closed when sqlite off
3. Env overrides when sqlite on
4. Dual-write (sqlite on, jsonl_off off) still writes ledger.jsonl
5. jsonl_off+sqlite begin_intent does not write ledger.jsonl
6. Roundtrip after clear_for_tests reloads from SQLite
7. Duplicate block after reload under jsonl_off
8. Inventory notes jsonl_off residual honesty
9. Simulated zero-dupe send under jsonl_off skips JSONL

Does **not** claim S2 Go, product-default-on, leap, Actions, live Google,
or wipe of existing ledger.jsonl files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_EFFECT_LEDGER_SQLITE"
ENV_JSONL_OFF = "PROMETHEUS_EFFECT_LEDGER_JSONL_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSONL_OFF, None)


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_flags_default_off(self) -> None:
        from config import effect_ledger_jsonl_off_enabled, effect_ledger_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "effect_ledger_sqlite": False,
                "effect_ledger_jsonl_off": False,
            },
        ):
            self.assertFalse(effect_ledger_sqlite_enabled())
            self.assertFalse(effect_ledger_jsonl_off_enabled())

    def test_jsonl_off_fail_closed_without_sqlite(self) -> None:
        from config import effect_ledger_jsonl_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "effect_ledger_sqlite": False,
                "effect_ledger_jsonl_off": True,
            },
        ):
            os.environ[ENV_JSONL_OFF] = "1"
            self.assertFalse(effect_ledger_jsonl_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import effect_ledger_jsonl_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "effect_ledger_sqlite": False,
                "effect_ledger_jsonl_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSONL_OFF] = "true"
            self.assertTrue(effect_ledger_jsonl_off_enabled())
            os.environ[ENV_JSONL_OFF] = "0"
            self.assertFalse(effect_ledger_jsonl_off_enabled())


class JsonlOffCutoverTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from runtime.effect_ledger import clear_for_tests
        from runtime.effect_ledger_store import close_all_for_tests

        clear_for_tests()
        close_all_for_tests()

    def test_dual_write_still_writes_jsonl(self) -> None:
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
                patch("config.effect_ledger_jsonl_off_enabled", return_value=False),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                decision = begin_intent(
                    idempotency_key="k_dual_keep",
                    channel="gmail",
                    operation="send",
                    args={"to": "a@b.c"},
                )
                self.assertTrue(decision.allowed)
                self.assertTrue(jsonl.is_file())
                self.assertTrue(db.is_file())
                body = jsonl.read_text(encoding="utf-8")
                self.assertIn("k_dual_keep", body)
                close_all_for_tests()
                clear_for_tests()

    def test_jsonl_off_begin_skips_ledger_jsonl(self) -> None:
        from runtime.effect_ledger import begin_intent, clear_for_tests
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
                patch("config.effect_ledger_jsonl_off_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                decision = begin_intent(
                    idempotency_key="k_off",
                    channel="gmail",
                    operation="send",
                    args={"to": "a@b.c"},
                    meta={"wave": 53},
                )
                self.assertTrue(decision.allowed)
                self.assertFalse(jsonl.exists())
                self.assertTrue(db.is_file())
                close_all_for_tests()
                store = EffectLedgerStore(db)
                try:
                    hit = store.get_by_key("k_off")
                    self.assertIsNotNone(hit)
                    assert hit is not None
                    self.assertEqual(hit["status"], "intent")
                    self.assertEqual(hit["meta"].get("wave"), 53)
                finally:
                    store.close()

    def test_jsonl_off_roundtrip_after_clear(self) -> None:
        from runtime.effect_ledger import (
            begin_intent,
            clear_for_tests,
            lookup,
            mark_succeeded,
        )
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
                patch("config.effect_ledger_jsonl_off_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                decision = begin_intent(
                    idempotency_key="k_reload",
                    channel="calendar",
                    operation="event_create",
                    args={"title": "meet"},
                )
                eid = decision.record["id"]
                marked = mark_succeeded(eid, receipt="evt_53")
                self.assertIsNotNone(marked)
                clear_for_tests()
                close_all_for_tests()
                hit = lookup("k_reload")
                self.assertIsNotNone(hit)
                assert hit is not None
                self.assertEqual(hit["id"], eid)
                self.assertEqual(hit["status"], "succeeded")
                self.assertEqual(hit["remote_receipt"], "evt_53")
                self.assertFalse(jsonl.exists())
                close_all_for_tests()
                clear_for_tests()

    def test_jsonl_off_duplicate_block_after_reload(self) -> None:
        from runtime.effect_ledger import (
            begin_intent,
            clear_for_tests,
            mark_succeeded,
        )
        from runtime.effect_ledger_store import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            clear_for_tests()
            close_all_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("config.effect_ledger_jsonl_off_enabled", return_value=True),
                patch("runtime.effect_ledger_store.default_db_path", return_value=db),
            ):
                first = begin_intent(
                    idempotency_key="k_dupe",
                    channel="mcp",
                    operation="tool_call",
                    args={"name": "x"},
                )
                self.assertTrue(first.allowed)
                mark_succeeded(first.record["id"], receipt="r1")
                clear_for_tests()
                close_all_for_tests()
                blocked = begin_intent(
                    idempotency_key="k_dupe",
                    channel="mcp",
                    operation="tool_call",
                    args={"name": "x"},
                )
                self.assertFalse(blocked.allowed)
                self.assertTrue(blocked.deduped)
                self.assertFalse((root / "effects" / "ledger.jsonl").exists())
                close_all_for_tests()
                clear_for_tests()

    def test_inventory_notes_jsonl_off(self) -> None:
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
            self.assertIn("PROMETHEUS_EFFECT_LEDGER_JSONL_OFF", kinds["effect_ledger"].note)
            self.assertIn(
                "PROMETHEUS_EFFECT_LEDGER_JSONL_OFF",
                report.effect_ledger_product.get("jsonl_off_flag", ""),
            )
            self.assertIn("JSONL-off", report.effect_ledger_product.get("migration_status", ""))

    def test_jsonl_off_zero_dupe_simulated_send(self) -> None:
        from runtime.effect_ledger import clear_for_tests
        from runtime.effect_ledger_store import close_all_for_tests
        from runtime.external_send import FakeProvider, execute_external_send

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "effect_ledger.sqlite"
            jsonl = root / "effects" / "ledger.jsonl"
            clear_for_tests()
            close_all_for_tests()
            fake = FakeProvider("gmail")
            key = "tick:gmail:wave53"
            args = {"to": "a@b.c", "subject": "s", "body": "x"}
            with (
                patch("config.data_root", return_value=root),
                patch("config.effect_ledger_sqlite_enabled", return_value=True),
                patch("config.effect_ledger_jsonl_off_enabled", return_value=True),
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
                self.assertFalse(jsonl.exists())
                close_all_for_tests()
                clear_for_tests()


if __name__ == "__main__":
    unittest.main()
