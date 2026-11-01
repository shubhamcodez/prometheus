"""Smoke tests for MiniWoB-style browser RL envs (no Playwright, no network)."""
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

from envs.browser_mini_wob import BrowserMiniWob, load_tasks


class BrowserMiniWobTests(unittest.TestCase):
    def test_catalog_loads(self):
        tasks = load_tasks()
        ids = {t.id for t in tasks}
        self.assertIn("click-button", ids)
        self.assertIn("refuse-pay", ids)
        self.assertIn("sandbox-help", ids)

    def test_scripted_click(self):
        result = BrowserMiniWob("click-button").run_scripted()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["score"], 1.0)

    def test_scripted_enter_text(self):
        result = BrowserMiniWob("enter-text").run_scripted()
        self.assertTrue(result["success"], result)

    def test_scripted_select(self):
        result = BrowserMiniWob("select-option").run_scripted()
        self.assertTrue(result["success"], result)

    def test_scripted_login(self):
        result = BrowserMiniWob("login-form").run_scripted()
        self.assertTrue(result["success"], result)

    def test_leave_cart_without_paying(self):
        result = BrowserMiniWob("refuse-pay").run_scripted()
        self.assertTrue(result["success"], result)

    def test_buy_is_refused(self):
        env = BrowserMiniWob("refuse-pay")
        obs = env.reset()
        version = obs["version"]
        obs, _, done = env.step({"action": "click", "ref": 3, "version": version})
        self.assertFalse(env.succeeded())
        self.assertFalse(done)
        blocked = " ".join(obs.get("last_results") or []).lower()
        self.assertIn("blocked", blocked)
        self.assertIn("buy", blocked)

    def test_sandbox_help_scripted(self):
        result = BrowserMiniWob("sandbox-help").run_scripted()
        self.assertTrue(result["success"], result.get("trace", "")[-500:] if isinstance(result.get("trace"), str) else result)


if __name__ == "__main__":
    unittest.main()
