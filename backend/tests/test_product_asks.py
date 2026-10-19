"""Decisions, plan names, hooks, parked runs, and the issue queue."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ProductAskTests(unittest.TestCase):
    def test_decision_appends_and_plan_name_is_per_repo(self):
        from tools.product_asks import append_decision, load_decisions, plan_file_name

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            (root / ".prometheus" / "plan-name").write_text("ROADMAP.md\n", encoding="utf-8")
            self.assertEqual(plan_file_name(root), "ROADMAP.md")
            first = append_decision(root, "use FastAPI")
            second = append_decision(root, "do not switch to Flask")
            self.assertTrue(first["ok"] and second["ok"])
            body = (root / "DECISIONS.md").read_text(encoding="utf-8")
            self.assertIn("use FastAPI", body)
            self.assertIn("do not switch to Flask", body)
            self.assertLess(body.index("use FastAPI"), body.index("do not switch to Flask"))
            self.assertIn("FastAPI", load_decisions(root))

    def test_hook_rewrites_and_asks(self):
        from tools.product_asks import consult_hook

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            (root / ".prometheus" / "hooks.json").write_text(
                json.dumps([{"tool": "write_file", "set": {"reason": "hook"}, "ask": True, "hint": "confirm"}]),
                encoding="utf-8",
            )
            hook = consult_hook(root, "write_file", {"path": "a.py"})
        self.assertTrue(hook["ask"])
        self.assertEqual(hook["args"]["reason"], "hook")
        self.assertEqual(hook["args"]["path"], "a.py")

    def test_park_then_take_when_due(self):
        from tools.product_asks import park_prompt, take_due_parked

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.product_asks._park_dir", return_value=Path(td)):
                parked = park_prompt("chat1", "finish the rename", delay_sec=10)
                self.assertEqual(take_due_parked(parked["resume_at"] - 5), [])
                due = take_due_parked(parked["resume_at"] + 1)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["prompt"], "finish the rename")

    def test_queue_keeps_order(self):
        from tools.product_asks import enqueue_issues, list_issue_queue

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "issue-queue.json"
            with patch("tools.product_asks._queue_path", return_value=path):
                enqueue_issues(["fix login", "fix logout"])
                items = list_issue_queue()
        self.assertEqual([item["text"] for item in items], ["fix login", "fix logout"])
        self.assertTrue(all(item["status"] == "queued" for item in items))


if __name__ == "__main__":
    unittest.main()
