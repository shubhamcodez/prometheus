"""Unit tests for the SWE harness (no API key)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from benchmarks.catalog import SWE_FIXTURES, swe_fixture_path
from benchmarks.runner import apply_gold, score_workspace
from tools.overlay_workspace import OverlayWorkspace
from tools.patch_apply import apply_unique_replace


class TestPatchApply(unittest.TestCase):
    def test_unique(self):
        out = apply_unique_replace("a = 1\nb = 2\n", "a = 1", "a = 3")
        self.assertTrue(out["ok"])
        self.assertEqual(out["content"], "a = 3\nb = 2\n")

    def test_missing(self):
        out = apply_unique_replace("a = 1\n", "zzz", "q")
        self.assertFalse(out["ok"])

    def test_ambiguous(self):
        out = apply_unique_replace("x\nx\n", "x", "y")
        self.assertFalse(out["ok"])


class TestOverlay(unittest.TestCase):
    def test_read_write_patch(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-ov-"))
        try:
            (dest / "foo.py").write_text("n = 1\n", encoding="utf-8")
            ws = OverlayWorkspace(dest)
            self.assertIn("foo.py", ws.list_rel_paths())
            ws.apply_patch("foo.py", "n = 1", "n = 2")
            self.assertEqual(ws.raw_text("foo.py"), "n = 2\n")
            self.assertEqual((dest / "foo.py").read_text(encoding="utf-8"), "n = 1\n")
            ws.apply_to_root()
            self.assertEqual((dest / "foo.py").read_text(encoding="utf-8"), "n = 2\n")
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestFixturesGold(unittest.TestCase):
    def test_buggy_fails_gold_passes(self):
        for item in SWE_FIXTURES:
            src = swe_fixture_path(item)
            work = Path(tempfile.mkdtemp(prefix="prometheus-gold-"))
            try:
                from tools.workspace_io import copy_tree

                copy_tree(src, work, ignore_names=frozenset({"gold", "__pycache__"}))
                before = score_workspace(work)
                self.assertFalse(before.get("passed"), f"{item['id']} should fail before gold")
                apply_gold(src, work)
                after = score_workspace(work)
                self.assertTrue(after.get("passed"), f"{item['id']} gold should pass: {after.get('summary')}")
            finally:
                shutil.rmtree(work, ignore_errors=True)


class TestSkills(unittest.TestCase):
    def test_discover_repo_skills(self):
        from tools.skills import discover_skills, select_skills, skills_for_prompt

        root = str(BACKEND.parent)
        skills = discover_skills(root)
        names = {s["name"] for s in skills}
        self.assertIn("swe-fix", names)
        matched = select_skills(skills, "use swe-fix on this failing test")
        self.assertTrue(matched)
        text = skills_for_prompt("fix the failing tests in this repo", root)
        self.assertIn("swe-fix", text)


class TestRecap(unittest.TestCase):
    def test_empty_recap(self):
        from memory.chat_search import recap_markdown

        md = recap_markdown("does-not-exist")
        self.assertIn("# Recap", md)


class TestLsp(unittest.TestCase):
    def test_undefined_name(self):
        from tools.prometheus_pylsp import analyze_python

        diags = analyze_python("print(not_defined_xyz)\n")
        self.assertTrue(any("not_defined_xyz" in d["message"] for d in diags))

    def test_clean_python(self):
        from tools.prometheus_pylsp import analyze_python

        self.assertEqual(analyze_python("x = 1\nprint(x)\n"), [])

    def test_lsp_client_on_overlay(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-lsp-"))
        try:
            (dest / "bad.py").write_text("print(missing_symbol_qqq)\n", encoding="utf-8")
            ws = OverlayWorkspace(dest)
            from tools.lsp_client import run_lsp_diagnostics

            out = run_lsp_diagnostics(ws, ["bad.py"], timeout_sec=6.0)
            msgs = " ".join(d.get("message") or "" for d in out.get("diagnostics") or [])
            self.assertIn("missing_symbol_qqq", msgs)
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestPreviewConvention(unittest.TestCase):
    def test_html_preview_fence(self):
        from tools.sandbox_markdown import stdout_to_markdown_body

        md = stdout_to_markdown_body("PROMETHEUS_PREVIEW_HTML:<h1>Hi</h1>\n")
        self.assertIn("```html", md)
        self.assertIn("<h1>Hi</h1>", md)


class TestChatFork(unittest.TestCase):
    def test_fork_and_merge(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-chats-"))
        try:
            with patch("memory.chat_log.chats_dir", return_value=dest):
                from memory.chat_log import append_chat_log, create_new_chat, fork_chat, merge_branch, read_chat_log

                cid = create_new_chat()
                append_chat_log("user", "hello", cid)
                append_chat_log("assistant", "hi there", cid)
                append_chat_log("user", "try another way", cid)
                child = fork_chat(cid, 1, "alt")
                self.assertTrue(child.get("ok"))
                append_chat_log("user", "branch work", child["id"])
                append_chat_log("assistant", "branch answer", child["id"])
                merged = merge_branch(child["id"], cid)
                self.assertTrue(merged.get("ok"))
                parent = read_chat_log(cid)
                self.assertTrue(any("Merged branch" in (m.get("content") or "") for m in parent))
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestSlashCommands(unittest.TestCase):
    def test_expand_arguments(self):
        from tools.slash_commands import expand_command

        self.assertIn("64", expand_command("Fix issue $ARGUMENTS", "64"))
        self.assertIn("hello", expand_command("No placeholder", "hello"))

    def test_discover_command_and_skill_resolve(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-cmd-"))
        try:
            (dest / ".agents" / "commands").mkdir(parents=True)
            (dest / ".agents" / "commands" / "fix-issue.md").write_text(
                "---\nname: fix-issue\ndescription: Fix a ticket\n---\nWork on $ARGUMENTS\n",
                encoding="utf-8",
            )
            from tools.slash_commands import discover_commands, resolve_named

            names = {c["name"] for c in discover_commands(str(dest))}
            self.assertIn("fix-issue", names)
            hit = resolve_named("fix-issue", "42", str(dest))
            self.assertTrue(hit.get("ok"))
            self.assertEqual(hit.get("kind"), "command")
            self.assertIn("42", hit.get("prompt") or "")
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_command_catalog_drops_expired_projects(self):
        import time

        from tools import slash_commands as cmds

        cmds._CMD_CACHE.clear()
        try:
            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                roots: list[str] = []
                for i in range(cmds._CMD_MAX + 1):
                    root = base / f"p{i}"
                    (root / ".agents" / "commands").mkdir(parents=True)
                    (root / ".agents" / "commands" / "ship.md").write_text(
                        f"---\nname: ship{i}\n---\nBODY-{i}\n",
                        encoding="utf-8",
                    )
                    found = cmds.discover_commands(str(root))
                    self.assertEqual(found[0]["name"], f"ship{i}")
                    found[0]["body"] = "MUTATED"
                    roots.append(str(root))
                self.assertLessEqual(len(cmds._CMD_CACHE), cmds._CMD_MAX)
                self.assertNotIn((roots[0], 40), cmds._CMD_CACHE)
                self.assertIn((roots[-1], 40), cmds._CMD_CACHE)
                again = cmds.discover_commands(roots[-1])
                self.assertIn("BODY-", again[0]["body"])
                self.assertNotIn("MUTATED", again[0]["body"])
                key = (roots[-1], 40)
                _stamp, rows = cmds._CMD_CACHE[key]
                cmds._CMD_CACHE[key] = (time.monotonic() - 100, rows)
                reads = {"n": 0}
                original = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "ship.md" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return original(self, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    refreshed = cmds.discover_commands(roots[-1])
                self.assertGreater(reads["n"], 0)
                self.assertEqual(refreshed[0]["name"], f"ship{cmds._CMD_MAX}")
        finally:
            cmds._CMD_CACHE.clear()

    def test_a_long_command_file_stops_before_the_tail(self):
        from tools.slash_commands import _CMD_FILE_MAX, discover_commands

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / ".agents" / "commands"
            folder.mkdir(parents=True)
            (folder / "ship.md").write_text(
                "---\nname: ship\ndescription: one\n---\nKEEP\n" + ("A" * (_CMD_FILE_MAX + 200)) + "SECRET-TAIL\n",
                encoding="utf-8",
            )
            from tools import slash_commands as cmds

            cmds._CMD_CACHE.clear()
            found = discover_commands(str(root))
        cmds._CMD_CACHE.clear()
        self.assertEqual(found[0]["name"], "ship")
        self.assertIn("KEEP", found[0]["body"])
        self.assertNotIn("SECRET-TAIL", found[0]["body"])
        self.assertLessEqual(len(found[0]["body"]), _CMD_FILE_MAX)


class TestAgentsInit(unittest.TestCase):
    def test_write_once(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-init-"))
        try:
            (dest / "app.py").write_text("print(1)\n", encoding="utf-8")
            from tools.agents_init import draft_agents_md, write_agents_md

            draft = draft_agents_md(str(dest))
            self.assertTrue(draft.get("ok"))
            self.assertIn("AGENTS.md", draft.get("markdown") or "")
            first = write_agents_md(workspace_root=str(dest))
            self.assertTrue(first.get("written"))
            second = write_agents_md(workspace_root=str(dest))
            self.assertFalse(second.get("written"))
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestRewind(unittest.TestCase):
    def test_unanswered_user_does_not_drop_prior_assistant(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-rew-"))
        try:
            with patch("memory.chat_log.chats_dir", return_value=dest):
                from memory.chat_log import append_chat_log, create_new_chat, read_chat_log, rewind_chat

                cid = create_new_chat()
                append_chat_log("user", "hello", cid)
                append_chat_log("assistant", "hi", cid)
                append_chat_log("user", "again", cid)
                out = rewind_chat(cid)
                self.assertTrue(out.get("ok"), out)
                msgs = read_chat_log(cid)
                roles = [(m.get("role"), m.get("content")) for m in msgs]
                self.assertEqual(roles, [("user", "hello"), ("assistant", "hi")])
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_drop_last_assistant(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-rew-"))
        try:
            with patch("memory.chat_log.chats_dir", return_value=dest):
                from memory.chat_log import append_chat_log, create_new_chat, read_chat_log, rewind_chat

                cid = create_new_chat()
                append_chat_log("user", "hello", cid)
                append_chat_log("assistant", "hi", cid)
                append_chat_log("user", "again", cid)
                append_chat_log("assistant", "ok", cid)
                out = rewind_chat(cid)
                self.assertTrue(out.get("ok"))
                msgs = read_chat_log(cid)
                self.assertEqual(msgs[-1]["role"], "user")
                self.assertEqual(msgs[-1]["content"], "again")
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_restore_prompt_drops_pair_for_composer(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-rew-"))
        try:
            with patch("memory.chat_log.chats_dir", return_value=dest):
                from memory.chat_log import append_chat_log, create_new_chat, read_chat_log, rewind_chat

                cid = create_new_chat()
                append_chat_log("user", "hello", cid)
                append_chat_log("assistant", "hi", cid)
                append_chat_log("user", "again", cid)
                append_chat_log("assistant", "ok", cid)
                out = rewind_chat(cid, restore_prompt=True)
                self.assertTrue(out.get("ok"), out)
                self.assertEqual(out.get("prompt"), "again")
                self.assertEqual(out.get("dropped"), 2)
                msgs = read_chat_log(cid)
                roles = [(m.get("role"), m.get("content")) for m in msgs]
                self.assertEqual(roles, [("user", "hello"), ("assistant", "hi")])
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestGitHistory(unittest.TestCase):
    def test_log_and_recent(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-git-"))
        try:
            import subprocess

            if not shutil.which("git"):
                self.skipTest("git not installed")
            subprocess.run(["git", "init"], cwd=dest, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "prometheus@test"], cwd=dest, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Prometheus"], cwd=dest, check=True, capture_output=True)
            (dest / "mod.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "mod.py"], cwd=dest, check=True, capture_output=True)
            subprocess.run(
                ["git", "-c", "commit.gpgsign=false", "commit", "-m", "init"],
                cwd=dest,
                check=True,
                capture_output=True,
            )
            from tools.git_history import git_history, recent_touched_files

            log = git_history(dest, "log", limit=3)
            self.assertTrue(log.get("ok"), log)
            self.assertIn("init", log.get("output") or "")
            self.assertIn("mod.py", recent_touched_files(dest, limit=4))
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_recent_touched_files_skips_a_folder_without_git(self):
        from unittest.mock import patch

        from tools.git_history import recent_touched_files

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            with patch("tools.git_history._run") as run:
                self.assertEqual(recent_touched_files(root, limit=4), [])
                run.assert_not_called()

    def test_a_large_diff_stops_before_the_tail(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-git-"))
        try:
            import subprocess

            if not shutil.which("git"):
                self.skipTest("git not installed")
            subprocess.run(["git", "init"], cwd=dest, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "prometheus@test"], cwd=dest, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Prometheus"], cwd=dest, check=True, capture_output=True)
            (dest / "mod.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "mod.py"], cwd=dest, check=True, capture_output=True)
            subprocess.run(
                ["git", "-c", "commit.gpgsign=false", "commit", "-m", "init"],
                cwd=dest,
                check=True,
                capture_output=True,
            )
            (dest / "mod.py").write_text("x = 1\n" + ("A" * 30000) + "SECRET-TAIL\n", encoding="utf-8")
            from tools.git_history import _run

            diff = _run(dest, ["diff", "--no-color", "--", "mod.py"])
        finally:
            shutil.rmtree(dest, ignore_errors=True)
        self.assertTrue(diff.get("ok"), diff)
        self.assertLessEqual(len(diff.get("output") or ""), 12_000)
        self.assertIn("[truncated]", diff.get("output") or "")
        self.assertNotIn("SECRET-TAIL", diff.get("output") or "")


class TestSlashRuntime(unittest.TestCase):
    def test_doctor_markdown(self):
        from tools.doctor import doctor_markdown

        md = doctor_markdown()
        self.assertIn("# Setup", md)
        self.assertIn("OpenAI key", md)
        self.assertNotIn(".env", md)

    def test_rename_export_copy_context(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-exp-"))
        try:
            with patch("memory.chat_log.chats_dir", return_value=dest):
                from memory.chat_log import (
                    append_chat_log,
                    chat_context_stats,
                    create_new_chat,
                    export_chat_markdown,
                    last_assistant_text,
                    list_chats,
                    rename_chat,
                )

                cid = create_new_chat()
                append_chat_log("user", "hello there", cid)
                append_chat_log("assistant", "hi friend", cid)
                renamed = rename_chat(cid, "Sprint notes")
                self.assertEqual(renamed.get("title"), "Sprint notes")
                titles = {c["title"] for c in list_chats()}
                self.assertIn("Sprint notes", titles)
                exp = export_chat_markdown(cid)
                self.assertTrue(exp.get("ok"))
                self.assertIn("hi friend", exp.get("markdown") or "")
                copied = last_assistant_text(cid, 1)
                self.assertEqual(copied.get("text"), "hi friend")
                stats = chat_context_stats(cid)
                self.assertGreater(stats.get("tokens") or 0, 0)
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestSessionLoops(unittest.TestCase):
    def test_parse_and_start_stop(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-loop-"))
        try:
            with patch("tools.session_loops.data_root", return_value=dest), patch(
                "tools.session_loops.chats_dir", return_value=dest
            ):
                from tools.session_loops import list_loops, parse_interval, start_loop, stop_loops

                self.assertEqual(parse_interval("30s"), 30)
                self.assertEqual(parse_interval("5m"), 300)
                self.assertEqual(parse_interval("1h"), 3600)
                self.assertIsNone(parse_interval("check deploy"))
                out = start_loop("chat1", 60, "check deploy")
                self.assertTrue(out.get("ok"))
                self.assertEqual(len(list_loops("chat1")), 1)
                self.assertEqual(stop_loops("chat1"), 1)
                self.assertEqual(list_loops("chat1"), [])
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_a_new_chat_does_not_drop_another_chats_loops(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-loop-"))
        try:
            with patch("tools.session_loops.data_root", return_value=dest), patch(
                "tools.session_loops.chats_dir", return_value=dest
            ):
                from tools.session_loops import list_loops, start_loop

                for index in range(20):
                    self.assertTrue(start_loop("older", 60, f"check job {index}").get("ok"))
                self.assertTrue(start_loop("newer", 60, "check the new chat").get("ok"))
                older = [row["prompt"] for row in list_loops("older")]
                newer = [row["prompt"] for row in list_loops("newer")]
            self.assertEqual(len(older), 20)
            self.assertIn("check job 0", older)
            self.assertEqual(newer, ["check the new chat"])
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_quiet_hours_hold_the_next_loop_until_the_window_ends(self):
        import time
        from datetime import datetime

        dest = Path(tempfile.mkdtemp(prefix="prometheus-loop-"))
        end = datetime(2026, 10, 24, 8, 0)
        try:
            with patch("tools.session_loops.data_root", return_value=dest), patch(
                "tools.session_loops.chats_dir", return_value=dest
            ):
                from tools.session_loops import _load, _save, run_due_loops_sync, start_loop

                self.assertTrue(start_loop("chat1", 60, "check deploy").get("ok"))
                rows = _load()
                rows[0]["next_run_at"] = time.time() - 5
                _save(rows)
                with (
                    patch("tools.session_loops.in_quiet_hours", return_value=True),
                    patch("memory.chat_log.append_chat_log"),
                    patch("custom_agents.schedule.quiet_hours_end", return_value=end),
                    patch("tools.product_wave2.collect_ready_batches", return_value=[]),
                    patch("tools.product_asks.take_due_parked", return_value=[]),
                    patch("config.get_workspace_root", return_value=""),
                ):
                    run_due_loops_sync()
                held = _load()[0]
            self.assertEqual(held["fires"], 0)
            self.assertEqual(held["next_run_at"], end.timestamp())
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestChatGoal(unittest.TestCase):
    def test_set_and_clear(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-goal-"))
        try:
            with patch("memory.chat_log.chats_dir", return_value=dest):
                from memory.chat_log import create_new_chat, get_chat_meta, set_chat_goal

                cid = create_new_chat()
                set_chat_goal(cid, "tests pass")
                self.assertEqual(get_chat_meta(cid).get("goal_condition"), "tests pass")
                set_chat_goal(cid, "")
                self.assertEqual(get_chat_meta(cid).get("goal_condition"), "")
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestMermaidPreview(unittest.TestCase):
    def test_mermaid_fence(self):
        from tools.sandbox_markdown import stdout_to_markdown_body

        md = stdout_to_markdown_body("PROMETHEUS_PREVIEW_MERMAID:graph TD; A --> B\n")
        self.assertIn("```mermaid", md)
        self.assertIn("A --> B", md)


class TestSweRouting(unittest.TestCase):
    def test_linked_folder_prefers_swe(self):
        from agents.coding_agent import _use_swe_loop

        self.assertTrue(_use_swe_loop("implement login", r"D:\proj", ""))
        self.assertTrue(_use_swe_loop("fix the failing tests", r"D:\proj", ""))
        self.assertFalse(_use_swe_loop("what is this module", r"D:\proj", ""))
        self.assertFalse(_use_swe_loop("plot a histogram of returns", r"D:\proj", ""))
        self.assertFalse(_use_swe_loop("implement login", "", ""))


class TestWriteFileReason(unittest.TestCase):
    def test_existing_file_needs_reason(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-wf-"))
        try:
            (dest / "foo.py").write_text("n = 1\n", encoding="utf-8")
            ws = OverlayWorkspace(dest)
            from agents.swe_tools import dispatch

            denied = dispatch(ws, "write_file", {"path": "foo.py", "content": "n = 2\n"}, run_id="t", plan=[])
            self.assertFalse(denied.get("ok"))
            self.assertIn("reason", (denied.get("error") or "").lower())
            ok = dispatch(
                ws,
                "write_file",
                {"path": "foo.py", "content": "n = 2\n", "reason": "replace stub"},
                run_id="t",
                plan=[],
            )
            self.assertTrue(ok.get("ok"), ok)
            self.assertEqual(ws.raw_text("foo.py"), "n = 2\n")
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestOverlayCheckpoint(unittest.TestCase):
    def test_originals_and_restore(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-cp-"))
        chats = Path(tempfile.mkdtemp(prefix="prometheus-chats-"))
        try:
            (dest / "foo.py").write_text("n = 1\n", encoding="utf-8")
            ws = OverlayWorkspace(dest)
            ws.apply_patch("foo.py", "n = 1", "n = 2")
            snap = ws.originals_for_changed()
            self.assertEqual(snap["foo.py"]["before"], "n = 1\n")
            self.assertEqual(snap["foo.py"]["after"], "n = 2\n")
            with patch("memory.chat_log.chats_dir", return_value=chats), patch(
                "agents.run_control.chats_dir", return_value=chats
            ), patch("tools.workspace_io.get_workspace_root", return_value=str(dest)), patch(
                "config.get_workspace_root", return_value=str(dest)
            ), patch(
                "agents.execution_policy.deny_if_blocked", return_value=None
            ):
                from agents.run_control import record_checkpoint, restore_checkpoint

                rec = record_checkpoint("run1", kind="overlay_turn", summary="test", payload=snap)
                self.assertTrue(rec and rec.get("id"))
                ws.apply_to_root()
                self.assertEqual((dest / "foo.py").read_text(encoding="utf-8"), "n = 2\n")
                out = restore_checkpoint(rec["id"])
                self.assertTrue(out.get("ok"), out)
                self.assertEqual((dest / "foo.py").read_text(encoding="utf-8"), "n = 1\n")
        finally:
            shutil.rmtree(dest, ignore_errors=True)
            shutil.rmtree(chats, ignore_errors=True)

    def test_a_large_binary_is_not_copied_into_the_checkpoint(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-big-"))
        chats = Path(tempfile.mkdtemp(prefix="prometheus-chats-"))
        try:
            (dest / "big.bin").write_bytes(b"A" * 50 + b"SECRET-TAIL")
            ws = OverlayWorkspace(dest)
            ws.blobs["big.bin"] = b"new-bytes"
            with patch("tools.overlay_workspace._SNAPSHOT_MAX", 40):
                snap = ws.originals_for_changed()
            self.assertTrue(snap["big.bin"].get("skipped"))
            self.assertIsNone(snap["big.bin"].get("before_b64"))
            self.assertNotIn(b"SECRET-TAIL", str(snap).encode())
            with patch("memory.chat_log.chats_dir", return_value=chats), patch(
                "agents.run_control.chats_dir", return_value=chats
            ), patch("tools.workspace_io.get_workspace_root", return_value=str(dest)), patch(
                "config.get_workspace_root", return_value=str(dest)
            ), patch("agents.execution_policy.deny_if_blocked", return_value=None):
                from agents.run_control import record_checkpoint, restore_checkpoint

                rec = record_checkpoint("run-big", kind="overlay_turn", summary="big", payload=snap)
                self.assertTrue(rec and rec.get("id"))
                stored = list((chats / "checkpoints").rglob("*.json"))
                self.assertTrue(stored)
                self.assertNotIn("SECRET-TAIL", stored[0].read_text(encoding="utf-8"))
                (dest / "big.bin").write_bytes(b"replaced")
                restore_checkpoint(rec["id"])
                self.assertEqual((dest / "big.bin").read_bytes(), b"replaced")
        finally:
            shutil.rmtree(dest, ignore_errors=True)
            shutil.rmtree(chats, ignore_errors=True)


class TestCommandOutputTail(unittest.TestCase):
    def test_a_long_test_command_keeps_the_ending(self):
        from tools.diagnostics import _read_tail, _run_command

        class Stream:
            def __init__(self) -> None:
                self.blocks = ["HEAD-DROP", "A" * 100, "SECRET-TAIL"]
                self.index = 0

            def read(self, _n: int = -1) -> str:
                if self.index >= len(self.blocks):
                    return ""
                block = self.blocks[self.index]
                self.index += 1
                return block

        sink: list[str] = []
        _read_tail(Stream(), 20, sink)
        self.assertEqual(sink, ["A" * 9 + "SECRET-TAIL"])
        self.assertNotIn("HEAD-DROP", sink[0])

        result = _run_command(
            Path("."),
            [sys.executable, "-c", "print('HEAD-DROP' + ('A' * 20000) + 'SECRET-TAIL')"],
            20,
        )
        self.assertTrue(result["ok"], result)
        self.assertIn("SECRET-TAIL", result["stdout"])
        self.assertNotIn("HEAD-DROP", result["stdout"])
        self.assertLessEqual(len(result["stdout"]), 6000)


class TestDiscoverTestCommand(unittest.TestCase):
    def test_a_long_test_file_is_classified_from_the_head(self):
        from tools.diagnostics import _file_is_stdlib_unittest, _read_test_head

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "test_long.py"
            path.write_text(
                "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
                + ("A" * 90_000)
                + "SECRET-TAIL\n",
                encoding="utf-8",
            )
            head = _read_test_head(path)
            self.assertNotIn("SECRET-TAIL", head)
            self.assertLessEqual(len(head), 80_000)
            self.assertTrue(_file_is_stdlib_unittest(path))

    def test_npm_when_only_package_json(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-npm-"))
        try:
            (dest / "package.json").write_text(
                '{"scripts":{"test":"node -e \\"process.exit(0)\\""}}',
                encoding="utf-8",
            )
            from tools.diagnostics import discover_test_command

            with patch("tools.diagnostics.shutil.which", return_value="npm"):
                cmd = discover_test_command(dest)
            self.assertEqual(cmd[:2], ["npm", "test"])
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_a_huge_package_json_is_not_read(self):
        from tools.diagnostics import discover_test_command

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "package.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        dest = Path(tempfile.mkdtemp(prefix="prometheus-npm-"))
        try:
            pkg = dest / "package.json"
            pkg.write_text(
                '{"scripts":{"test":"node KEEP' + ("A" * 80) + 'SECRET-TAIL"}}',
                encoding="utf-8",
            )
            before = pkg.read_bytes()
            with (
                patch("tools.diagnostics.shutil.which", return_value="npm"),
                patch("tools.diagnostics._PACKAGE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                cmd = discover_test_command(dest)
            after = pkg.read_bytes()
        finally:
            shutil.rmtree(dest, ignore_errors=True)
        self.assertNotEqual(cmd[:2], ["npm", "test"])
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", " ".join(cmd))

    def test_pytest_when_tests_dir(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-pyt-"))
        try:
            (dest / "tests").mkdir()
            (dest / "tests" / "test_a.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
            from tools.diagnostics import discover_test_command

            cmd = discover_test_command(dest)
            self.assertIn("pytest", " ".join(cmd))
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_a_test_path_outside_the_workspace_is_not_passed_through(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-pyt-"))
        try:
            (dest / "tests").mkdir()
            (dest / "tests" / "test_a.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
            from tools.diagnostics import discover_test_command

            outside = discover_test_command(dest, "../outside.py")
            absolute = discover_test_command(dest, "C:/Windows/win.ini")
            self.assertNotIn("outside.py", " ".join(outside))
            self.assertNotIn("win.ini", " ".join(absolute))
            self.assertNotIn("..", outside)
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_unittest_suite_skips_pytest(self):
        dest = Path(tempfile.mkdtemp(prefix="ada-ut-"))
        try:
            (dest / "tests").mkdir()
            (dest / "tests" / "test_a.py").write_text(
                "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            from tools.diagnostics import discover_test_command

            cmd = discover_test_command(dest)
            joined = " ".join(cmd)
            self.assertIn("unittest", joined)
            self.assertNotIn("pytest", joined)
            self.assertIn("-t", cmd)
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def test_pytest_style_still_runs(self):
        dest = Path(tempfile.mkdtemp(prefix="ada-pyt-run-"))
        try:
            (dest / "tests").mkdir()
            (dest / "tests" / "test_a.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
            out = score_workspace(dest)
            self.assertIn("pytest", out.get("command") or "")
            if not out.get("passed"):
                summary = out.get("summary") or ""
                # Hosted runners can inherit a polluted pytest plugin stack.
                if "INTERNALERROR" in summary or "pluggy" in summary:
                    self.skipTest("pytest score_workspace hit host plugin noise")
            self.assertTrue(out.get("passed"), out.get("summary"))
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestWarmUnittestRunner(unittest.TestCase):
    def _copy(self, src: Path, *, gold: bool) -> Path:
        work = Path(tempfile.mkdtemp(prefix="ada-warm-"))
        from tools.workspace_io import copy_tree

        copy_tree(src, work, ignore_names=frozenset({"gold", "__pycache__"}))
        if gold:
            apply_gold(src, work)
        return work

    def test_reuses_worker_without_stale_imports(self):
        item = next(entry for entry in SWE_FIXTURES if entry["id"] == "mean_bias")
        src = swe_fixture_path(item)
        trees: list[Path] = []
        try:
            buggy = self._copy(src, gold=False)
            fixed = self._copy(src, gold=True)
            buggy_again = self._copy(src, gold=False)
            trees.extend([buggy, fixed, buggy_again])
            first = score_workspace(buggy)
            second = score_workspace(fixed)
            third = score_workspace(buggy_again)
            self.assertFalse(first.get("passed"), first.get("summary"))
            self.assertTrue(second.get("passed"), second.get("summary"))
            self.assertFalse(third.get("passed"), third.get("summary"))
            self.assertIn("unittest", first.get("command") or "")
            self.assertIn("ZeroDivisionError", first.get("summary") or "")
        finally:
            for tree in trees:
                shutil.rmtree(tree, ignore_errors=True)

    def test_zero_collected_tests_do_not_pass(self):
        dest = Path(tempfile.mkdtemp(prefix="ada-empty-"))
        try:
            (dest / "tests").mkdir()
            (dest / "tests" / "test_empty.py").write_text(
                "import unittest\n\nclass T(unittest.TestCase):\n    pass\n",
                encoding="utf-8",
            )
            out = score_workspace(dest)
            self.assertFalse(out.get("passed"), out)
            self.assertIn("No tests ran", out.get("summary") or "")
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestChatPlan(unittest.TestCase):
    def test_set_and_read(self):
        dest = Path(tempfile.mkdtemp(prefix="prometheus-plan-"))
        try:
            with patch("memory.chat_log.chats_dir", return_value=dest):
                from memory.chat_log import create_new_chat, get_chat_meta, set_chat_plan

                cid = create_new_chat()
                set_chat_plan(cid, [{"id": "1", "status": "active", "text": "read tests"}])
                meta = get_chat_meta(cid)
                self.assertEqual(meta.get("plan")[0]["text"], "read tests")
        finally:
            shutil.rmtree(dest, ignore_errors=True)


class TestWorkspaceFileEdits(unittest.TestCase):
    def test_same_line_closer_is_extracted(self):
        from tools.workspace_file_edits import extract_workspace_file_edits

        text = "```prometheus-file:pkg/hello.py\nprint('hi')```\n"
        clean, edits = extract_workspace_file_edits(text)
        self.assertEqual(len(edits), 1, f"expected one edit, got {edits!r} clean={clean!r}")
        self.assertEqual(edits[0]["path"], "pkg/hello.py")
        self.assertIn("print('hi')", edits[0]["content"])

    def test_empty_file_fence_is_extracted(self):
        from tools.workspace_file_edits import extract_workspace_file_edits

        text = "```prometheus-file:empty.txt\n```\n"
        clean, edits = extract_workspace_file_edits(text)
        self.assertEqual(len(edits), 1, f"expected empty-file edit, got {edits!r} clean={clean!r}")
        self.assertEqual(edits[0]["path"], "empty.txt")

    def test_standard_fence_still_works(self):
        from tools.workspace_file_edits import extract_workspace_file_edits

        text = "```prometheus-file:a.py\nx = 1\n```\n"
        clean, edits = extract_workspace_file_edits(text)
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["path"], "a.py")
        self.assertIn("x = 1", edits[0]["content"])


class TestSlashCatalog(unittest.TestCase):
    def test_builtins_include_goal(self):
        from tools.slash_commands import catalog

        names = {c["name"] for c in catalog().get("builtins") or []}
        self.assertIn("goal", names)
        self.assertIn("undo", names)


class TestRejectedFinish(unittest.TestCase):
    def test_a_rejected_finish_does_not_copy_the_overlay(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-reject-"))
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "b.py").write_text("b = 1\n", encoding="utf-8")
            calls = iter(
                [
                    json.dumps({"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}),
                    json.dumps({"tool": "run_tests", "args": {}}),
                    json.dumps({"tool": "finish", "args": {"summary": "done"}}),
                ]
            )
            with (
                patch("agents.swe_loop._llm_json", side_effect=lambda *_a, **_k: next(calls)),
                patch("agents.swe_loop._CRITIC_RETRIES", 0),
                patch(
                    "agents.swe_loop.critic_evaluate",
                    return_value={"passed": False, "score": 0.1, "issues": ["rejected"]},
                ),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch.dict("os.environ", {"PROMETHEUS_CRITIC_HOLD": "1"}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": False, "summary": "FAILED test_a - AssertionError"}),
                patch("agents.swe_tools.run_python_tests", return_value={"passed": False, "summary": "FAILED test_a - AssertionError"}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.office_check.office_changed_reports", return_value=[]),
                patch("agents.execution_policy.deny_if_blocked", return_value=False),
                patch("agents.execution_policy.force_hitl", return_value=False),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            ):
                run_swe_loop("add a note", str(root), api_key="test", apply_writes=True, max_steps=4)
            self.assertFalse((root / "note.txt").exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_failed_office_check_does_not_finish_or_copy(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-office-"))
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            calls = {"n": 0}

            def llm(*_args, **_kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {"tool": "write_file", "args": {"path": "deck.pptx", "content": "not-a-deck"}}
                    )
                return json.dumps({"tool": "finish", "args": {"summary": "The deck is done."}})

            with (
                patch("agents.swe_loop._llm_json", side_effect=llm),
                patch("agents.swe_loop._CRITIC_RETRIES", 0),
                patch("agents.swe_loop.critic_evaluate", return_value={"passed": True, "score": 1, "issues": []}),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("agents.swe_tools.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("agents.swe_tools.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_tools.syntax_check_python", return_value={"ok": True}),
                patch(
                    "tools.office_check.office_changed_reports",
                    return_value=[{"ok": False, "path": "deck.pptx", "errors": ["not a presentation"]}],
                ),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("agents.execution_policy.deny_if_blocked", return_value=None),
                patch("agents.execution_policy.force_hitl", return_value=False),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            ):
                reply, tool = run_swe_loop("make a deck", str(root), api_key="test", apply_writes=True, max_steps=3)
            self.assertFalse((root / "deck.pptx").exists())
            self.assertIn("not done", reply.lower())
            payload = json.loads(tool["result"])
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["phase"], "failed")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_stopped_run_does_not_call_the_critic(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-stop-"))
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            calls = {"llm": 0, "stop": 0}

            def stop(_run_id):
                calls["stop"] += 1
                return "Stopped." if calls["llm"] else None

            def llm(*_args, **_kwargs):
                calls["llm"] += 1
                if calls["llm"] == 1:
                    return json.dumps(
                        {"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}
                    )
                raise AssertionError("critic or follow-up model started after stop")

            with (
                patch("agents.swe_loop._llm_json", side_effect=llm),
                patch("agents.run_control.stop_reason", side_effect=stop),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("agents.swe_tools.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("agents.swe_tools.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_tools.lsp_check_python", return_value={"ok": True}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.office_check.office_changed_reports", return_value=[]),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("agents.execution_policy.deny_if_blocked", return_value=None),
                patch("agents.execution_policy.force_hitl", return_value=False),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            ):
                reply, _tool = run_swe_loop(
                    "add a note",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=4,
                    control_run_id="swe-stop",
                )
            self.assertEqual(calls["llm"], 1)
            self.assertIn("Stopped.", reply)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_rejected_finish_with_green_tests_holds_by_default_f11(self):
        """F11 / TC-0272: critic reject + green syntax must not silently commit."""
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-reject-"))
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "b.py").write_text("b = 1\n", encoding="utf-8")
            calls = iter(
                [
                    json.dumps({"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}),
                    json.dumps({"tool": "run_tests", "args": {}}),
                    json.dumps({"tool": "finish", "args": {"summary": "done"}}),
                ]
            )
            with (
                patch("agents.swe_loop._llm_json", side_effect=lambda *_a, **_k: next(calls)),
                patch("agents.swe_loop._CRITIC_RETRIES", 0),
                patch(
                    "agents.swe_loop.critic_evaluate",
                    return_value={"passed": False, "score": 0.1, "issues": ["rejected"]},
                ),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.office_check.office_changed_reports", return_value=[]),
                patch("agents.execution_policy.deny_if_blocked", return_value=False),
                patch("agents.execution_policy.force_hitl", return_value=False),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
                patch("config.coding_engine_v2_enabled", return_value=False),
                patch.dict("os.environ", {"PROMETHEUS_CRITIC_SOFT_APPLY": "", "PROMETHEUS_CRITIC_HOLD": ""}, clear=False),
            ):
                reply, _meta = run_swe_loop("add a note", str(root), api_key="test", apply_writes=True, max_steps=4)
            self.assertFalse((root / "note.txt").exists())
            self.assertIn("held", reply.lower())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_reviewed_soft_apply_override_still_commits_qa73(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-reject-soft-"))
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "b.py").write_text("b = 1\n", encoding="utf-8")
            calls = iter(
                [
                    json.dumps({"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}),
                    json.dumps({"tool": "run_tests", "args": {}}),
                    json.dumps({"tool": "finish", "args": {"summary": "done"}}),
                ]
            )
            with (
                patch("agents.swe_loop._llm_json", side_effect=lambda *_a, **_k: next(calls)),
                patch("agents.swe_loop._CRITIC_RETRIES", 0),
                patch(
                    "agents.swe_loop.critic_evaluate",
                    return_value={"passed": False, "score": 0.1, "issues": ["rejected"]},
                ),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.office_check.office_changed_reports", return_value=[]),
                patch("agents.execution_policy.deny_if_blocked", return_value=False),
                patch("agents.execution_policy.force_hitl", return_value=False),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
                patch("config.coding_engine_v2_enabled", return_value=False),
                patch.dict("os.environ", {"PROMETHEUS_CRITIC_SOFT_APPLY": "1", "PROMETHEUS_CRITIC_HOLD": ""}, clear=False),
            ):
                reply, _meta = run_swe_loop("add a note", str(root), api_key="test", apply_writes=True, max_steps=4)
            self.assertTrue((root / "note.txt").exists())
            self.assertIn("/undo", reply)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_stopped_run_does_not_copy_the_overlay(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-stop-"))
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            calls = iter(
                [
                    json.dumps({"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}),
                    json.dumps({"tool": "run_tests", "args": {}}),
                    json.dumps({"tool": "finish", "args": {"summary": "done"}}),
                ]
            )
            with (
                patch("agents.swe_loop._llm_json", side_effect=lambda *_a, **_k: next(calls)),
                patch("agents.swe_loop._CRITIC_RETRIES", 0),
                patch(
                    "agents.swe_loop.critic_evaluate",
                    return_value={"passed": True, "score": 1, "issues": []},
                ),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.office_check.office_changed_reports", return_value=[]),
                patch("agents.execution_policy.deny_if_blocked", return_value=False),
                patch("agents.execution_policy.force_hitl", return_value=False),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
                patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            ):
                run_swe_loop(
                    "add a note",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=4,
                    control_run_id="run-stop",
                )
            self.assertFalse((root / "note.txt").exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_cancel_during_finish_does_not_copy_the_overlay(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-cancel-"))
        armed = {"on": False}

        def stop(_run_id):
            return "Stopped by user." if armed["on"] else None

        def critic(*_a, **_k):
            armed["on"] = True
            return {"passed": True, "score": 1.0, "issues": []}

        calls = iter(
            [
                json.dumps({"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}),
                json.dumps({"tool": "run_tests", "args": {}}),
                json.dumps({"tool": "finish", "args": {"summary": "done"}}),
            ]
        )
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "b.py").write_text("b = 1\n", encoding="utf-8")
            with (
                patch("agents.swe_loop._llm_json", side_effect=lambda *_a, **_k: next(calls)),
                patch("agents.swe_loop._CRITIC_RETRIES", 0),
                patch("agents.swe_loop.critic_evaluate", side_effect=critic),
                patch("agents.run_control.stop_reason", side_effect=stop),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.office_check.office_changed_reports", return_value=[]),
                patch("agents.execution_policy.deny_if_blocked", return_value=False),
                patch("agents.execution_policy.force_hitl", return_value=False),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            ):
                run_swe_loop(
                    "add a note",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=4,
                    control_run_id="run-cancel",
                )
            self.assertFalse((root / "note.txt").exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_stopped_finish_does_not_start_tests_or_the_critic(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-finish-stop-"))
        armed = {"on": False}

        def stop(_run_id):
            return "Stopped by user." if armed["on"] else None

        def dispatch(ws, tool, args, **kwargs):
            if tool == "finish":
                armed["on"] = True
                return {"ok": True, "summary": "done"}
            if tool == "write_file":
                ws.write(str(args.get("path") or "note.txt"), str(args.get("content") or "x\n"))
                return {"ok": True, "path": args.get("path")}
            raise AssertionError(tool)

        calls = iter(
            [
                json.dumps({"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}),
                json.dumps({"tool": "finish", "args": {"summary": "done"}}),
            ]
        )
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "b.py").write_text("b = 1\n", encoding="utf-8")
            with (
                patch("agents.swe_loop._llm_json", side_effect=lambda *_a, **_k: next(calls)),
                patch("agents.swe_loop.dispatch", side_effect=dispatch),
                patch("agents.run_control.stop_reason", side_effect=stop),
                patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("tests started after stop")),
                patch("agents.swe_loop.critic_evaluate", side_effect=AssertionError("critic started after stop")),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            ):
                reply, _meta = run_swe_loop(
                    "add a note",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=4,
                    control_run_id="finish-stop",
                )
            self.assertIn("Stopped by user.", reply)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_stopped_report_does_not_start_workspace_tests(self):
        from agents.swe_loop import run_swe_loop
        from tools.coding_harness import lookup_goal, report_only_goal

        goal = "run pytest and explain the output"
        self.assertTrue(report_only_goal(goal))
        self.assertFalse(lookup_goal(goal))
        root = Path(tempfile.mkdtemp(prefix="prometheus-report-stop-"))
        armed = {"on": False}

        def stop(_run_id):
            return "Stopped by user." if armed["on"] else None

        def office(_ws):
            armed["on"] = True
            return []

        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "b.py").write_text("b = 1\n", encoding="utf-8")
            with (
                patch(
                    "agents.swe_loop._llm_json",
                    return_value=json.dumps({"tool": "finish", "args": {"summary": "pytest would explain this"}}),
                ),
                patch("agents.run_control.stop_reason", side_effect=stop),
                patch("tools.office_check.office_changed_reports", side_effect=office),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("tests started after stop")),
                patch("agents.swe_tools.run_python_tests", side_effect=AssertionError("tests started after stop")),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            ):
                run_swe_loop(
                    goal,
                    str(root),
                    api_key="test",
                    apply_writes=False,
                    max_steps=3,
                    control_run_id="report-stop",
                )
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_capped_run_does_not_call_the_critic_model(self):
        from agents.swe_loop import critic_evaluate

        with (
            patch("agents.swe_loop._llm_json", side_effect=AssertionError("critic model started")),
            patch("agents.run_control.stop_reason", return_value="Stopped: token budget exceeded."),
        ):
            out = critic_evaluate(
                "k",
                "openai",
                "fix the parser",
                ["a.py"],
                {"passed": True},
                {"ok": True},
                "done",
                run_id="critic-cap",
            )
        self.assertFalse(out.get("passed"))
        self.assertIn("stopped", out.get("issues") or [])

    def test_the_critic_follow_up_is_billed(self):
        from agents.swe_loop import run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prometheus-bill-"))
        billed = {"n": 0}

        def bill(run_id, tin=0, tout=0):
            billed["n"] += 1
            billed["run"] = run_id
            return None

        calls = iter(
            [
                json.dumps({"tool": "write_file", "args": {"path": "note.txt", "content": "changed\n"}}),
                json.dumps({"tool": "finish", "args": {"summary": "done"}}),
                json.dumps({"tool": "finish", "args": {"summary": "still done"}}),
            ]
        )
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "b.py").write_text("b = 1\n", encoding="utf-8")
            with (
                patch("agents.swe_loop._llm_json", side_effect=lambda *_a, **_k: next(calls)),
                patch("agents.swe_loop.critic_evaluate", return_value={"passed": False, "score": 0.1, "issues": ["no"]}),
                patch("agents.run_control.add_tokens", side_effect=bill),
                patch("agents.run_control.stop_reason", return_value=None),
                patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True}),
                patch("tools.office_check.office_finish_block", return_value=None),
                patch("tools.office_check.office_changed_reports", return_value=[]),
                patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            ):
                run_swe_loop(
                    "add a note",
                    str(root),
                    api_key="test",
                    apply_writes=False,
                    max_steps=3,
                    control_run_id="bill-run",
                )
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertGreaterEqual(billed["n"], 1)
        self.assertEqual(billed["run"], "bill-run")

    def test_a_stopped_run_does_not_start_pytest(self):
        from tools.diagnostics import run_python_tests
        from tools.overlay_workspace import OverlayWorkspace

        root = Path(tempfile.mkdtemp(prefix="prometheus-stop-tests-"))
        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            with (
                patch("agents.run_control.stop_reason", return_value="Stopped by user."),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch(
                    "tools.win_subprocess.popen_hidden",
                    side_effect=AssertionError("pytest started after stop"),
                ),
            ):
                result = run_python_tests(
                    OverlayWorkspace(root),
                    run_id="pytest-stop",
                )
            self.assertTrue(result.get("skipped"))
            self.assertIn("Stopped", result.get("error") or "")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_stop_during_materialize_does_not_start_pytest(self):
        from tools.diagnostics import run_python_tests
        from tools.overlay_workspace import OverlayWorkspace

        root = Path(tempfile.mkdtemp(prefix="prometheus-stop-mid-tests-"))
        armed = {"v": False}

        def stop(_rid):
            return "Stopped by user." if armed["v"] else None

        def materialize(_self, dest, include_all=True):
            armed["v"] = True
            Path(dest).mkdir(parents=True, exist_ok=True)

        try:
            (root / "a.py").write_text("a = 1\n", encoding="utf-8")
            with (
                patch("agents.run_control.stop_reason", side_effect=stop),
                patch("agents.run_control.current_run_id", return_value="pytest-stop"),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch.object(OverlayWorkspace, "materialize", materialize),
                patch(
                    "tools.win_subprocess.popen_hidden",
                    side_effect=AssertionError("pytest started after stop"),
                ),
                patch(
                    "tools.diagnostics.subprocess.run",
                    side_effect=AssertionError("poetry started after stop"),
                ),
            ):
                result = run_python_tests(OverlayWorkspace(root), run_id="pytest-stop")
            self.assertTrue(result.get("skipped"), result)
            self.assertIn("Stopped", result.get("error") or "")
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


