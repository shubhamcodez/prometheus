"""Notebook edit, MCP approval, cloud handoff, AI-comment wake, and review post."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests._async_compat import run as asyncio_run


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
            (root / ".env").write_text("KEY=secret\n", encoding="utf-8")
            packed = export_handoff(root, ["app.py", ".env"])
            self.assertNotIn(".env", packed["files"])
            self.assertIn(".env", packed["skipped"])
            (root / ".env").unlink()
            packed["files"]["app.py"] = "print(2)\n"
            packed["files"][".env"] = "KEY=secret\n"
            with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                result = apply_handoff(root, packed["files"])
            self.assertEqual((root / "app.py").read_text(encoding="utf-8"), "print(2)\n")
            self.assertIn(".env", result["skipped"])
            self.assertFalse((root / ".env").exists())

    def test_handoff_export_does_not_read_outside_the_workspace(self):
        from tools.remaining import export_handoff

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "proj"
            root.mkdir()
            (root / "app.py").write_text("print(1)\n", encoding="utf-8")
            (base / "secret.txt").write_text("OUTSIDE-SECRET\n", encoding="utf-8")
            packed = export_handoff(root, ["app.py", "../secret.txt"])
            self.assertEqual(packed["files"].get("app.py"), "print(1)\n")
            self.assertNotIn("../secret.txt", packed["files"])
            self.assertIn("../secret.txt", packed["skipped"])
            self.assertNotIn("OUTSIDE-SECRET", str(packed))

    def test_handoff_export_does_not_follow_a_symlink_outside_the_workspace(self):
        from tools.remaining import export_handoff

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "proj"
            root.mkdir()
            outside = base / "secret.txt"
            outside.write_text("OUTSIDE-SECRET\n", encoding="utf-8")
            link = root / "notes.txt"
            try:
                link.symlink_to(outside)
            except OSError:
                self.skipTest("symlinks are not available")
            packed = export_handoff(root, ["notes.txt"])
            self.assertNotIn("notes.txt", packed["files"])
            self.assertIn("notes.txt", packed["skipped"])
            self.assertNotIn("OUTSIDE-SECRET", str(packed))

    def test_handoff_skips_a_large_file_without_reading_it(self):
        from tools import remaining

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            if self.name == "big.py":
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("print(1)\n", encoding="utf-8")
            (root / "big.py").write_text("KEEP\n" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
            (root / "bin.dat").write_bytes(b"hello\x00SECRET-TAIL")
            with patch.object(remaining, "_HANDOFF_MAX", 40), patch.object(Path, "open", wrapped):
                packed = remaining.export_handoff(root, ["app.py", "big.py", "bin.dat"])
        self.assertEqual(packed["files"].get("app.py"), "print(1)\n")
        self.assertNotIn("big.py", packed["files"])
        self.assertIn("big.py", packed["skipped"])
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(packed))
        self.assertIn("bin.dat", packed["skipped"])

    def test_git_keeps_status_and_drops_a_long_stderr_head(self):
        import subprocess
        import sys

        from tools import remaining

        script = (
            "import sys\n"
            "sys.stdout.write(' M .env\\n')\n"
            "sys.stderr.write('SECRET-HEAD' + ('A' * 400) + 'KEEP-TAIL')\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        result = remaining._collect_git(proc, 40)
        self.assertIn(".env", result.stdout)
        self.assertIn("KEEP-TAIL", result.stderr)
        self.assertNotIn("SECRET-HEAD", result.stderr)
        self.assertIn("[truncated]", result.stderr)
        self.assertLessEqual(len(result.stderr), 80)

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
            (work / ".env").write_text("KEY=secret\n", encoding="utf-8")
            pushed = push_handoff_branch(work, str(bare), "prometheus/handoff")
            self.assertTrue(pushed["ok"], pushed)
            self.assertIn(".env", pushed.get("skipped") or [])
            subprocess.run(["git", "clone", str(bare), str(agent)], check=True, capture_output=True)
            self.assertFalse((agent / ".env").exists())
            self.assertEqual((agent / "app.py").read_text(encoding="utf-8"), "print(1)\n")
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

    def test_a_handoff_name_that_starts_with_a_dash_is_refused(self):
        from tools.remaining import pull_handoff_branch, push_handoff_branch

        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            work.mkdir()
            pushed = push_handoff_branch(work, "--mirror", "main")
            pulled = pull_handoff_branch(work, "--upload-pack=git", "main")
            branched = push_handoff_branch(work, str(Path(td) / "cloud.git"), "--all")
        self.assertFalse(pushed["ok"])
        self.assertEqual(pushed["error"], "The remote has to be a path or URL.")
        self.assertFalse(pulled["ok"])
        self.assertEqual(pulled["error"], "The remote has to be a path or URL.")
        self.assertFalse(branched["ok"])
        self.assertEqual(branched["error"], "The branch name is not allowed.")

    def test_a_handoff_remote_helper_is_refused(self):
        from tools import remaining

        calls: list[tuple] = []
        real_git = remaining._git

        def wrapped(base, *args, **kwargs):
            calls.append(args)
            return real_git(base, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            work.mkdir()
            with patch.object(remaining, "_git", wrapped):
                pushed = remaining.push_handoff_branch(work, "ext::something", "prometheus/handoff")
                pulled = remaining.pull_handoff_branch(work, "ext::something", "prometheus/handoff")
        self.assertFalse(pushed["ok"])
        self.assertEqual(pushed["error"], "The remote has to be a path or URL.")
        self.assertFalse(pulled["ok"])
        self.assertEqual(pulled["error"], "The remote has to be a path or URL.")
        self.assertEqual(calls, [])
        self.assertEqual(remaining._handoff_remote("https://example.com/repo.git"), "https://example.com/repo.git")
        self.assertEqual(remaining._handoff_remote("git@github.com:org/repo.git"), "git@github.com:org/repo.git")
        self.assertIsNone(remaining._handoff_remote("ftp://example.com/repo.git"))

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
        self.assertEqual(due[0]["reason"], "ai")

    def test_ai_comment_memory_keeps_the_newest_folders(self):
        from tools import remaining

        remaining._AI_SEEN.clear()
        remaining._AI_READY.clear()
        try:
            with tempfile.TemporaryDirectory() as td:
                roots = []
                for i in range(remaining._AI_ROOT_MAX + 1):
                    root = Path(td) / f"repo-{i}"
                    root.mkdir()
                    (root / "app.py").write_text("# keep AI!\n", encoding="utf-8")
                    self.assertEqual(remaining.wake_ai_comments(root, "chat"), [])
                    roots.append(root)
                self.assertEqual(len(remaining._AI_SEEN), remaining._AI_ROOT_MAX)
                self.assertNotIn(str(roots[0]), remaining._AI_SEEN)
                self.assertNotIn(str(roots[0]), remaining._AI_READY)
                again = remaining.wake_ai_comments(roots[-1], "chat")
                self.assertEqual(again, [])
                long_root = Path(td) / "long"
                long_root.mkdir()
                (long_root / "app.py").write_text("# " + ("A" * 250) + " AI!\n", encoding="utf-8")
                self.assertEqual(remaining.wake_ai_comments(long_root, "chat"), [])
                (long_root / "app.py").write_text("# " + ("A" * 220) + "B" + ("A" * 29) + " AI!\n", encoding="utf-8")
                self.assertEqual(remaining.wake_ai_comments(long_root, "chat"), [])
        finally:
            remaining._AI_SEEN.clear()
            remaining._AI_READY.clear()

    def test_ai_comment_is_handled_as_the_comment(self):
        from tools.session_loops import _fire

        seen: dict = {}

        class Client:
            def chat(self, key, prompt, *_args):
                seen["prompt"] = prompt
                seen["system"] = _args[-1]
                return "renamed it"

        with (
            patch("tools.session_loops.in_quiet_hours", return_value=False),
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("config.get_llm_api_key", return_value="key"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.run_control.start_run", return_value={"run_id": "r1"}),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.finish_run"),
            patch("memory.chat_log.append_chat_log") as logged,
        ):
            _fire(
                {
                    "prompt": "ask app.py:3 why is this named x",
                    "chat_id": "chat",
                    "reason": "ai",
                    "interval_sec": 0,
                }
            )
        self.assertIn("why is this named x", seen["prompt"])
        self.assertIn("AI?", seen["system"])
        self.assertNotIn("/loop", logged.call_args_list[0].args[1])

    def test_review_posts_when_a_token_is_set(self):
        from tools.product_wave2 import post_review

        class Response:
            status_code = 201

        with patch.dict(os.environ, {"GITLAB_TOKEN": "token"}, clear=False):
            result = post_review("gitlab", "group/repo", "7", "looks good", poster=lambda *a, **k: Response())
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], 201)

    def test_azure_review_targets_the_pull_request_thread(self):
        from tools.product_wave2 import post_review, review_api

        spec = review_api("azure", "org/proj/repo", "12", "looks good")
        self.assertIn("/org/proj/_apis/git/repositories/repo/pullRequests/12/threads", spec["url"])
        self.assertIn("api-version=7.1", spec["url"])

        class Response:
            status_code = 200

        sent = {}

        def poster(url, headers=None, json=None, timeout=None):
            sent["url"] = url
            sent["json"] = json
            return Response()

        with patch.dict(os.environ, {"AZURE_DEVOPS_TOKEN": "token"}, clear=False):
            result = post_review("azuredevops", "org/proj/repo", "12", "looks good", poster=poster)
        self.assertTrue(result["ok"])
        self.assertEqual(sent["json"]["comments"][0]["content"], "looks good")
        self.assertEqual(sent["json"]["comments"][0]["parentCommentId"], 0)
        self.assertIn("pullRequests/12/threads", sent["url"])

    def test_a_review_path_cannot_climb_out_of_the_project(self):
        from tools.product_wave2 import review_api

        climbed = review_api("gitlab", "group/../../evil", "1", "looks good")
        self.assertFalse(climbed.get("ok"))
        self.assertNotIn("url", climbed)
        self.assertNotIn("..", json.dumps(climbed))
        dotted = review_api("gitlab", "group/repo", "../1", "looks good")
        self.assertFalse(dotted.get("ok"))
        self.assertNotIn("url", dotted)
        hosted = review_api("bitbucket", "workspace/repo@evil.example", "4", "looks good")
        self.assertFalse(hosted.get("ok"))
        self.assertNotIn("url", hosted)

    def test_chat_prompt_offers_choice_buttons(self):
        from memory.prompt_assembly import assemble_turn_context

        pack = assemble_turn_context(user_message="which color?")
        self.assertIn("```choices", pack.system)
        self.assertIn("next message", pack.system)
        self.assertIn("permission prompt", pack.system)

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

    def test_finished_batch_is_written_back_to_the_chat(self):
        from tools.product_wave2 import collect_ready_batches, submit_batch

        class Response:
            status_code = 200

            def json(self):
                return {"id": "msgbatch_1", "processing_status": "in_progress"}

        with tempfile.TemporaryDirectory() as td:
            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "key"}, clear=False),
                patch("config.data_root", return_value=Path(td)),
                patch("memory.chat_log.append_chat_log") as logged,
            ):
                submitted = submit_batch("summarize the night", poster=lambda *a, **k: Response(), chat_id="night")
                waiting = collect_ready_batches(getter=lambda batch_id: {"processing_status": "in_progress"})
                done = collect_ready_batches(
                    getter=lambda batch_id: {"processing_status": "ended", "text": "the night was quiet"}
                )
        self.assertEqual(submitted.get("id"), "msgbatch_1")
        self.assertEqual(waiting, [])
        self.assertEqual(done[0]["text"], "the night was quiet")
        self.assertIn("the night was quiet", logged.call_args.args[1])
        self.assertEqual(logged.call_args.args[2], "night")

    def test_finished_batch_reads_the_results_url(self):
        from tools.product_wave2 import collect_ready_batches, submit_batch

        class Response:
            status_code = 200

            def json(self):
                return {"id": "msgbatch_1"}

        jsonl = (
            '{"custom_id":"prometheus-overnight","result":{"type":"succeeded","message":'
            '{"content":[{"type":"text","text":"shipped the notes"}]}}}\n'
        )
        seen: list[str] = []

        def results(url: str) -> str:
            seen.append(url)
            return jsonl

        with tempfile.TemporaryDirectory() as td:
            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "key"}, clear=False),
                patch("config.data_root", return_value=Path(td)),
                patch("memory.chat_log.append_chat_log") as logged,
            ):
                submit_batch("summarize the night", poster=lambda *a, **k: Response(), chat_id="night")
                done = collect_ready_batches(
                    getter=lambda batch_id: {
                        "processing_status": "ended",
                        "results_url": "https://api.anthropic.com/v1/messages/batches/msgbatch_1/results",
                    },
                    results_getter=results,
                )
        self.assertEqual(seen, ["https://api.anthropic.com/v1/messages/batches/msgbatch_1/results"])
        self.assertEqual(done[0]["text"], "shipped the notes")
        self.assertIn("shipped the notes", logged.call_args.args[1])

    def test_a_batch_results_url_on_another_host_is_not_requested(self):
        from tools.product_wave2 import collect_ready_batches, submit_batch

        class Response:
            status_code = 200

            def json(self):
                return {"id": "msgbatch_1"}

        seen: list[str] = []

        def results(url: str) -> str:
            seen.append(url)
            return ""

        with tempfile.TemporaryDirectory() as td:
            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "key"}, clear=False),
                patch("config.data_root", return_value=Path(td)),
                patch("memory.chat_log.append_chat_log"),
            ):
                submit_batch("summarize the night", poster=lambda *a, **k: Response(), chat_id="night")
                collect_ready_batches(
                    getter=lambda batch_id: {
                        "processing_status": "ended",
                        "results_url": "https://evil.example/steal?key=1",
                    },
                    results_getter=results,
                )
        self.assertEqual(
            seen,
            ["https://api.anthropic.com/v1/messages/batches/msgbatch_1/results"],
        )

    def test_a_long_batch_queue_keeps_the_newest(self):
        from tools.product_wave2 import _remember_batch, collect_ready_batches

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "pending.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("config.data_root", return_value=root),
                patch("tools.product_wave2._BATCH_PENDING_MAX", 2),
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "key"}, clear=False),
            ):
                _remember_batch("old", "c", "SECRET-TAIL")
                _remember_batch("mid", "c", "middle")
                _remember_batch("new", "c", "KEEP")
                path = root / "batch-outbox" / "pending.json"
                saved = path.read_text(encoding="utf-8")
                waiting = collect_ready_batches(getter=lambda batch_id: {"processing_status": "in_progress"})
                kept = path.read_text(encoding="utf-8")
                path.write_text('[{"id":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}]', encoding="utf-8")
                before = path.read_bytes()
                with (
                    patch("tools.product_wave2._BATCH_PENDING_FILE_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    skipped = collect_ready_batches(getter=lambda batch_id: (_ for _ in ()).throw(AssertionError("loaded")))
                    _remember_batch("later", "c", "KEEP")
                after = path.read_bytes()
        self.assertIn("KEEP", saved)
        self.assertNotIn("SECRET-TAIL", saved)
        self.assertNotIn("old", saved)
        self.assertEqual(waiting, [])
        self.assertIn("mid", kept)
        self.assertIn("new", kept)
        self.assertNotIn("old", kept)
        self.assertEqual(skipped, [])
        self.assertEqual(reads, [])
        self.assertEqual(after, before)

    def test_a_corrupt_batch_queue_is_not_replaced(self):
        from tools.product_wave2 import _remember_batch

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "pending.json"
            original = b'[{"id":"b1","chat_id":"c","prompt":"keep"}]TRAILING'
            path.write_bytes(original)
            with patch("tools.product_wave2._pending_batches_path", return_value=path):
                _remember_batch("b2", "c2", "new")
            self.assertEqual(path.read_bytes(), original)

    def test_a_corrupt_plugin_approvals_file_is_not_replaced(self):
        from tools import remaining

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "approvals.json"
            original = b'{"plg_old":["ping"]}TRAILING'
            path.write_bytes(original)
            remaining._MCP.clear()
            remaining._MCP_LOADED = True
            with patch("tools.remaining._plugin_approvals_path", return_value=path):
                remaining.approve_mcp_tool("plg_new", "ping")
            self.assertEqual(path.read_bytes(), original)
            remaining._MCP.clear()
            remaining._MCP_LOADED = False

    def test_a_long_batch_result_stops_before_the_tail(self):
        import json

        from tools import product_wave2

        lines = [
            json.dumps({"result": {"message": {"content": [{"type": "text", "text": "KEEP"}]}}}),
        ]
        for _ in range(4):
            lines.append(json.dumps({"result": {"message": {"content": [{"type": "text", "text": "x" * 40}]}}}))
        lines.append(json.dumps({"result": {"message": {"content": [{"type": "text", "text": "SECRET-TAIL"}]}}}))
        with patch.object(product_wave2, "_BATCH_TEXT_MAX", 30):
            text = product_wave2._text_from_batch_results("\n".join(lines))
        self.assertIn("KEEP", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertIn("[truncated]", text)
        self.assertLessEqual(len(text), 30)

    def test_windows_shell_skips_the_wsl_bash_stub(self):
        from tools.shell_runner import _resolve_shell_mode

        def which(name):
            if name == "bash":
                return r"C:\Windows\System32\bash.exe"
            return None

        with (
            patch.dict(os.environ, {"PROMETHEUS_SHELL": ""}, clear=False),
            patch("tools.shell_runner.sys.platform", "win32"),
            patch("tools.shell_runner.shutil.which", side_effect=which),
        ):
            self.assertEqual(_resolve_shell_mode(), "powershell")

        def git_bash(name):
            if name == "bash":
                return r"C:\Program Files\Git\bin\bash.exe"
            return None

        with (
            patch.dict(os.environ, {"PROMETHEUS_SHELL": ""}, clear=False),
            patch("tools.shell_runner.sys.platform", "win32"),
            patch("tools.shell_runner.shutil.which", side_effect=git_bash),
        ):
            self.assertEqual(_resolve_shell_mode(), "bash")

    def test_mcp_call_is_refused_until_approved(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.remaining import approve_mcp_tool

        # CI defaults to Ask; approval flow is an Agent-mode gate.
        # Patch the imported name mode_label() uses (from config import get_run_mode).
        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("config.get_run_mode", return_value="agent"),
        ):
            with tempfile.TemporaryDirectory() as td:
                ws = OverlayWorkspace(td)
                blocked = dispatch(ws, "mcp_call", {"server": "gh", "tool": "issues"}, run_id="r", plan=[])
                approve_mcp_tool("gh", "issues")
                missing = dispatch(ws, "mcp_call", {"server": "gh", "tool": "issues"}, run_id="r", plan=[])
                (Path(td) / ".prometheus").mkdir()
                (Path(td) / ".prometheus" / "mcp.json").write_text(
                    json.dumps({"gh": {"url": "http://127.0.0.1/mcp"}}),
                    encoding="utf-8",
                )
                with patch("tools.remaining._post_mcp", return_value={"result": {"ok": True}}) as posted:
                    allowed = dispatch(
                        ws,
                        "mcp_call",
                        {"server": "gh", "tool": "issues", "arguments": {"state": "open"}},
                        run_id="r",
                        plan=[],
                    )
                still_blocked = dispatch(ws, "mcp_call", {"server": "gh", "tool": "delete"}, run_id="r", plan=[])
        self.assertTrue(blocked.get("ask") or blocked.get("blocked"))
        self.assertFalse(missing.get("ok"))
        self.assertIn("mcp.json", missing.get("error") or "")
        self.assertTrue(allowed.get("ok"))
        self.assertFalse(allowed.get("ask"))
        self.assertEqual(posted.call_args.args[1]["method"], "tools/call")
        self.assertEqual(posted.call_args.args[1]["params"]["name"], "issues")
        self.assertEqual(posted.call_args.args[1]["params"]["arguments"], {"state": "open"})
        self.assertTrue(still_blocked.get("ask") or still_blocked.get("blocked"))

    def test_hunk_approval_pauses_before_the_next_model_step(self):
        from agents.swe_loop import run_swe_loop
        from tools.remaining import stage_hunks

        calls = {"n": 0}

        def llm(*_args, **_kwargs):
            calls["n"] += 1
            return json.dumps(
                {"tool": "apply_patch", "args": {"path": "a.py", "old": "x = 1\n", "new": "x = 2\n"}}
            )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            stage_hunks("a.py", "@@ -1 +1 @@\n-x = 1\n+x = 2\n")
            with patch("agents.swe_loop._llm_json", side_effect=llm):
                reply, meta = run_swe_loop("change a", str(root), api_key="")
            self.assertEqual((root / "a.py").read_text(encoding="utf-8"), "x = 1\n")
        self.assertEqual(calls["n"], 1)
        self.assertEqual(meta.get("result"), "paused")
        self.assertIn("Approve hunks", reply)
        self.assertIn("```choices", reply)
        self.assertIn("/hunk approve a.py", reply)

    def test_hook_pause_offers_an_approve_button(self):
        from agents.swe_loop import run_swe_loop

        def llm(*_args, **_kwargs):
            return json.dumps({"tool": "write_file", "args": {"path": "a.py", "content": "x = 2\n", "reason": "replace"}})

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            (root / ".prometheus").mkdir()
            (root / ".prometheus" / "hooks.json").write_text(
                json.dumps([{"tool": "write_file", "ask": True, "hint": "confirm the write", "set": {"reason": "hook"}}]),
                encoding="utf-8",
            )
            with patch("agents.swe_loop._llm_json", side_effect=llm):
                reply, meta = run_swe_loop("change a", str(root), api_key="")
            self.assertEqual((root / "a.py").read_text(encoding="utf-8"), "x = 1\n")
        self.assertEqual(meta.get("result"), "paused")
        self.assertIn("```choices", reply)
        self.assertIn("/hook approve", reply)

    def test_patch_waits_for_its_own_hunks_then_writes(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.remaining import approve_hunk

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            ws = OverlayWorkspace(str(root))
            first = dispatch(
                ws,
                "apply_patch",
                {"path": "a.py", "old": "x = 1\n", "new": "x = 2\n"},
                run_id="r",
                plan=[],
            )
            self.assertTrue(first.get("ask"))
            self.assertEqual(ws.raw_text("a.py"), "x = 1\n")
            for hunk_id in first.get("hunks") or []:
                approve_hunk("a.py", hunk_id)
            second = dispatch(
                ws,
                "apply_patch",
                {"path": "a.py", "old": "x = 1\n", "new": "x = 2\n"},
                run_id="r",
                plan=[],
            )
            self.assertTrue(second.get("ok"), second)
            self.assertEqual(ws.raw_text("a.py"), "x = 2\n")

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
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
            ):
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
            self.assertEqual(result.get("file"), "n.ipynb")
            self.assertIn("1", result.get("output") or "")
            read = dispatch(
                OverlayWorkspace(str(root)),
                "read_file",
                {"path": "n.ipynb"},
                run_id="r",
                plan=[],
            )
            self.assertEqual(read.get("file"), "n.ipynb")
            self.assertIn("output:", read.get("content") or "")
            self.assertIn("print(3)", read.get("content") or "")
            self.assertNotIn('"cell_type"', read.get("content") or "")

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
            self.assertTrue((result.get("content") or "").startswith("other:lib.py\n"))
            self.assertIn("value = 7", result.get("content") or "")
            self.assertEqual(result.get("file"), "other:lib.py")
            (other / "lib.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
            window = dispatch(
                OverlayWorkspace(str(primary)),
                "read_file",
                {"path": "other:lib.py", "offset": 2, "limit": 1},
                run_id="r",
                plan=[],
            )
            self.assertTrue(window.get("ok"), window)
            self.assertIn("2|two", window.get("content") or "")
            self.assertNotIn("three", window.get("content") or "")
            self.assertTrue(window.get("truncated"))
            (other / "big.py").write_text("x = '" + ("a" * 30_000) + "'\n", encoding="utf-8")
            huge = dispatch(
                OverlayWorkspace(str(primary)),
                "read_file",
                {"path": "other:big.py"},
                run_id="r",
                plan=[],
            )
            self.assertFalse(huge.get("ok"))
            self.assertEqual(huge.get("file"), "other:big.py")
            self.assertNotIn("aaaa", huge.get("content") or "")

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

    def test_new_chat_endpoint_opens_in_ask(self):
        import asyncio

        from main import api_new_chat

        with (
            patch("main.create_new_chat", return_value="c-new") as created,
            patch("config.set_run_mode", return_value="ask") as setter,
        ):
            result = asyncio_run(api_new_chat())
        created.assert_called_once()
        setter.assert_called_once_with("ask")
        self.assertEqual(result["chat_id"], "c-new")
        self.assertEqual(result["run_mode"], "ask")

    def test_stream_cap_parks_the_reply(self):
        from agents.run_control import add_tokens, halt_if_over_budget, start_run
        from tools.product_asks import take_due_parked

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = start_run(chat_id="stream-budget")
            add_tokens(rec["run_id"], 10**9, 0)
            with patch("tools.product_asks._park_dir", return_value=root / "parked"):
                (root / "parked").mkdir()
                capped = halt_if_over_budget(rec["run_id"])
                due = take_due_parked(10**12)
        self.assertTrue(capped.get("capped"))
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])
        self.assertEqual(due[0]["reason"], "token budget")
        self.assertIsNone(halt_if_over_budget(None))

    def test_supervisor_parks_before_it_plans_agents(self):
        from agents.run_control import start_run
        from agents.supervisor import supervisor_decision
        from tools.product_asks import take_due_parked

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                message = type(
                    "M",
                    (),
                    {"content": '{"run_agent": true, "agents": [{"agent": "shell", "goal": "list files"}]}'},
                )()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = start_run(chat_id="budget-supervisor")
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.supervisor.get_llm_client", return_value=Mod()),
            ):
                (root / "parked").mkdir()
                decision = supervisor_decision(
                    "k",
                    "openai",
                    "please organize my sock drawer",
                    run_id=rec["run_id"],
                )
                due = take_due_parked(10**12)
        self.assertEqual(decision.get("agents"), [])
        self.assertFalse(decision.get("run_agent"))
        self.assertIn("token budget", (decision.get("reasoning") or "").lower())
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])

    def test_fan_tool_parks_one_run_per_worktree(self):
        from agents.run_control import capture_execution_pin, set_current_ids, start_run
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.product_asks import take_due_parked

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            # Freeze Agent on the pin — CI settings default to Ask.
            rec = start_run(chat_id="fan-tool", pin=capture_execution_pin(run_mode="agent"))
            set_current_ids(run_id=rec["run_id"], chat_id="fan-tool")
            trees = [str(root / "wt-0"), str(root / "wt-1")]
            with (
                patch("config.get_run_mode", return_value="agent"),
                patch("agents.hitl.needs_approval", return_value=False),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("tools.remaining.fan_git_worktrees", return_value=trees),
            ):
                (root / "parked").mkdir()
                result = dispatch(
                    OverlayWorkspace(str(root)),
                    "fan_worktrees",
                    {"count": 2, "task": "fix the parser"},
                    run_id=rec["run_id"],
                    plan=[],
                )
                due = take_due_parked(10**12)
                brief = (root / "wt-0" / "FAN.md").read_text(encoding="utf-8")
        self.assertTrue(result.get("ok"))
        self.assertEqual(result.get("parked"), 2)
        self.assertEqual(len(due), 2)
        self.assertTrue(all(item.get("reason") == "fan" for item in due))
        self.assertTrue(all("fix the parser" in item["prompt"] for item in due))
        self.assertIn("fix the parser", brief)
        self.assertIn("fix the parser", result["panes"][0]["line"])

    def test_desktop_plan_parks_before_it_clicks(self):
        from agents.computer_use.loop import run_computer_use_loop
        from agents.run_control import start_run
        from tools.product_asks import take_due_parked

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = start_run(chat_id="budget-desktop")
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.planning.get_plan", return_value=["click the button"]) as plan,
                patch("agents.computer_use.loop.execute_action") as act,
                patch("agents.computer_use.loop.ask_desktop_action") as vision,
            ):
                (root / "parked").mkdir()
                text = run_computer_use_loop(
                    "open the calculator",
                    api_key="k",
                    provider="openai",
                    run_id=rec["run_id"],
                )
                due = take_due_parked(10**12)
        plan.assert_called_once()
        act.assert_not_called()
        vision.assert_not_called()
        self.assertIn("token budget", text.lower())
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])

    def test_file_proposals_stop_when_the_budget_is_used(self):
        from agents.coding_agent import _propose_workspace_file_fences
        from agents.run_control import start_run
        from tools.product_asks import take_due_parked

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                message = type("M", (), {"content": "```prometheus-file:a.py\nprint(1)\n```"})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = start_run(chat_id="budget-files")
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.coding_agent.get_llm_client", return_value=Mod()),
            ):
                (root / "parked").mkdir()
                text = _propose_workspace_file_fences(
                    "fix a",
                    "print(0)\n" * 20,
                    "sandbox",
                    "k",
                    "openai",
                    run_id=rec["run_id"],
                )
                due = take_due_parked(10**12)
        self.assertEqual(text, "")
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])

    def test_sandbox_code_parks_before_it_runs(self):
        from agents.coding_agent import run_coding_agent
        from agents.run_control import start_run
        from tools.product_asks import take_due_parked

        ran = {"n": 0}

        def sandbox(*_args, **_kwargs):
            ran["n"] += 1
            return {"ok": True, "stdout": "4\n", "stderr": ""}

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                message = type("M", (), {"content": '{"language":"python","code":"print(2+2)"}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = start_run(chat_id="budget-sandbox")
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.coding_agent.get_llm_client", return_value=Mod()),
                patch("tools.code_exec.run_sandboxed_code", side_effect=sandbox),
            ):
                (root / "parked").mkdir()
                reply, _tool = run_coding_agent(
                    "plot 2+2",
                    api_key="k",
                    workspace_root="",
                    run_id=rec["run_id"],
                )
                due = take_due_parked(10**12)
        self.assertEqual(ran["n"], 0)
        self.assertIn("token budget", reply.lower())
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])

    def test_agent_plan_parks_before_the_next_specialist(self):
        import asyncio

        from agents.router import _run_agent_plan_node
        from agents.run_control import add_tokens, start_run
        from tools.product_asks import take_due_parked

        called = {"n": 0}

        def shell(*_args, **_kwargs):
            called["n"] += 1
            return "listed", {}

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = start_run(chat_id="plan-budget")
            add_tokens(rec["run_id"], 10**9, 0)
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.shell_agent.run_shell_agent", side_effect=shell),
            ):
                (root / "parked").mkdir()
                result = asyncio_run(
                    _run_agent_plan_node(
                        {
                            "supervisor_decision": {
                                "agents": [{"agent": "shell", "goal": "list the files"}]
                            },
                            "api_key": "k",
                            "provider": "openai",
                            "run_id": rec["run_id"],
                            "chat_id": "plan-budget",
                        }
                    )
                )
                due = take_due_parked(10**12)
        self.assertEqual(called["n"], 0)
        self.assertIn("token budget", (result.get("reply") or "").lower())
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])

    def test_scheduled_reply_parks_when_it_crosses_the_budget(self):
        from tools.product_asks import take_due_parked
        from tools.session_loops import _fire

        logged: list[tuple[str, str]] = []

        class Client:
            def chat(self, key, prompt, *_args):
                return "the night was quiet"

        def record(role, content, chat_id=None):
            logged.append((role, content or ""))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.models.get_llm_client", return_value=Client()),
                patch("config.get_llm_api_key", return_value="key"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("memory.chat_log.append_chat_log", side_effect=record),
                patch("tools.session_loops.in_quiet_hours", return_value=False),
            ):
                (root / "parked").mkdir()
                _fire({"prompt": "check the deploy", "chat_id": "loop-budget", "interval_sec": 60})
                due = take_due_parked(10**12)
        assistant = [text for role, text in logged if role == "assistant"]
        self.assertTrue(assistant)
        self.assertIn("token budget", assistant[-1].lower())
        self.assertNotIn("the night was quiet", assistant[-1])
        self.assertTrue(due)
        self.assertEqual(due[0]["reason"], "token budget")

    def test_finance_plan_parks_before_it_fetches(self):
        from agents.finance_agent import run_finance_agent
        from agents.run_control import start_run
        from tools.product_asks import take_due_parked

        fetched = {"n": 0}

        def fetch(*_args, **_kwargs):
            fetched["n"] += 1
            return {"tickers": []}

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                message = type("M", (), {"content": '{"tickers":["AAPL"]}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rec = start_run(chat_id="budget-finance")
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.finance_agent.get_llm_client", return_value=Mod()),
                patch("agents.finance_agent.fetch_finance_bundle", side_effect=fetch),
            ):
                (root / "parked").mkdir()
                reply, _tool = run_finance_agent("how is AAPL doing", api_key="k", run_id=rec["run_id"])
                due = take_due_parked(10**12)
        self.assertEqual(fetched["n"], 0)
        self.assertIn("token budget", reply.lower())
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])

    def test_finance_cancel_stops_before_the_analysis_call(self):
        from agents.finance_agent import run_finance_agent
        from agents.run_control import start_run

        created = {"n": 0}
        fetched = {"n": 0}
        stops = {"n": 0}

        def fetch(*_args, **_kwargs):
            fetched["n"] += 1
            return {"tickers": [{"symbol": "AAPL"}]}

        def stop(_run_id):
            stops["n"] += 1
            if stops["n"] >= 4:
                return "Stopped."
            return None

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                created["n"] += 1
                message = type("M", (), {"content": '{"tickers":["AAPL"]}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        rec = start_run(chat_id="finance-cancel")
        with (
            patch("agents.finance_agent.get_llm_client", return_value=Mod()),
            patch("agents.finance_agent.fetch_finance_bundle", side_effect=fetch),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("agents.run_control.estimate_tokens", return_value=1),
        ):
            reply, tool = run_finance_agent("how is AAPL doing", api_key="k", run_id=rec["run_id"])
        self.assertEqual(created["n"], 1)
        self.assertEqual(fetched["n"], 1)
        self.assertEqual(reply, "Stopped.")
        self.assertEqual(tool, {})

    def test_google_summary_does_not_run_after_stop(self):
        from agents.google_workspace_agent import run_google_workspace_agent
        from agents.run_control import start_run

        created = {"n": 0}
        stopped = {"on": False}

        def stop(_run_id):
            return "Stopped." if stopped["on"] else None

        def run_op(_token, _op, _args):
            stopped["on"] = True
            return {"ok": True, "events": []}

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                created["n"] += 1
                message = type("M", (), {"content": '{"operations":[{"op":"calendar_list"}],"plan_summary":"list"}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        rec = start_run(chat_id="google-cancel")
        with (
            patch("agents.google_workspace_agent.get_llm_client", return_value=Mod()),
            patch("agents.google_workspace_agent.get_valid_access_token_for_session", return_value=("tok", "")),
            patch("agents.google_workspace_agent.run_google_op", side_effect=run_op),
            patch("agents.google_workspace_agent.with_decisions", side_effect=lambda text: text),
            patch("agents.hitl.maybe_gate_google", side_effect=lambda op, args, **kwargs: kwargs["execute"]()),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("agents.run_control.estimate_tokens", return_value=1),
        ):
            reply, tool = run_google_workspace_agent("list my calendars", "sid", api_key="k", run_id=rec["run_id"])
        self.assertEqual(created["n"], 1)
        self.assertEqual(reply, "Stopped.")
        self.assertEqual(tool.get("result"), "Stopped.")

    def test_coding_sandbox_does_not_retry_after_stop(self):
        from agents.coding_agent import run_coding_agent
        from agents.run_control import start_run

        created = {"n": 0}
        sandboxes = {"n": 0}
        stopped = {"on": False}

        def stop(_run_id):
            return "Stopped." if stopped["on"] else None

        def sandboxed(*_args, **_kwargs):
            sandboxes["n"] += 1
            stopped["on"] = True
            return {"ok": False, "error": "boom", "stdout": "", "stderr": "", "traceback": ""}

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                created["n"] += 1
                message = type("M", (), {"content": '{"language":"python","code":"print(1)"}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        rec = start_run(chat_id="coding-cancel")
        with (
            patch("agents.coding_agent.get_llm_client", return_value=Mod()),
            patch("agents.coding_agent._use_swe_loop", return_value=False),
            patch("tools.code_exec.run_sandboxed_code", side_effect=sandboxed),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("agents.run_control.estimate_tokens", return_value=1),
        ):
            reply, tool = run_coding_agent("plot a histogram of 1 2 3", api_key="k", run_id=rec["run_id"])
        self.assertEqual(created["n"], 1)
        self.assertEqual(sandboxes["n"], 1)
        self.assertEqual(reply, "Stopped.")
        self.assertEqual(tool, {})

    def test_a_stopped_loop_does_not_run_workspace_tests(self):
        from tools.session_loops import _fire

        calls = {"stop": 0, "tests": 0}

        def stop(_run_id):
            calls["stop"] += 1
            return "Stopped." if calls["stop"] >= 3 else None

        def tests(*_args, **_kwargs):
            calls["tests"] += 1
            raise AssertionError("workspace tests started after stop")

        class Client:
            def chat(self, *_args, **_kwargs):
                return "the build is green"

        with (
            patch("tools.session_loops.in_quiet_hours", return_value=False),
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("config.get_llm_api_key", return_value="key"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("agents.run_control.estimate_tokens", return_value=1),
            patch("memory.chat_log.append_chat_log"),
            patch("tools.diagnostics.run_python_tests", side_effect=tests),
            patch("config.get_workspace_root", return_value="D:/workspace"),
        ):
            _fire({"prompt": "run pytest and report", "chat_id": "loop-stop", "interval_sec": 60})
        self.assertEqual(calls["tests"], 0)
        self.assertGreaterEqual(calls["stop"], 3)

    def test_desktop_vision_does_not_start_after_stop(self):
        from agents.computer_use.loop import run_computer_use_loop

        calls = {"stop": 0, "vision": 0}

        def stop(_run_id):
            calls["stop"] += 1
            return "Stopped." if calls["stop"] >= 4 else None

        def vision(*_args, **_kwargs):
            calls["vision"] += 1
            raise AssertionError("vision started after stop")

        class Shot:
            width = 10
            height = 10

            def to_mouse(self, x, y):
                return int(x), int(y)

        with (
            patch("agents.planning.get_plan", return_value=["look"]),
            patch("agents.computer_use.loop.capture_screen", return_value=Shot()),
            patch("agents.computer_use.loop.vision_from_shot", return_value=(b"png", 10, 10, 1, 1, "h")),
            patch("agents.computer_use.loop.ask_desktop_action", side_effect=vision),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("agents.run_control.estimate_tokens", return_value=1),
        ):
            text = run_computer_use_loop("look at the screen", api_key="k", run_id="desktop-stop", max_steps=2)
        self.assertEqual(calls["vision"], 0)
        self.assertIn("Stopped.", text)

    def test_desktop_vision_does_not_follow_a_stopped_live_game(self):
        from agents.computer_use.loop import run_computer_use_loop

        started = {"live": False}

        def live(*_args, **_kwargs):
            started["live"] = True
            return None

        def stop(_run_id):
            return "Stopped." if started["live"] else None

        class Shot:
            width = 10
            height = 10

            def to_mouse(self, x, y):
                return int(x), int(y)

        with (
            patch("agents.planning.get_plan", return_value=["play"]),
            patch("agents.computer_use.loop.capture_screen", return_value=Shot()),
            patch("agents.computer_use.loop.vision_from_shot", return_value=(b"png", 10, 10, 1, 1, "h")),
            patch("agents.computer_use.loop.maybe_live_game_action", side_effect=live),
            patch("agents.computer_use.loop.ask_desktop_action", side_effect=AssertionError("vision after stop")),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("agents.run_control.estimate_tokens", return_value=1),
        ):
            text = run_computer_use_loop(
                "play a game on chess.com",
                api_key="k",
                run_id="desktop-live-stop",
                max_steps=1,
            )
        self.assertTrue(started["live"])
        self.assertIn("Stopped.", text)

    def test_shell_agent_stops_before_the_command(self):
        from agents.shell_agent import run_shell_agent

        calls = {"llm": 0, "command": 0}

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                calls["llm"] += 1
                message = type("M", (), {"content": '{"done": false, "thought": "list", "command": "Get-ChildItem"}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        def stop(_run_id):
            return "Stopped by user." if calls["llm"] else None

        def command(*_args, **_kwargs):
            calls["command"] += 1
            raise AssertionError("command ran after stop")

        with (
            patch("agents.shell_agent.get_llm_client", return_value=Mod()),
            patch("agents.shell_agent.is_shell_enabled", return_value=True),
            patch("agents.execution_policy.assert_allowed", return_value=None),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("agents.shell_agent.run_shell_command", side_effect=command),
            patch("tools.shell_runner.run_shell_command", side_effect=command),
        ):
            reply, _tool = run_shell_agent("list the files", api_key="k", run_id="shell-before-command")
        self.assertEqual(calls["llm"], 1)
        self.assertEqual(calls["command"], 0)
        self.assertIn("Stopped by user.", reply)

    def test_a_stopped_shell_command_does_not_spawn(self):
        from tools.shell_runner import run_shell_command

        with patch("tools.shell_runner.is_shell_enabled", return_value=True), patch(
            "agents.run_control.stop_reason", return_value="Stopped by user."
        ), patch("tools.code_exec.spawn_limited", side_effect=AssertionError("shell spawned after stop")):
            result = run_shell_command("echo hi", run_id="shell-stop")
        self.assertFalse(result.get("ok"))
        self.assertIn("Stopped by user.", result.get("error") or "")

    def test_shell_loop_parks_when_the_model_call_crosses_the_budget(self):
        from agents.run_control import capture_execution_pin, start_run
        from agents.shell_agent import run_shell_agent
        from tools.product_asks import take_due_parked

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                message = type("M", (), {"content": '{"done": true, "thought": "ok", "command": ""}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Pin Agent at start_run — patching get_run_mode after capture is too late on CI Ask default.
            rec = start_run(chat_id="budget-shell", pin=capture_execution_pin(run_mode="agent"))
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.shell_agent.get_llm_client", return_value=Mod()),
                patch("agents.shell_agent.is_shell_enabled", return_value=True),
                patch("config.get_run_mode", return_value="agent"),
            ):
                (root / "parked").mkdir()
                reply, _tool = run_shell_agent("list the files", api_key="k", run_id=rec["run_id"])
                due = take_due_parked(10**12)
        self.assertIn("token budget", reply.lower())
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])
        self.assertEqual(due[0]["reason"], "token budget")

    def test_swe_loop_parks_when_the_model_call_crosses_the_budget(self):
        from agents.run_control import start_run
        from agents.swe_loop import run_swe_loop
        from tools.product_asks import take_due_parked

        calls = {"n": 0}

        def llm(*_args, **_kwargs):
            calls["n"] += 1
            return json.dumps({"tool": "finish", "args": {"summary": "done"}})

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            rec = start_run(chat_id="budget-swe")
            with (
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.run_control.estimate_tokens", return_value=10**9),
                patch("agents.swe_loop._llm_json", side_effect=llm),
            ):
                (root / "parked").mkdir()
                reply, meta = run_swe_loop("change a", str(root), api_key="k", control_run_id=rec["run_id"])
                due = take_due_parked(10**12)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(meta.get("result"), "cancelled")
        self.assertIn("token budget", reply.lower())
        self.assertTrue(due)
        self.assertIn("Resume the task", due[0]["prompt"])
        self.assertEqual(due[0]["reason"], "token budget")

    def test_grep_skips_a_huge_file(self):
        from tools.file_grep import grep_files

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "big.txt").write_text("NEEDLE\n" + ("x" * 120_000), encoding="utf-8")
            (root / "small.txt").write_text("NEEDLE\n", encoding="utf-8")
            found = grep_files(root, "NEEDLE", max_results=20)
        paths = [Path(str(m.get("path") or "")).name for m in found.get("matches") or []]
        self.assertIn("small.txt", paths)
        self.assertNotIn("big.txt", paths)

    def test_limited_read_does_not_load_the_tail_of_a_huge_file(self):
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "big.txt").write_bytes(b"a\n" * 60_000 + b"TAILMARKER\n")
            ws = OverlayWorkspace(str(root))
            refused = ws.read("big.txt")
            window = ws.read("big.txt", offset=1, limit=2)
        self.assertFalse(refused.get("ok"))
        self.assertTrue(window.get("ok"), window)
        self.assertNotIn("TAILMARKER", window.get("content") or "")
        self.assertIn("1|a", window.get("content") or "")
        self.assertTrue(window.get("truncated"))

    def test_read_file_refuses_a_huge_line(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "big.py").write_text("x = '" + ("a" * 30_000) + "'\n", encoding="utf-8")
            result = dispatch(OverlayWorkspace(str(root)), "read_file", {"path": "big.py"}, run_id="r", plan=[])
        self.assertFalse(result.get("ok"))
        self.assertNotIn("aaaa", result.get("content") or "")
        self.assertEqual(result.get("file"), "big.py")

    def test_run_script_refuses_a_huge_file(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "big.py").write_text("x = '" + ("a" * 100_000) + "'\n", encoding="utf-8")
            with patch("harness.store.active_root", return_value=root):
                found = dispatch(OverlayWorkspace(str(root)), "run_script", {"name": "big.py"}, run_id="r", plan=[])
        self.assertFalse(found.get("ok"))
        self.assertEqual(found.get("file"), "big.py")
        self.assertIn("100000", found.get("error") or "")
        self.assertNotIn("aaaa", found.get("error") or "")

    def test_goto_definition_refuses_a_huge_file(self):
        from tools.lsp_client import goto_definition

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "big.py").write_text("x = '" + ("a" * 1_000_000) + "'\n", encoding="utf-8")
            found = goto_definition(root, "big.py", 1, 1)
        self.assertFalse(found.get("ok"))
        self.assertEqual(found.get("file"), "big.py")
        self.assertIn("1000000", found.get("error") or "")  # QA-62 raised the cap
        self.assertNotIn("aaaa", found.get("error") or "")

    def test_goto_definition_in_an_extra_repo(self):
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
            (other / "lib.py").write_text("def greet():\n    return 1\n\nx = greet()\n", encoding="utf-8")
            result = dispatch(
                OverlayWorkspace(str(primary)),
                "goto_definition",
                {"path": "other:lib.py", "line": 4, "col": 5},
                run_id="r",
                plan=[],
            )
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("name"), "greet")
        self.assertEqual(result.get("line"), 1)
        self.assertEqual(result.get("file"), "other:lib.py")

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

    def test_fact_diff_previews_a_change_without_reverting(self):
        import json

        from memory.facts import preview_fact_diff
        from tools.slash_runtime import run_slash

        snap = [{"id": "1", "text": "use FastAPI", "key": ""}]
        current = [
            {"id": "1", "text": "use Flask", "key": ""},
            {"id": "2", "text": "pytest", "key": ""},
        ]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory-revisions.jsonl"
            path.write_text(json.dumps({"before": snap}) + "\n", encoding="utf-8")
            with (
                patch("memory.facts._revision_path", return_value=path),
                patch("memory.facts.list_facts", return_value=current),
            ):
                first = preview_fact_diff()
                second = preview_fact_diff()
                shown = run_slash("facts", "diff", chat_id="c1")
            self.assertEqual(path.read_text(encoding="utf-8").count("use FastAPI"), 1)
        self.assertEqual(first.get("diff"), second.get("diff"))
        ops = {(row.get("op"), row.get("text")) for row in first.get("diff") or []}
        self.assertIn(("change", "use Flask"), ops)
        self.assertIn(("add", "pytest"), ops)
        self.assertIn("use FastAPI", shown.get("markdown") or "")

    def test_fact_preview_uses_the_last_revision_only(self):
        import json

        from memory.facts import preview_fact_diff, revert_last_facts

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory-revisions.jsonl"
            older = json.dumps({"before": [{"id": "0", "text": "OLD-PREFIX", "key": ""}]}) + "\n"
            latest = json.dumps({"before": [{"id": "9", "text": "LATEST", "key": ""}]}) + "\n"
            path.write_text(older * 40 + latest, encoding="utf-8")
            reads = {"n": 0}
            original = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self == path:
                    reads["n"] += 1
                return original(self, *args, **kwargs)

            with (
                patch("memory.facts._revision_path", return_value=path),
                patch("memory.facts.list_facts", return_value=[]),
                patch.object(Path, "read_text", wrapped),
            ):
                out = preview_fact_diff()
            self.assertEqual(reads["n"], 0)
            texts = [row.get("text") for row in out.get("diff") or []]
            self.assertIn("LATEST", texts)
            self.assertNotIn("OLD-PREFIX", texts)
            with (
                patch("memory.facts._revision_path", return_value=path),
                patch("memory.facts.list_facts", return_value=[]),
                patch("memory.facts._store", return_value=type("S", (), {"delete": lambda *a, **k: True, "add_fact": lambda *a, **k: {}})()),
            ):
                revert_last_facts()
            kept = path.read_text(encoding="utf-8")
            self.assertIn("OLD-PREFIX", kept)
            self.assertNotIn("LATEST", kept)

    def test_revert_restores_a_changed_fact(self):
        import json

        from memory.facts import revert_last_facts

        class Store:
            def __init__(self):
                self.deleted: list[str] = []
                self.added: list[tuple[str, str]] = []

            def delete(self, fid):
                self.deleted.append(fid)
                return True

            def add_fact(self, text, key="", source="revert"):
                self.added.append((text, key))
                return {"id": "1", "text": text}

        store = Store()
        snap = [{"id": "1", "text": "use FastAPI", "key": "stack"}]
        current = [{"id": "1", "text": "use Flask", "key": "stack"}]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory-revisions.jsonl"
            path.write_text(json.dumps({"before": snap}) + "\n", encoding="utf-8")
            with (
                patch("memory.facts._revision_path", return_value=path),
                patch("memory.facts.list_facts", return_value=current),
                patch("memory.facts._store", return_value=store),
            ):
                result = revert_last_facts()
        self.assertTrue(result.get("ok"))
        self.assertEqual(store.deleted, ["1"])
        self.assertEqual(store.added, [("use FastAPI", "stack")])
        self.assertTrue(any(row.get("op") == "change" and row.get("before") == "use FastAPI" for row in result.get("diff") or []))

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
        self.assertEqual(due[0]["reason"], "issue")

    def test_issue_queue_wakes_as_the_next_issue(self):
        from tools.session_loops import _fire

        seen: dict = {}

        class Client:
            def chat(self, key, prompt, *_args):
                seen["prompt"] = prompt
                seen["system"] = _args[-1]
                return "fixed login"

        with (
            patch("tools.session_loops.in_quiet_hours", return_value=False),
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("config.get_llm_api_key", return_value="key"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.run_control.start_run", return_value={"run_id": "r1"}),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.finish_run"),
            patch("memory.chat_log.append_chat_log"),
        ):
            _fire({"prompt": "Fix: fix login", "chat_id": "c1", "reason": "issue", "interval_sec": 0})
        self.assertEqual(seen["prompt"], "Fix: fix login")
        self.assertIn("next issue", seen["system"].lower())
        self.assertNotIn("token window", seen["system"].lower())

    def test_finishing_one_issue_queues_the_next(self):
        from tools.product_asks import finish_started_issue, list_issue_queue, take_due_parked
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            queue_path = Path(td) / "issue-queue.json"
            with (
                patch("tools.product_asks._queue_path", return_value=queue_path),
                patch("tools.product_asks._park_dir", return_value=Path(td)),
            ):
                run_slash("queue", "fix login | fix logout", chat_id="c1")
                run_slash("queue", "next", chat_id="c1")
                finished = finish_started_issue("Fix: fix login", "c1")
                items = list_issue_queue()
                due = take_due_parked(10**12)
        self.assertTrue(finished.get("ok"))
        self.assertEqual([item["status"] for item in items], ["done", "started"])
        prompts = [item.get("prompt") for item in due]
        self.assertIn("Fix: fix login", prompts)
        self.assertIn("Fix: fix logout", prompts)

    def test_ask_mode_blocks_writes_and_is_a_slash_command(self):
        from agents.execution_policy import assert_allowed, plan_mode_system_note
        from tools.slash_runtime import run_slash

        with patch("agents.execution_policy.get_run_mode", return_value="ask"):
            self.assertIsNotNone(assert_allowed("workspace_write"))
            self.assertIsNone(assert_allowed("read"))
            self.assertIn("ASK", plan_mode_system_note())
        with patch("config.set_run_mode", return_value="ask") as setter:
            out = run_slash("ask", "", chat_id="c1")
        setter.assert_called_once_with("ask")
        self.assertEqual(out.get("set_mode"), "ask")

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
                patch("memory.chat_log._encryption_flag_path", return_value=chats / "chat-encryption.txt"),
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

    def test_encryption_flag_is_fsynced_before_chat_bodies(self):
        import memory.chat_log as chat_log

        with tempfile.TemporaryDirectory() as td:
            chats = Path(td)
            flag = chats / "chat-encryption.txt"
            seen: list[str] = []
            real = chat_log._fsync_handle

            def spy(handle):
                seen.append(str(getattr(handle, "name", "")))
                return real(handle)

            with (
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("memory.chat_log._encryption_flag_path", return_value=flag),
                patch("memory.chat_log._fsync_handle", side_effect=spy),
            ):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
                chat_log.append_chat_log("user", "secret plan", "encflag")
                seen.clear()
                chat_log.set_chat_encryption(True)
                self.assertEqual(flag.read_text(encoding="utf-8"), "1\n")
                flag_at = next(i for i, name in enumerate(seen) if "chat-encryption" in name)
                body_at = next(i for i, name in enumerate(seen) if "encflag" in name)
                self.assertLess(flag_at, body_at)
        os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)

    def test_encryption_stays_on_after_the_environment_is_cleared(self):
        import memory.chat_log as chat_log

        with tempfile.TemporaryDirectory() as td:
            chats = Path(td)
            flag = chats / "chat-encryption.txt"
            with (
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("memory.chat_log._encryption_flag_path", return_value=flag),
            ):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
                chat_log.append_chat_log("user", "secret plan", "enc3")
                chat_log.set_chat_encryption(True)
                os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
                self.assertTrue(chat_log._chats_encrypted())
                chat_log.append_chat_log("assistant", "still sealed", "enc3")
                sealed = (chats / "enc3.json").read_text(encoding="utf-8")
                loaded = chat_log._load(chats / "enc3.json")
        self.assertNotIn("still sealed", sealed)
        self.assertNotIn("secret plan", sealed)
        self.assertEqual(loaded["messages"][-1]["content"], "still sealed")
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
        from tools.product_asks import is_webhook_wake_path

        self.assertTrue(is_webhook_wake_path(f"/automation/webhooks/{token}", "POST"))
        self.assertFalse(is_webhook_wake_path("/automation/webhooks", "POST"))
        self.assertFalse(is_webhook_wake_path(f"/automation/webhooks/{token}", "GET"))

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

    def test_plan_name_command_sets_the_repo_file(self):
        from tools.product_asks import plan_file_name
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            with patch("config.get_workspace_root", return_value=td):
                bad = run_slash("plan", "name ../secret.txt", chat_id="c1")
                good = run_slash("plan", "name ROADMAP.md", chat_id="c1")
            self.assertFalse(bad.get("ok"))
            self.assertEqual(plan_file_name(td), "ROADMAP.md")
        self.assertIn("ROADMAP.md", good.get("markdown") or "")

    def test_plan_show_stops_before_the_tail(self):
        from tools import slash_runtime

        with tempfile.TemporaryDirectory() as td:
            plan = Path(td) / "PLAN.md"
            plan.write_text("KEEP\n" + ("A" * 200) + "SECRET-TAIL", encoding="utf-8")
            with patch("config.get_workspace_root", return_value=td), patch.object(slash_runtime, "_PLAN_SHOW_MAX", 40):
                shown = slash_runtime.run_slash("plan", "show", chat_id="c1")
        text = shown.get("markdown") or ""
        self.assertIn("KEEP", text)
        self.assertIn("[truncated]", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertLess(len(text), 80)

    def test_artifact_read_stops_before_the_tail(self):
        from tools.artifact_store import read_artifact, write_artifact

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.artifact_store.data_root", return_value=Path(td)):
                saved = write_artifact("notes.md", "KEEP\n" + ("A" * 200) + "SECRET-TAIL", run_id="run1")
                self.assertTrue(saved.get("ok"), saved)
                shown = read_artifact("notes.md", run_id="run1", max_chars=40)
        self.assertTrue(shown.get("ok"), shown)
        self.assertTrue(shown.get("truncated"))
        self.assertIn("KEEP", shown.get("content") or "")
        self.assertNotIn("SECRET-TAIL", shown.get("content") or "")
        self.assertLessEqual(len(shown.get("content") or ""), 40)

    def test_status_command_sets_the_live_pane(self):
        from agents.run_control import get_run, set_current_ids, start_run
        from tools.slash_runtime import run_slash

        rec = start_run(chat_id="c1")
        set_current_ids(run_id=rec["run_id"], chat_id="c1")
        out = run_slash("status", "tests running", chat_id="c1")
        self.assertIn("tests running", out.get("markdown") or "")
        self.assertEqual(get_run(rec["run_id"]).get("live_status"), "tests running")

    def test_undo_prompt_returns_the_text_for_the_composer(self):
        from tools.slash_runtime import run_slash

        with patch(
            "memory.chat_log.undo_to_prompt",
            return_value={"ok": True, "prompt": "rename the greeting", "restored": ["a.txt"]},
        ):
            out = run_slash("undo", "prompt apply", chat_id="c1")
        self.assertEqual(out.get("restore_prompt"), "rename the greeting")
        self.assertIn("a.txt", out.get("markdown") or "")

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

    def test_fan_opens_one_pane_per_worktree(self):
        from agents.run_control import get_run, set_current_ids, start_run
        from tools.slash_runtime import run_slash

        rec = start_run(chat_id="c1")
        set_current_ids(run_id=rec["run_id"], chat_id="c1")
        with (
            patch("config.get_workspace_root", return_value="D:/work"),
            patch("tools.remaining.fan_git_worktrees", return_value=["D:/work-wt-0", "D:/work-wt-1"]),
        ):
            out = run_slash("fan", "2", chat_id="c1")
        children = get_run(rec["run_id"]).get("children") or []
        running = [child for child in children if child.get("status") == "running"]
        self.assertEqual([child.get("agent") for child in running], ["work-wt-0", "work-wt-1"])
        self.assertEqual([child.get("line") for child in running], ["D:/work-wt-0", "D:/work-wt-1"])
        self.assertIn("own pane", out.get("markdown") or "")

    def test_fan_puts_the_task_in_each_worktree_and_runs_there(self):
        from tools.product_asks import take_due_parked
        from tools.session_loops import _fire
        from tools.slash_runtime import run_slash

        seen: dict = {}

        def fake_loop(goal, workspace_root, **kwargs):
            seen["goal"] = goal
            seen["root"] = workspace_root
            seen["apply"] = kwargs.get("apply_writes")
            seen["run"] = kwargs.get("control_run_id")
            return "edited the copy", {}

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            trees = [root / "wt-0", root / "wt-1"]
            for tree in trees:
                tree.mkdir()
            with (
                patch("config.get_workspace_root", return_value=str(root)),
                patch("tools.remaining.fan_git_worktrees", return_value=[str(tree) for tree in trees]),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
                patch("agents.swe_loop.run_swe_loop", side_effect=fake_loop),
                patch("memory.chat_log.append_chat_log"),
                patch("tools.session_loops.in_quiet_hours", return_value=False),
                patch("agents.run_control.start_run", return_value={"run_id": "r1"}),
                patch("agents.run_control.stop_reason", return_value=None),
                patch("agents.run_control.finish_run"),
            ):
                (root / "parked").mkdir()
                out = run_slash("fan", "2 fix the parser", chat_id="fan-chat")
                due = take_due_parked(10**12)
                _fire(due[0])
            self.assertIn("fix the parser", (trees[0] / "FAN.md").read_text(encoding="utf-8"))
            self.assertIn("fix the parser", (trees[1] / "FAN.md").read_text(encoding="utf-8"))
        self.assertIn("fix the parser", out.get("markdown") or "")
        self.assertEqual(len(due), 2)
        self.assertEqual(seen["goal"], "fix the parser")
        self.assertEqual(seen["root"], due[0]["prompt"].split("Task:", 1)[0].split(":", 1)[1].strip())
        self.assertTrue(seen["apply"])
        self.assertEqual(seen["run"], "r1")

    def test_fan_run_shows_the_task_on_its_pane(self):
        from agents.run_control import list_active
        from tools.remaining import fan_prompt
        from tools.session_loops import _fire

        seen: dict = {}

        def fake_loop(goal, workspace_root, **kwargs):
            runs = list_active("fan-pane")
            seen["lines"] = [child.get("line") for run in runs for child in (run.get("children") or [])]
            seen["live"] = [run.get("live_status") for run in runs]
            return "edited the copy", {}

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("agents.swe_loop.run_swe_loop", side_effect=fake_loop),
                patch("memory.chat_log.append_chat_log"),
                patch("tools.session_loops.in_quiet_hours", return_value=False),
            ):
                _fire(
                    {
                        "prompt": fan_prompt(str(Path(td)), "fix the parser"),
                        "chat_id": "fan-pane",
                        "reason": "fan",
                        "interval_sec": 0,
                    }
                )
        self.assertTrue(any("fix the parser" in (line or "") for line in seen.get("lines") or []))
        self.assertTrue(any("fix the parser" in (line or "") for line in seen.get("live") or []))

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

    def test_hook_command_asks_and_rewrites(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            with patch("config.get_workspace_root", return_value=td):
                asked = run_slash("hook", "write_file ask Confirm the write", chat_id="c1")
                run_slash("hook", "write_file set reason=reviewed", chat_id="c1")
            blocked = dispatch(
                OverlayWorkspace(td),
                "write_file",
                {"path": "a.py", "content": "x = 1\n"},
                run_id="r",
                plan=[],
            )
            self.assertIn("Hook added", asked.get("markdown") or "")
            self.assertTrue(blocked.get("ask"))
            self.assertEqual((blocked.get("args") or {}).get("reason"), "reviewed")
            self.assertIn("Confirm the write", blocked.get("error") or "")
            self.assertTrue((Path(td) / ".prometheus" / "hook-pending.json").is_file())
            approved = run_slash("hook", "approve", chat_id="c1", workspace_root=td)
            self.assertIn("rewritten arguments", approved.get("markdown") or "")
            self.assertFalse((Path(td) / ".prometheus" / "hook-pending.json").exists())
            overlay = OverlayWorkspace(td)
            again = dispatch(
                overlay,
                "write_file",
                {"path": "a.py", "content": "x = 1\n"},
                run_id="r",
                plan=[],
                skip_hook_ask=True,
            )
            self.assertTrue(again.get("ok"))
            self.assertIn("x = 1", overlay.raw_text("a.py"))

    def test_usage_includes_cost_for_the_last_task(self):
        from tools.slash_runtime import run_slash

        with patch(
            "observability.trace.list_traces",
            return_value=[
                {
                    "route": "chat",
                    "token_input": 1_000_000,
                    "token_output": 0,
                    "duration_sec": 1,
                    "success": True,
                }
            ],
        ):
            out = run_slash("usage", "", chat_id="c1")
        # F18: unlabeled usage prices at openai default ($2.50/M in), not legacy $0.50.
        self.assertIn("Estimated cost: $2.5000", out.get("markdown") or "")
        self.assertIn("Cost per finished task: $2.5000", out.get("markdown") or "")
        self.assertIn("cost=$2.5000", out.get("markdown") or "")

    def test_workspace_change_parks_on_the_current_chat(self):
        from tools.session_loops import push_workspace_events
        from tools.product_asks import take_due_parked

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            with (
                patch("agents.run_control.current_chat_id", return_value="live-chat"),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
            ):
                (root / "parked").mkdir()
                push_workspace_events(str(root))
                (root / "a.py").write_text("print(2)\n", encoding="utf-8")
                push_workspace_events(str(root))
                due = take_due_parked(10**12)
        self.assertTrue(due)
        self.assertEqual(due[0]["chat_id"], "live-chat")
        self.assertIn("Workspace changed: a.py", due[0]["prompt"])

    def test_a_blank_or_broken_routine_clock_is_not_due(self):
        from datetime import datetime, timedelta, timezone

        from custom_agents.scheduler import _due

        now = datetime(2026, 10, 24, 23, 0, tzinfo=timezone.utc)
        self.assertFalse(_due({"enabled": True, "next_run_at": ""}, now))
        self.assertFalse(_due({"enabled": True, "next_run_at": "not-a-time"}, now))
        self.assertFalse(
            _due({"enabled": True, "next_run_at": (now + timedelta(hours=2)).isoformat()}, now)
        )
        self.assertTrue(
            _due({"enabled": True, "next_run_at": (now - timedelta(minutes=5)).isoformat()}, now)
        )
        self.assertFalse(_due({"enabled": False, "next_run_at": ""}, now))

    def test_scheduler_tick_drains_parked_prompts_and_loops(self):
        import asyncio

        from custom_agents import scheduler

        with (
            patch("custom_agents.store.list_agents", return_value=[]),
            patch("tools.session_loops.run_due_loops_sync", return_value=1) as drained,
        ):
            asyncio_run(scheduler.tick())
        drained.assert_called_once()

    def test_workspace_daemon_uses_the_open_chat_when_no_run_is_active(self):
        from tools.product_asks import take_due_parked
        from tools.session_loops import push_workspace_events

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            with (
                patch("agents.run_control.current_chat_id", return_value=""),
                patch("memory.chat_log.get_current_chat_id", return_value="saved-chat"),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
            ):
                (root / "parked").mkdir()
                push_workspace_events(str(root))
                (root / "a.py").write_text("print(2)\n", encoding="utf-8")
                push_workspace_events(str(root))
                due = take_due_parked(10**12)
        self.assertTrue(due)
        self.assertEqual(due[0]["chat_id"], "saved-chat")

    def test_architect_proposal_is_consumed_once(self):
        from tools.remaining import take_architect_proposal

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dest = root / ".prometheus"
            dest.mkdir()
            (dest / "architect-proposal.md").write_text("# Architect proposal\n\nadd a login\n", encoding="utf-8")
            first = take_architect_proposal(root)
            second = take_architect_proposal(root)
            self.assertIn("add a login", first)
            self.assertEqual(second, "")
            self.assertFalse((root / ".prometheus" / "architect-proposal.md").exists())
            self.assertTrue((root / ".prometheus" / "architect-proposal.applied.md").exists())

    def test_a_large_architect_proposal_is_not_loaded(self):
        from tools.remaining import take_architect_proposal

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "architect-proposal.md" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dest = root / ".prometheus"
            dest.mkdir()
            (dest / "architect-proposal.md").write_text(
                "# Architect proposal\nKEEP\n" + ("A" * 80) + "SECRET-TAIL\n",
                encoding="utf-8",
            )
            with patch("tools.remaining._PROPOSAL_MAX", 40), patch.object(Path, "open", wrapped):
                text = take_architect_proposal(root)
            self.assertEqual(text, "")
            self.assertEqual(reads, [])
            self.assertNotIn("SECRET-TAIL", text)
            self.assertFalse((dest / "architect-proposal.md").exists())
            self.assertTrue((dest / "architect-proposal.applied.md").exists())

    def test_editor_stays_paused_until_the_user_releases_it(self):
        from tools.remaining import take_editor_pass
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dest = root / ".prometheus"
            dest.mkdir()
            (dest / "architect-proposal.md").write_text("# Architect proposal\n\nadd a login\n", encoding="utf-8")
            self.assertEqual(take_editor_pass(root), {})
            self.assertTrue((dest / "architect-proposal.md").is_file())
            with (
                patch("config.get_editor_model", return_value=""),
                patch("config.set_run_mode", return_value="agent"),
            ):
                blocked = run_slash("editor", "", chat_id="c1", workspace_root=td)
            self.assertFalse(blocked.get("ok"))
            self.assertTrue((dest / "architect-proposal.md").is_file())
            self.assertFalse((dest / "editor-armed").exists())
            with (
                patch("config.get_editor_model", return_value="editor-model"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("agents.models.get_llm_client", return_value=type("M", (), {"CHAT_MODEL": "architect-model"})()),
                patch("config.set_run_mode", return_value="agent") as setter,
            ):
                released = run_slash("editor", "", chat_id="c1", workspace_root=td)
            self.assertTrue(released.get("ok"))
            self.assertEqual(released.get("set_mode"), "agent")
            setter.assert_called_once_with("agent")
            passed = take_editor_pass(root)
            self.assertEqual(passed.get("model"), "editor-model")
            self.assertIn("add a login", passed.get("text") or "")
            self.assertEqual(take_editor_pass(root), {})
            self.assertFalse((dest / "architect-proposal.md").exists())

    def test_a_huge_editor_pass_is_not_loaded(self):
        from tools.remaining import arm_editor_pass, take_editor_pass

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "editor-armed" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dest = root / ".prometheus"
            dest.mkdir()
            proposal = dest / "architect-proposal.md"
            proposal.write_text("# Architect proposal\nKEEP\n", encoding="utf-8")
            armed = dest / "editor-armed"
            armed.write_text("KEEP" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
            before = armed.read_bytes()
            with patch("tools.remaining._EDITOR_MODEL_MAX", 40):
                with patch.object(Path, "open", wrapped):
                    passed = take_editor_pass(root)
                after = armed.read_bytes()
                self.assertEqual(passed, {})
                self.assertEqual(reads, [])
                self.assertEqual(after, before)
                self.assertTrue(proposal.is_file())
                saved = arm_editor_pass(root, "KEEP" + ("A" * 80) + "SECRET-TAIL")
                stored = armed.read_text(encoding="utf-8")
                released = take_editor_pass(root)
        self.assertTrue(saved["ok"])
        self.assertIn("KEEP", stored)
        self.assertNotIn("SECRET-TAIL", stored)
        self.assertLessEqual(len(stored.strip()), 40)
        self.assertEqual(released.get("model"), stored.strip())
        self.assertIn("KEEP", released.get("text") or "")
        self.assertNotIn("SECRET-TAIL", str(passed) + stored + str(released.get("model")))

    def test_editor_pass_can_use_a_different_model(self):
        from agents.swe_loop import _llm_json

        captured: dict = {}

        class FakeClient:
            def __init__(self):
                self.chat = self
                self.completions = self

            def create(self, **kwargs):
                captured.update(kwargs)
                message = type("M", (), {"content": "{}"})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        class Mod:
            CHAT_MODEL = "default-model"

            def _client(self, key):
                return FakeClient()

        with (
            patch("agents.swe_loop.get_llm_client", return_value=Mod()),
            patch("agents.swe_loop.chat_completion_limit_kwargs", return_value={}),
            patch("agents.swe_loop.should_omit_temperature", return_value=True),
        ):
            _llm_json("key", "openai", "system", [], model="editor-model")
        self.assertEqual(captured.get("model"), "editor-model")

    def test_shell_session_keeps_state_across_lines(self):
        from tools.shell_runner import start_shell_session, stop_shell_session, write_shell_session

        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            started = start_shell_session()
            if not started.get("ok"):
                self.skipTest(started.get("error") or "shell off")
            try:
                if started.get("shell") == "powershell":
                    write_shell_session(started["id"], "$env:PROMETHEUS_TERM='kept'")
                    second = write_shell_session(started["id"], "Write-Output $env:PROMETHEUS_TERM")
                else:
                    write_shell_session(started["id"], "export PROMETHEUS_TERM=kept")
                    second = write_shell_session(started["id"], "printf '%s\\n' \"$PROMETHEUS_TERM\"")
                self.assertIn("kept", second.get("output") or "")
            finally:
                stop_shell_session(started["id"])

    def test_review_command_posts_to_the_named_host(self):
        from tools.slash_runtime import run_slash

        with patch(
            "tools.product_wave2.post_review",
            return_value={"ok": True, "status": 201, "host": "gitlab"},
        ) as posted:
            out = run_slash("review", "gitlab group/repo 7 looks good", chat_id="c1")
        self.assertIn("Posted the review", out.get("markdown") or "")
        posted.assert_called_once()

    def test_a_cancelled_send_is_not_stored_as_complete(self):
        import asyncio
        from unittest.mock import patch

        from agents.run_control import get_run
        from main import SendMessageRequest, send_message

        class Req:
            cookies = {}

            async def is_disconnected(self):
                return False

        class Graph:
            async def ainvoke(self, state, config=None):
                raise asyncio.CancelledError()

        seen = {}

        async def go():
            import agents.run_control as rc

            real = rc.start_run

            def wrapped(**kw):
                rec = real(**kw)
                seen["id"] = rec.get("run_id")
                return rec

            body = SendMessageRequest(message="hello from repro", chat_id="chat-repro")
            with (
                patch("agents.run_control.start_run", side_effect=wrapped),
                patch("main._get_router_graph", return_value=Graph()),
                patch("main.is_feedback_complaint", return_value=False),
                patch("main.get_llm_api_key", return_value="test-key"),
                patch("main.get_llm_provider", return_value="openai"),
            ):
                with self.assertRaises(asyncio.CancelledError):
                    await send_message(body, Req())

        asyncio_run(go())
        rec = get_run(seen.get("id"))
        self.assertIsNotNone(rec)
        self.assertEqual(rec.get("status"), "cancelled")


class StoppedWorkTests(unittest.TestCase):
    def test_a_fan_child_is_not_complete_when_the_run_is_not_done(self):
        from tools.session_loops import _fire

        seen: dict = {}

        def finish_child(_rid, _child, status, **_kwargs):
            seen["status"] = status

        def fake_loop(*_args, **_kwargs):
            return "**Office check:** failed. The run is not done.", {}

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("agents.swe_loop.run_swe_loop", side_effect=fake_loop),
                patch("memory.chat_log.append_chat_log"),
                patch("tools.session_loops.in_quiet_hours", return_value=False),
                patch("agents.run_control.start_run", return_value={"run_id": "fan-office"}),
                patch("agents.run_control.stop_reason", return_value=None),
                patch("agents.run_control.finish_run"),
                patch("agents.run_control.register_child", return_value="child-1"),
                patch("agents.run_control.set_live_status"),
                patch("agents.run_control.finish_child", side_effect=finish_child),
            ):
                _fire(
                    {
                        "prompt": f"Isolated worktree: {td}\nTask: make a deck",
                        "chat_id": "fan-office",
                        "reason": "fan",
                        "interval_sec": 0,
                    }
                )
        self.assertEqual(seen.get("status"), "error")

    def test_a_skill_with_no_tool_stops_and_bills(self):
        from agents.skill_subagent import _follow_skill_text

        calls = {"n": 0}

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                calls["n"] += 1
                raise AssertionError("model started after stop")

        with (
            patch("agents.models.get_llm_client", return_value=Mod()),
            patch("config.get_routing_model", return_value="fake"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
        ):
            text = _follow_skill_text("do the skill", "k", "openai", "skill-stop")
        self.assertEqual(calls["n"], 0)
        self.assertIn("Stopped by user.", text)

        billed = {}

        class Live:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                message = type("M", (), {"content": "done"})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        def charge(run_id, prompt, reply):
            billed["run"] = run_id
            billed["reply"] = reply
            return None

        with (
            patch("agents.models.get_llm_client", return_value=Live()),
            patch("config.get_routing_model", return_value="fake"),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.charge_model_call", side_effect=charge),
        ):
            text = _follow_skill_text("do the skill", "k", "openai", "skill-bill")
        self.assertEqual(text, "done")
        self.assertEqual(billed.get("run"), "skill-bill")
        self.assertEqual(billed.get("reply"), "done")

    def test_a_loop_redact_failure_does_not_store_the_raw_reply(self):
        from tools.session_loops import _fire

        stored: dict = {}

        def remember(role, content, chat_id=""):
            stored["content"] = content

        class Client:
            def chat(self, *_args, **_kwargs):
                return "SECRET-TAIL in the loop reply"

        def boom(*_args, **_kwargs):
            raise RuntimeError("redact failed")

        with (
            patch("tools.session_loops.in_quiet_hours", return_value=False),
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("config.get_llm_api_key", return_value="key"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.estimate_tokens", return_value=1),
            patch("agents.run_control.charge_model_call", return_value=None),
            patch("memory.chat_log.append_chat_log", side_effect=remember),
            patch("observability.redact.redact_text", side_effect=boom),
        ):
            _fire({"prompt": "status", "chat_id": "loop-redact", "interval_sec": 60})
        self.assertNotIn("SECRET-TAIL", stored.get("content") or "")

    def test_a_stopped_run_does_not_start_the_language_server(self):
        from pathlib import Path

        from tools.lsp_client import LspClient
        from tools.lsp_detect import install_missing

        started = {"lsp": 0, "install": 0}

        def lsp_popen(*_args, **_kwargs):
            started["lsp"] += 1
            raise AssertionError("language server started after stop")

        def install(*_args, **_kwargs):
            started["install"] += 1
            raise AssertionError("language server install started after stop")

        with (
            patch("agents.run_control.current_run_id", return_value="lsp-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("tools.win_subprocess.popen_hidden", side_effect=lsp_popen),
            patch("tools.win_subprocess.run_hidden", side_effect=install),
            patch(
                "tools.lsp_detect.detect_servers",
                return_value=[
                    {
                        "installed": False,
                        "install": ["npm", "install", "missing-ls"],
                        "binary": "missing-ls",
                        "language": "javascript",
                    }
                ],
            ),
            patch("tools.lsp_detect.shutil.which", return_value="npm"),
        ):
            with self.assertRaises(RuntimeError) as raised:
                LspClient(["pylsp"], Path("."))
            listed = install_missing(Path("."))
        self.assertIn("Stopped by user.", str(raised.exception))
        self.assertEqual(started, {"lsp": 0, "install": 0})
        self.assertFalse(listed[0]["installed"])

    def test_language_server_still_starts_when_there_is_no_run(self):
        from pathlib import Path

        from tools.lsp_client import LspClient

        started = {"n": 0}

        def lsp_popen(*_args, **_kwargs):
            started["n"] += 1
            raise OSError("spawned")

        def stop(rid):
            return "Stopped by user." if rid else None

        with (
            patch("agents.run_control.current_run_id", return_value=None),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("tools.win_subprocess.popen_hidden", side_effect=lsp_popen),
        ):
            with self.assertRaises(OSError):
                LspClient(["pylsp"], Path("."))
        self.assertEqual(started["n"], 1)

    def test_feedback_review_on_a_run_stops_and_bills(self):
        from observability.feedback_assess import run_feedback_assessment

        calls = {"n": 0}

        def chat(*_args, **_kwargs):
            calls["n"] += 1
            raise AssertionError("review model started after stop")

        window = {
            "empty": False,
            "last_role": "user",
            "last_content": "that answer was wrong",
            "dialogue": [{"role": "assistant", "content": "old"}],
            "trigger_user": "what time is it",
            "bad_assistant": "noon",
            "tools": [],
        }
        with (
            patch("observability.feedback_assess.feedback_window", return_value=window),
            patch("observability.feedback_assess.is_feedback_complaint", return_value=True),
            patch("observability.feedback_assess.get_llm_provider", return_value="openai"),
            patch("agents.run_control.current_run_id", return_value="review-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("observability.feedback_assess.get_llm_client", side_effect=chat),
            patch("observability.feedback_assess._try_single_turn_reply", side_effect=chat),
        ):
            out = run_feedback_assessment("chat-1", "openai")
        self.assertEqual(calls["n"], 0)
        self.assertIn("Stopped by user.", out.get("error") or "")

        billed = {}

        def live_chat(*_args, **_kwargs):
            calls["n"] += 1
            return "reviewed"

        def charge(run_id, prompt, reply):
            billed["run"] = run_id
            billed["reply"] = reply
            return None

        calls["n"] = 0
        with (
            patch("observability.feedback_assess.feedback_window", return_value=window),
            patch("observability.feedback_assess.is_feedback_complaint", return_value=True),
            patch("observability.feedback_assess.get_llm_provider", return_value="openai"),
            patch("observability.feedback_assess.get_openai_api_key", return_value="k"),
            patch("observability.feedback_assess.get_xai_api_key", return_value="k"),
            patch("agents.run_control.current_run_id", return_value="review-bill"),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.charge_model_call", side_effect=charge),
            patch("observability.feedback_assess._try_single_turn_reply", return_value="alt"),
            patch("observability.feedback_assess.get_llm_client", return_value=type("C", (), {"chat": staticmethod(live_chat)})()),
        ):
            out = run_feedback_assessment("chat-1", "openai")
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(billed.get("run"), "review-bill")
        self.assertEqual(calls["n"], 1)

    def test_a_stopped_run_does_not_launch_ripgrep_git_or_the_index(self):
        import subprocess
        import tempfile
        from pathlib import Path

        from tools.code_index import _rg_refs, build_index
        from tools.file_grep import grep_files
        from tools.git_history import _run
        from tools.remaining import fan_git_worktrees

        started = {"n": 0}

        def popen(*_args, **_kwargs):
            started["n"] += 1
            raise OSError("spawned")

        def run(*args, **_kwargs):
            started["n"] += 1
            return subprocess.CompletedProcess(args[0] if args else [], 1, "", "")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "note.py").write_text("def needle():\n    return 1\n", encoding="utf-8")
            with (
                patch("agents.run_control.current_run_id", return_value="idx-stop"),
                patch("agents.run_control.stop_reason", return_value="Stopped by user."),
                patch("tools.win_subprocess.popen_hidden", side_effect=popen),
                patch("tools.code_index.subprocess.run", side_effect=run),
                patch("tools.file_grep.rg_path", return_value="rg"),
                patch("tools.git_history.git_available", return_value=True),
            ):
                found = grep_files(root, "needle")
                logged = _run(root, ["status"])
                indexed = build_index(root)
                refs = _rg_refs(root, "needle", word=False, regex=False, cap=5)
                trees = fan_git_worktrees(root, 1)
        self.assertEqual(started["n"], 0)
        self.assertIn("Stopped by user.", found.get("error") or "")
        self.assertIn("Stopped by user.", logged.get("error") or "")
        self.assertEqual(refs, [])
        self.assertEqual(trees, [])
        self.assertTrue(indexed.get("stats", {}).get("stopped"))

    def test_ripgrep_still_starts_when_there_is_no_run(self):
        import subprocess
        import tempfile
        from pathlib import Path

        from tools.code_index import build_index
        from tools.file_grep import grep_files
        from tools.git_history import _run

        started = {"n": 0}

        def popen(*_args, **_kwargs):
            started["n"] += 1
            raise OSError("spawned")

        def run(*args, **_kwargs):
            started["n"] += 1
            return subprocess.CompletedProcess(args[0] if args else [], 1, "", "")

        def stop(rid):
            return "Stopped by user." if rid else None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "note.py").write_text("def needle():\n    return 1\n", encoding="utf-8")
            with (
                patch("agents.run_control.current_run_id", return_value=None),
                patch("agents.run_control.stop_reason", side_effect=stop),
                patch("tools.win_subprocess.popen_hidden", side_effect=popen),
                patch("tools.code_index.subprocess.run", side_effect=run),
                patch("tools.file_grep.rg_path", return_value="rg"),
                patch("tools.git_history.git_available", return_value=True),
            ):
                grep_files(root, "needle")
                _run(root, ["status"])
                build_index(root)
        self.assertGreaterEqual(started["n"], 3)

    def test_a_stopped_swe_run_does_not_launch_before_the_loop(self):
        import tempfile
        from pathlib import Path

        from agents.run_control import cancel_run, start_run
        from agents.swe_loop import run_swe_loop

        started = {"n": 0}

        def popen(*_args, **_kwargs):
            started["n"] += 1
            raise AssertionError("process started after stop")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "pkg.py").write_text("def needle():\n    return 1\n", encoding="utf-8")
            rec = start_run(chat_id="swe-stop", task_id="")
            cancel_run(rec["run_id"])
            with (
                patch("tools.win_subprocess.popen_hidden", side_effect=popen),
                patch("tools.code_index.subprocess.run", side_effect=popen),
            ):
                reply, meta = run_swe_loop(
                    "where is needle",
                    str(root),
                    api_key="k",
                    control_run_id=rec["run_id"],
                )
        self.assertEqual(started["n"], 0)
        self.assertIn("Stopped by user.", reply)
        self.assertEqual(meta.get("result"), "cancelled")

    def test_clip_drops_the_payload_when_redact_throws(self):
        from agents.swe_loop import _clip

        def boom(*_args, **_kwargs):
            raise RuntimeError("redact failed")

        with patch("observability.redact.redact_text", side_effect=boom):
            text = _clip({"body": "SECRET-TAIL"})
        self.assertEqual(text, "")
        self.assertNotIn("SECRET-TAIL", text)

    def test_chat_node_stops_before_the_model_and_bills_when_it_runs(self):
        import asyncio

        from agents.router import _chat_node

        calls = {"n": 0}

        class Client:
            def chat(self, *_args, **_kwargs):
                calls["n"] += 1
                raise AssertionError("chat started after stop")

        async def stopped():
            return await _chat_node(
                {
                    "message": "hello",
                    "api_key": "k",
                    "provider": "openai",
                    "run_id": "chat-stop",
                    "chat_id": "",
                }
            )

        with (
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("agents.host_queries.run_host_query", return_value=None),
        ):
            out = asyncio_run(stopped())
        self.assertEqual(calls["n"], 0)
        self.assertIn("Stopped by user.", out.get("reply") or "")

        billed = {}

        class Live:
            def chat(self, *_args, **_kwargs):
                calls["n"] += 1
                return "done"

        class Pack:
            system = "sys"
            user_message = "hello"
            history = None
            stats = {}

        def charge(run_id, prompt, reply):
            billed["run"] = run_id
            billed["reply"] = reply
            return None

        calls["n"] = 0

        async def live():
            return await _chat_node(
                {
                    "message": "hello",
                    "api_key": "k",
                    "provider": "openai",
                    "run_id": "chat-bill",
                    "chat_id": "",
                }
            )

        with (
            patch("agents.models.get_llm_client", return_value=Live()),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.charge_model_call", side_effect=charge),
            patch("agents.host_queries.run_host_query", return_value=None),
            patch("agents.router.run_tools_for_turn", return_value=("", None)),
            patch("memory.get_memory_store", return_value=[]),
            patch("memory.prompt_assembly.assemble_turn_context", return_value=Pack()),
            patch("tools.web_search.resolve_web_search_query", return_value=""),
            patch("tools.project_rules.load_project_rules", return_value=""),
        ):
            out = asyncio_run(live())
        self.assertEqual(calls["n"], 1)
        self.assertEqual(out.get("reply"), "done")
        self.assertEqual(billed.get("run"), "chat-bill")
        self.assertEqual(billed.get("reply"), "done")

    def test_an_explicit_remember_uses_the_fact_slot(self):
        from custom_agents.runtime import store_remembered_note

        seen = {}

        def add_fact(text, key="", source="user", confidence=0.8, embedding=None):
            seen["text"] = text
            seen["key"] = key
            seen["source"] = source
            return {"id": "fact_name"}

        with patch("memory.facts.add_fact", side_effect=add_fact):
            store_remembered_note("my name is Ada")
            store_remembered_note("my name is Grace")
        self.assertEqual(seen["key"], "name")
        self.assertEqual(seen["text"], "my name is Grace")
        self.assertEqual(seen["source"], "remember")

    def test_a_stopped_run_does_not_ask_poetry_for_the_interpreter(self):
        import tempfile
        from pathlib import Path

        from tools.diagnostics import _POETRY_CACHE, project_python

        _POETRY_CACHE.clear()
        started = {"n": 0}

        def run(*_args, **_kwargs):
            started["n"] += 1
            raise AssertionError("poetry started after stop")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "pyproject.toml").write_text("[tool.poetry]\nname = 'x'\n", encoding="utf-8")
            with (
                patch("agents.run_control.current_run_id", return_value="poetry-stop"),
                patch("agents.run_control.stop_reason", return_value="Stopped by user."),
                patch("tools.diagnostics.subprocess.run", side_effect=run),
                patch("tools.diagnostics.shutil.which", return_value="poetry"),
            ):
                found = project_python(root)
        self.assertEqual(started["n"], 0)
        self.assertTrue(found)

    def test_poetry_still_starts_when_there_is_no_run(self):
        import tempfile
        from pathlib import Path

        from tools.diagnostics import _POETRY_CACHE, project_python

        _POETRY_CACHE.clear()
        started = {"n": 0}

        class Proc:
            returncode = 1
            stdout = ""

        def run(*_args, **_kwargs):
            started["n"] += 1
            return Proc()

        def stop(rid):
            return "Stopped by user." if rid else None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "pyproject.toml").write_text("[tool.poetry]\nname = 'x'\n", encoding="utf-8")
            with (
                patch("agents.run_control.current_run_id", return_value=None),
                patch("agents.run_control.stop_reason", side_effect=stop),
                patch("tools.diagnostics.subprocess.run", side_effect=run),
                patch("tools.diagnostics.shutil.which", return_value="poetry"),
            ):
                project_python(root)
        self.assertEqual(started["n"], 1)

    def test_a_saved_fact_and_a_spoken_one_use_the_slot(self):
        import asyncio

        from main import api_add_fact
        from tools.voice_session import remember_spoken

        seen: dict = {}

        def add_fact(text, key="", source="user", confidence=0.8, embedding=None):
            seen["text"] = text
            seen["key"] = key
            seen["source"] = source
            return {"id": "fact_slot", "key": key, "text": text}

        class Body:
            text = "my name is Ada"
            key = ""

        with patch("memory.facts.add_fact", side_effect=add_fact):
            out = asyncio_run(api_add_fact(Body()))
        self.assertEqual(seen["key"], "name")
        self.assertTrue(out.get("ok"))

        seen.clear()

        class Kept:
            text = "my timezone is UTC"
            key = "custom"

        with patch("memory.facts.add_fact", side_effect=add_fact):
            asyncio_run(api_add_fact(Kept()))
        self.assertEqual(seen["key"], "custom")

        seen.clear()
        with patch("memory.facts.add_fact", side_effect=add_fact):
            remember_spoken("my editor is neovim")
        self.assertEqual(seen["key"], "editor")
        self.assertEqual(seen["source"], "voice")


if __name__ == "__main__":
    unittest.main()
