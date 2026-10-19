"""Decisions, plan names, hooks, parked runs, and the issue queue."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ProductAskTests(unittest.TestCase):
    def test_decisions_cannot_be_rewritten(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.product_asks import append_decision
        from tools.remaining import apply_handoff

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            append_decision(root, "keep the first line")
            ws = OverlayWorkspace(str(root))
            written = dispatch(
                ws,
                "write_file",
                {"path": "DECISIONS.md", "content": "- replaced\n", "reason": "replace"},
                run_id="r",
                plan=[],
            )
            patched = dispatch(
                ws,
                "apply_patch",
                {"path": "DECISIONS.md", "old": "keep the first line", "new": "gone"},
                run_id="r",
                plan=[],
            )
            apply_handoff(root, {"DECISIONS.md": "- 2000-01-01 keep the first line\n- 2000-01-02 add a second\n"})
            text = (root / "DECISIONS.md").read_text(encoding="utf-8")
            overlay = ws.raw_text("DECISIONS.md")
        self.assertFalse(written.get("ok"))
        self.assertIn("append-only", written.get("error") or "")
        self.assertFalse(patched.get("ok"))
        self.assertIn("keep the first line", text)
        self.assertIn("add a second", text)
        self.assertNotIn("replaced", overlay)
        self.assertNotIn("gone", text)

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

    def test_every_agent_prompt_includes_the_decision_log(self):
        from harness.store import route_system
        from tools.product_asks import with_decisions

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "DECISIONS.md").write_text("use FastAPI and do not switch\n", encoding="utf-8")
            with patch("config.get_workspace_root", return_value=str(root)):
                prompts = {
                    name: route_system(name, f"{name} agent")
                    for name in ("shell", "finance", "desktop", "coding", "explore", "supervisor", "google", "swe", "chat")
                }
                critic = with_decisions("You are a strict code critic.")
        for name, text in prompts.items():
            self.assertIn("use FastAPI", text, name)
            self.assertIn("do not switch", text, name)
        self.assertIn("use FastAPI", critic)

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

    def test_update_plan_puts_the_step_on_the_progress_strip(self):
        from agents.run_control import get_run, set_current_ids, start_run
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        rec = start_run(chat_id="c-plan")
        set_current_ids(run_id=rec["run_id"], chat_id="c-plan")
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / ".prometheus").mkdir()
            (Path(td) / ".prometheus" / "plan-name").write_text("ROADMAP.md\n", encoding="utf-8")
            workspace = OverlayWorkspace(Path(td))
            with patch("tools.artifact_store.write_artifact", return_value={"ok": True}), patch(
                "memory.chat_log.set_chat_plan"
            ):
                out = dispatch(
                    workspace,
                    "update_plan",
                    {
                        "items": [
                            {"id": "1", "status": "done", "text": "read the file"},
                            {"id": "2", "status": "active", "text": "tests passed"},
                            {"id": "3", "status": "pending", "text": "ship"},
                        ]
                    },
                    run_id=rec["run_id"],
                    plan=[],
                )
            self.assertTrue(out.get("ok"))
            self.assertEqual(get_run(rec["run_id"]).get("live_status"), "step 2/3 · tests passed")
            self.assertIn("tests passed", (Path(td) / "ROADMAP.md").read_text(encoding="utf-8"))

    def test_set_status_renames_the_chat_and_the_live_pane(self):
        import memory.chat_log as chat_log
        from agents.run_control import get_run, set_current_ids, start_run
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        rec = start_run(chat_id="status-chat")
        set_current_ids(run_id=rec["run_id"], chat_id="status-chat")
        with tempfile.TemporaryDirectory() as td:
            chats = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=chats):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                chat_log.append_chat_log("user", "rename the greeting", "status-chat")
                out = dispatch(
                    OverlayWorkspace(td),
                    "set_status",
                    {"title": "Greeting rename", "status": "tests running"},
                    run_id=rec["run_id"],
                    plan=[],
                )
                loaded = chat_log._load(chats / "status-chat.json")
        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("renamed"))
        self.assertEqual(loaded.get("title"), "Greeting rename")
        self.assertEqual(get_run(rec["run_id"]).get("live_status"), "tests running")


if __name__ == "__main__":
    unittest.main()
