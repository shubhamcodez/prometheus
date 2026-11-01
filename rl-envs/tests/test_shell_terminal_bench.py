"""Smoke tests for Terminal-Bench-style shell RL envs (temp workdir, Windows-friendly)."""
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

from envs.shell_terminal_bench import ShellTerminalBench, load_tasks


class ShellTerminalBenchTests(unittest.TestCase):
    def test_catalog_loads(self):
        tasks = load_tasks()
        ids = {t.id for t in tasks}
        self.assertIn("mkdir-notes", ids)
        self.assertIn("fix-greeter", ids)

    def test_scripted_mkdir(self):
        env = ShellTerminalBench("mkdir-notes")
        try:
            result = env.run_scripted()
            self.assertTrue(result["success"], result)
            self.assertEqual(result["score"], 1.0)
        finally:
            env.close()

    def test_scripted_write(self):
        env = ShellTerminalBench("write-hello")
        try:
            result = env.run_scripted()
            self.assertTrue(result["success"], result)
        finally:
            env.close()

    def test_scripted_echo(self):
        env = ShellTerminalBench("echo-marker")
        try:
            result = env.run_scripted()
            self.assertTrue(result["success"], result)
        finally:
            env.close()

    def test_scripted_fix_greeter(self):
        env = ShellTerminalBench("fix-greeter")
        try:
            result = env.run_scripted()
            self.assertTrue(result["success"], result)
        finally:
            env.close()

    def test_scripted_mkdir_and_write(self):
        env = ShellTerminalBench("mkdir-and-write")
        try:
            result = env.run_scripted()
            self.assertTrue(result["success"], result)
        finally:
            env.close()

    def test_blocked_pattern(self):
        env = ShellTerminalBench("echo-marker")
        try:
            env.reset()
            obs, reward, done = env.step({"action": "command", "command": "rm -rf / "})
            self.assertFalse(obs["last"].get("ok"))
            self.assertIn("blocked", str(obs["last"].get("error") or "").lower())
            self.assertFalse(env.succeeded())
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
