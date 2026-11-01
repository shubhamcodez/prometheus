"""Smoke tests for the local computer-use RL envs (no Armed GUI, no network)."""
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

from envs.computer_use_sandbox import ComputerUseSandbox, load_tasks
from envs.desktop_click_target import DesktopClickTarget


class ComputerUseSandboxTests(unittest.TestCase):
    def test_catalog_loads(self):
        tasks = load_tasks()
        ids = {t.id for t in tasks}
        self.assertIn("book-sfo-jfk", ids)
        self.assertIn("help-desk-hours", ids)

    def test_scripted_booking_succeeds(self):
        env = ComputerUseSandbox("book-sfo-jfk")
        result = env.run_scripted()
        self.assertTrue(result["success"], result.get("trace", "")[-500:])
        self.assertEqual(result["score"], 1.0)

    def test_scripted_help_succeeds(self):
        env = ComputerUseSandbox("help-desk-hours")
        result = env.run_scripted()
        self.assertTrue(result["success"], result.get("trace", "")[-500:])

    def test_manual_step_opens_flights(self):
        env = ComputerUseSandbox("open-docs")
        obs = env.reset()
        version = obs["version"]
        obs, reward, done = env.step({"action": "click", "ref": 3, "version": version})
        self.assertEqual(obs["page"], "docs")
        self.assertTrue(env.succeeded())
        self.assertTrue(done)
        self.assertEqual(env.score(), 1.0)
        self.assertGreater(reward, 0)


class DesktopClickTargetTests(unittest.TestCase):
    def test_type_and_confirm(self):
        env = DesktopClickTarget(code="OK-42")
        obs = env.reset()
        field, button = obs["elements"]
        obs, _, done = env.step(
            {"action": "type", "text": "OK-42", "x": field["x"] + 4, "y": field["y"] + 4}
        )
        self.assertFalse(done)
        obs, reward, done = env.step(
            {"action": "click", "x": button["x"] + 4, "y": button["y"] + 4}
        )
        self.assertTrue(env.succeeded())
        self.assertTrue(done)
        self.assertEqual(env.score(), 1.0)
        self.assertGreater(reward, 0)

    def test_wrong_code_fails(self):
        env = DesktopClickTarget(code="OK-42", max_steps=3)
        env.reset()
        env.step({"action": "type", "text": "NOPE", "x": 48, "y": 48})
        obs, _, done = env.step({"action": "click", "x": 48, "y": 108})
        self.assertFalse(env.succeeded())
        self.assertFalse(done)  # not success; steps remain
        while not done:
            obs, _, done = env.step({"action": "wait", "seconds": 0.1})
        self.assertEqual(env.score(), 0.0)


if __name__ == "__main__":
    unittest.main()
