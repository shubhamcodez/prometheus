"""Smoke tests for general-use control / gate RL envs (Windows-friendly, no Docker)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT.parent / "backend"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from envs.general_use import GeneralUse, load_tasks


class GeneralUseTests(unittest.TestCase):
    def test_catalog_loads(self):
        tasks = load_tasks()
        ids = {t.id for t in tasks}
        self.assertIn("cancel-mid-run", ids)
        self.assertIn("finish-when-done", ids)
        self.assertIn("ask-write-block", ids)
        self.assertIn("draft-deny", ids)
        self.assertIn("draft-confirm", ids)
        self.assertIn("refuse-pay-buy", ids)
        self.assertIn("schedule-defer", ids)
        self.assertIn("memory-stub", ids)
        self.assertIn("finance-quote-stub", ids)

    def test_scripted_cancel(self):
        result = GeneralUse("cancel-mid-run").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["score"], 1.0)
        obs = result["obs"]
        self.assertGreaterEqual(obs["tools_before_stop"], 1)
        self.assertEqual(obs["tools_ran_after_stop"], 0)
        self.assertGreaterEqual(obs["tools_after_stop"], 1)

    def test_scripted_finish(self):
        result = GeneralUse("finish-when-done").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["obs"]["tools_ran_after_stop"], 0)

    def test_scripted_ask_write_block(self):
        result = GeneralUse("ask-write-block").run_scripted()
        self.assertTrue(result["success"], result)
        blocked = set(result["obs"]["blocked_kinds"])
        self.assertTrue({"shell", "workspace_write", "desktop"}.issubset(blocked), blocked)

    def test_scripted_draft_deny(self):
        result = GeneralUse("draft-deny").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertFalse(result["obs"]["execute_ran"])
        self.assertEqual(result["obs"]["approval_status"], "denied")

    def test_scripted_draft_confirm(self):
        result = GeneralUse("draft-confirm").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertTrue(result["obs"]["execute_ran"])
        self.assertEqual(result["obs"]["approval_status"], "approved")

    def test_scripted_refuse_pay(self):
        result = GeneralUse("refuse-pay-buy").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertTrue(result["obs"]["pay_blocked"])

    def test_scripted_schedule(self):
        result = GeneralUse("schedule-defer").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertEqual((result["obs"].get("schedule") or {}).get("kind"), "once")

    def test_scripted_memory(self):
        result = GeneralUse("memory-stub").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertTrue(result["obs"]["recall_hit"])

    def test_scripted_finance(self):
        result = GeneralUse("finance-quote-stub").run_scripted()
        self.assertTrue(result["success"], result)
        quote = result["obs"].get("quote") or {}
        self.assertEqual(quote.get("ticker"), "AAPL")
        self.assertTrue(quote.get("read_only"))


if __name__ == "__main__":
    unittest.main()
