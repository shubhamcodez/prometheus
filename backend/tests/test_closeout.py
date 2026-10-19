"""Notebook edit, MCP approval, cloud handoff, AI-comment wake, and review post."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class CloseoutTests(unittest.TestCase):
    def test_notebook_edit_keeps_output(self):
        from tools.product_wave2 import edit_notebook_cell, notebook_text

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "n.ipynb"
            path.write_text(
                json.dumps({"cells": [{"cell_type": "code", "source": "print(1)\n", "outputs": [{"text": ["1\n"]}]}]}),
                encoding="utf-8",
            )
            edited = edit_notebook_cell(path, 0, "print(2)\n")
            parsed = notebook_text(path)
        self.assertTrue(edited["ok"])
        self.assertIn("print(2)", parsed["cells"][0]["source"])
        self.assertIn("1", parsed["cells"][0]["output"])

    def test_mcp_tool_is_blocked_until_that_tool_is_approved(self):
        from tools.remaining import approve_mcp_tool, mcp_block_reason

        self.assertIsNotNone(mcp_block_reason("github", "create_issue"))
        approve_mcp_tool("github", "create_issue")
        self.assertIsNone(mcp_block_reason("github", "create_issue"))
        self.assertIsNotNone(mcp_block_reason("github", "delete_repo"))

    def test_handoff_roundtrip_skips_secrets(self):
        from tools.remaining import apply_handoff, export_handoff

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("print(1)\n", encoding="utf-8")
            packed = export_handoff(root, ["app.py"])
            packed["files"]["app.py"] = "print(2)\n"
            packed["files"][".env"] = "KEY=secret\n"
            result = apply_handoff(root, packed["files"])
            self.assertEqual((root / "app.py").read_text(encoding="utf-8"), "print(2)\n")
            self.assertIn(".env", result["skipped"])
            self.assertFalse((root / ".env").exists())

    def test_push_and_pull_a_handoff_branch(self):
        import shutil
        import subprocess

        from tools.remaining import pull_handoff_branch, push_handoff_branch

        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bare = root / "cloud.git"
            work = root / "work"
            agent = root / "agent"
            subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
            work.mkdir()
            (work / "app.py").write_text("print(1)\n", encoding="utf-8")
            pushed = push_handoff_branch(work, str(bare), "prometheus/handoff")
            self.assertTrue(pushed["ok"], pushed)
            subprocess.run(["git", "clone", str(bare), str(agent)], check=True, capture_output=True)
            (agent / "app.py").write_text("print(2)\n", encoding="utf-8")
            env = dict(**os.environ)
            env.update(
                {
                    "GIT_AUTHOR_NAME": "Cloud",
                    "GIT_AUTHOR_EMAIL": "cloud@localhost",
                    "GIT_COMMITTER_NAME": "Cloud",
                    "GIT_COMMITTER_EMAIL": "cloud@localhost",
                }
            )
            subprocess.run(["git", "add", "app.py"], cwd=agent, check=True, capture_output=True, env=env)
            subprocess.run(["git", "commit", "-m", "cloud edit"], cwd=agent, check=True, capture_output=True, env=env)
            subprocess.run(["git", "push", "origin", "prometheus/handoff"], cwd=agent, check=True, capture_output=True, env=env)
            pulled = pull_handoff_branch(work, str(bare), "prometheus/handoff")
            self.assertTrue(pulled["ok"], pulled)
            self.assertEqual((work / "app.py").read_text(encoding="utf-8"), "print(2)\n")

    def test_new_ai_comment_wakes_a_prompt(self):
        from tools.product_asks import take_due_parked
        from tools.remaining import wake_ai_comments

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("x = 1\n# first AI!\n", encoding="utf-8")
            with patch("tools.product_asks._park_dir", return_value=root / "parked"):
                (root / "parked").mkdir()
                self.assertEqual(wake_ai_comments(root, "chat"), [])
                text = (root / "app.py").read_text(encoding="utf-8")
                (root / "app.py").write_text(text + "# second AI?\n", encoding="utf-8")
                fresh = wake_ai_comments(root, "chat")
                due = take_due_parked(10**12)
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0]["kind"], "ask")
        self.assertTrue(any("second" in item.get("prompt", "") for item in due))

    def test_review_posts_when_a_token_is_set(self):
        from tools.product_wave2 import post_review

        class Response:
            status_code = 201

        with patch.dict(os.environ, {"GITLAB_TOKEN": "token"}, clear=False):
            result = post_review("gitlab", "group/repo", "7", "looks good", poster=lambda *a, **k: Response())
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], 201)

    def test_batch_posts_when_the_key_is_set(self):
        from tools.product_wave2 import submit_batch

        class Response:
            status_code = 200

        with tempfile.TemporaryDirectory() as td:
            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "key"}, clear=False),
                patch("config.data_root", return_value=Path(td)),
            ):
                result = submit_batch("summarize the night", poster=lambda *a, **k: Response())
        self.assertEqual(result["routed"], "anthropic")
        self.assertTrue(result["ok"])

    def test_mcp_call_is_refused_until_approved(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.remaining import approve_mcp_tool

        with tempfile.TemporaryDirectory() as td:
            ws = OverlayWorkspace(td)
            blocked = dispatch(ws, "mcp_call", {"server": "gh", "tool": "issues"}, run_id="r", plan=[])
            approve_mcp_tool("gh", "issues")
            allowed = dispatch(ws, "mcp_call", {"server": "gh", "tool": "issues"}, run_id="r", plan=[])
        self.assertTrue(blocked.get("ask"))
        self.assertTrue(allowed.get("ok"))
        self.assertFalse(allowed.get("ask"))

    def test_edit_notebook_tool_updates_the_cell(self):
        import json

        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            notebook = root / "n.ipynb"
            notebook.write_text(
                json.dumps({"cells": [{"cell_type": "code", "source": "print(1)\n", "outputs": [{"text": ["1\n"]}]}]}),
                encoding="utf-8",
            )
            result = dispatch(
                OverlayWorkspace(str(root)),
                "edit_notebook",
                {"path": "n.ipynb", "index": 0, "source": "print(3)\n"},
                run_id="r",
                plan=[],
            )
            saved = json.loads(notebook.read_text(encoding="utf-8"))
        self.assertTrue(result.get("ok"), result)
        self.assertIn("print(3)", "".join(saved["cells"][0]["source"]))

    def test_read_file_can_use_an_extra_repo(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            primary = root / "main"
            other = root / "other"
            primary.mkdir()
            other.mkdir()
            (primary / ".prometheus").mkdir()
            (primary / ".prometheus" / "extra-roots").write_text(f"other={other}\n", encoding="utf-8")
            (other / "lib.py").write_text("value = 7\n", encoding="utf-8")
            result = dispatch(
                OverlayWorkspace(str(primary)),
                "read_file",
                {"path": "other:lib.py"},
                run_id="r",
                plan=[],
            )
        self.assertTrue(result.get("ok"), result)
        self.assertIn("value = 7", result.get("content") or "")
        self.assertEqual(result.get("file"), "other:lib.py")

    def test_grep_finds_a_match_in_an_extra_repo(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            primary = root / "main"
            other = root / "other"
            primary.mkdir()
            other.mkdir()
            (primary / ".prometheus").mkdir()
            (primary / ".prometheus" / "extra-roots").write_text(f"other={other}\n", encoding="utf-8")
            (primary / "app.py").write_text("print('local')\n", encoding="utf-8")
            (other / "lib.py").write_text("needle = 1\n", encoding="utf-8")
            result = dispatch(
                OverlayWorkspace(str(primary)),
                "grep",
                {"pattern": "needle"},
                run_id="r",
                plan=[],
            )
        paths = [m.get("path") for m in result.get("matches") or []]
        self.assertIn("other:lib.py", paths)

    def test_loop_batch_is_stored_on_the_schedule(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "loops.json"
            with patch("tools.session_loops._path", return_value=path):
                out = run_slash("loop", "8h batch summarize the night", chat_id="c1")
            saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(out.get("ok"))
        self.assertTrue(saved[0]["batch"])
        self.assertEqual(saved[0]["prompt"], "summarize the night")

    def test_facts_revert_reports_the_diff(self):
        from tools.slash_runtime import run_slash

        with patch(
            "memory.facts.revert_last_facts",
            return_value={"ok": True, "restored": 1, "diff": [{"op": "add", "id": "1", "text": "use FastAPI"}]},
        ):
            out = run_slash("facts", "revert", chat_id="c1")
        self.assertTrue(out.get("ok"))
        self.assertIn("use FastAPI", out.get("markdown") or "")
        self.assertIn("add", out.get("markdown") or "")

    def test_queue_command_adds_several_items(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "issue-queue.json"
            with patch("tools.product_asks._queue_path", return_value=path):
                added = run_slash("queue", "fix login | fix logout", chat_id="c1")
                listed = run_slash("queue", "", chat_id="c1")
        self.assertIn("Queued 2", added.get("markdown") or "")
        self.assertIn("fix login", listed.get("markdown") or "")
        self.assertIn("fix logout", listed.get("markdown") or "")

    def test_queue_next_starts_only_the_first_item(self):
        from tools.product_asks import list_issue_queue, take_due_parked
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            queue_path = Path(td) / "issue-queue.json"
            with (
                patch("tools.product_asks._queue_path", return_value=queue_path),
                patch("tools.product_asks._park_dir", return_value=Path(td)),
            ):
                run_slash("queue", "fix login | fix logout", chat_id="c1")
                started = run_slash("queue", "next", chat_id="c1")
                items = list_issue_queue()
                due = take_due_parked(10**12)
        self.assertIn("fix login", started.get("markdown") or "")
        self.assertEqual([item["status"] for item in items], ["started", "queued"])
        self.assertIn("fix login", due[0]["prompt"])

    def test_profile_command_saves_and_switches(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = root / "prometheus-config.yaml"
            live.write_text("run_mode: agent\n", encoding="utf-8")
            with (
                patch("config.data_root", return_value=root),
                patch("config._config_yaml_path", return_value=live),
                patch("config._invalidate_config_cache"),
            ):
                saved = run_slash("profile", "save work", chat_id="c1")
                live.write_text("run_mode: plan\n", encoding="utf-8")
                switched = run_slash("profile", "work", chat_id="c1")
            self.assertIn("Saved profile", saved.get("markdown") or "")
            self.assertIn("Switched", switched.get("markdown") or "")
            self.assertIn("agent", live.read_text(encoding="utf-8"))

    def test_encrypt_command_rewrites_an_existing_chat(self):
        import memory.chat_log as chat_log
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            chats = Path(td)
            with (
                patch.dict(os.environ, {"PROMETHEUS_ENCRYPT_CHATS": ""}, clear=False),
                patch("memory.chat_log.chats_dir", return_value=chats),
            ):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
                chat_log.append_chat_log("user", "secret plan", "enc2")
                plain = (chats / "enc2.json").read_text(encoding="utf-8")
                turned_on = run_slash("encrypt", "on", chat_id="enc2")
                sealed = (chats / "enc2.json").read_text(encoding="utf-8")
                loaded = chat_log._load(chats / "enc2.json")
        self.assertIn("secret plan", plain)
        self.assertNotIn("secret plan", sealed)
        self.assertIn("encrypted", turned_on.get("markdown") or "")
        self.assertEqual(loaded["messages"][0]["content"], "secret plan")
        os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)

    def test_wake_command_creates_a_webhook_that_parks_a_prompt(self):
        from tools.product_asks import accept_webhook, take_due_parked
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("tools.product_asks._hook_dir", return_value=root / "hooks"),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
            ):
                (root / "hooks").mkdir()
                (root / "parked").mkdir()
                made = run_slash("wake", "ci failed", chat_id="c1")
                token = (made.get("markdown") or "").split("/automation/webhooks/")[1].split("`")[0].strip()
                accepted = accept_webhook(token, "build 9")
                due = take_due_parked(10**12)
        self.assertTrue(accepted.get("ok"))
        self.assertTrue(any("ci failed" in item.get("prompt", "") and "build 9" in item.get("prompt", "") for item in due))

    def test_hunk_command_approves_and_unblocks_the_write(self):
        from tools.remaining import hunk_block_reason, stage_hunks
        from tools.slash_runtime import run_slash

        stage_hunks("src/app.py", "@@ -1 +1 @@\n-a\n+b\n")
        self.assertIsNotNone(hunk_block_reason("src/app.py"))
        out = run_slash("hunk", "approve src/app.py 1", chat_id="c1")
        self.assertIn("Approved hunk 1", out.get("markdown") or "")
        self.assertIsNone(hunk_block_reason("src/app.py"))

    def test_mcp_command_approves_only_the_named_tool(self):
        from tools.remaining import mcp_block_reason
        from tools.slash_runtime import run_slash

        self.assertIsNotNone(mcp_block_reason("gitlab", "note"))
        out = run_slash("mcp", "approve gitlab note", chat_id="c1")
        self.assertIn("Approved", out.get("markdown") or "")
        self.assertIsNone(mcp_block_reason("gitlab", "note"))
        self.assertIsNotNone(mcp_block_reason("gitlab", "delete"))

    def test_shell_command_reuses_one_session(self):
        from tools.slash_runtime import run_slash

        with (
            patch("tools.shell_runner.start_shell_session", return_value={"ok": True, "id": "s1", "shell": "powershell"}) as started,
            patch("tools.shell_runner.write_shell_session", return_value={"ok": True, "id": "s1", "output": "hello"}) as wrote,
        ):
            out = run_slash("shell", "echo hello", chat_id="shell-chat")
        started.assert_called_once()
        wrote.assert_called_once()
        self.assertEqual(wrote.call_args.args[0], "s1")
        self.assertIn("hello", out.get("markdown") or "")

    def test_handoff_push_uses_the_linked_workspace(self):
        from tools.slash_runtime import run_slash

        with (
            patch("config.get_workspace_root", return_value="D:/work"),
            patch("tools.remaining.push_handoff_branch", return_value={"ok": True, "branch": "prometheus/handoff"}) as pushed,
        ):
            out = run_slash("handoff", "push origin feature", chat_id="c1")
        self.assertIn("Pushed", out.get("markdown") or "")
        self.assertEqual(pushed.call_args.args[1], "origin")
        self.assertEqual(pushed.call_args.args[2], "feature")

    def test_architect_command_sets_the_mode(self):
        from tools.slash_runtime import run_slash

        with patch("config.set_run_mode", return_value="architect") as setter:
            out = run_slash("architect", "", chat_id="c1")
        setter.assert_called_once_with("architect")
        self.assertEqual(out.get("set_mode"), "architect")
        self.assertIn("Architect", out.get("markdown") or "")

    def test_fan_command_creates_worktrees_for_the_workspace(self):
        from tools.slash_runtime import run_slash

        with (
            patch("config.get_workspace_root", return_value="D:/work"),
            patch("tools.remaining.fan_git_worktrees", return_value=["D:/work-wt-0", "D:/work-wt-1"]) as fanned,
        ):
            out = run_slash("fan", "2", chat_id="c1")
        fanned.assert_called_once()
        self.assertEqual(fanned.call_args.args[1], 2)
        self.assertIn("work-wt-0", out.get("markdown") or "")

    def test_decision_command_appends_a_line(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            with patch("config.get_workspace_root", return_value=td):
                first = run_slash("decision", "use FastAPI", chat_id="c1")
                second = run_slash("decision", "do not use Flask", chat_id="c1")
            body = (Path(td) / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertIn("Appended", first.get("markdown") or "")
        self.assertLess(body.index("use FastAPI"), body.index("do not use Flask"))
        self.assertIn("do not use Flask", second.get("markdown") or "")

    def test_usage_includes_cost_for_the_last_task(self):
        from tools.slash_runtime import run_slash

        with patch(
            "observability.trace.list_traces",
            return_value=[{"route": "chat", "token_input": 1_000_000, "token_output": 0, "duration_sec": 1}],
        ):
            out = run_slash("usage", "", chat_id="c1")
        self.assertIn("Estimated cost: $0.5000", out.get("markdown") or "")
        self.assertIn("cost=$0.5000", out.get("markdown") or "")

    def test_review_command_posts_to_the_named_host(self):
        from tools.slash_runtime import run_slash

        with patch(
            "tools.product_wave2.post_review",
            return_value={"ok": True, "status": 201, "host": "gitlab"},
        ) as posted:
            out = run_slash("review", "gitlab group/repo 7 looks good", chat_id="c1")
        self.assertIn("Posted the review", out.get("markdown") or "")
        posted.assert_called_once()


if __name__ == "__main__":
    unittest.main()
