"""Decisions, plan names, hooks, parked runs, and the issue queue."""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("PROMETHEUS_PATCH_PIPELINE_V2", "1")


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
            with patch("agents.execution_policy.get_run_mode", return_value="agent"):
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

    def test_absolute_write_cannot_replace_decisions(self):
        from tools.workspace_io import write_file, write_file_raw

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "DECISIONS.md"
            target.write_text("keep the first line\n", encoding="utf-8")
            absolute = str(target)
            with (
                patch("tools.workspace_io._root", return_value=root),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                written = write_file(absolute, "gone\n")
                raw = write_file_raw(absolute, "gone\n")
                self.assertFalse(written.get("ok"))
                self.assertIn("append-only", written.get("error") or "")
                self.assertFalse(raw.get("ok"))
                self.assertIn("append-only", raw.get("error") or "")
                self.assertEqual(target.read_text(encoding="utf-8"), "keep the first line\n")
                folded = write_file(str(root / "decisions.md"), "gone\n")
                self.assertFalse(folded.get("ok"), folded)
                self.assertEqual(target.read_text(encoding="utf-8"), "keep the first line\n")

    def test_handoff_cannot_replace_decisions_by_another_spelling(self):
        from tools.remaining import apply_handoff

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "DECISIONS.md"
            target.write_text("keep the first line\n", encoding="utf-8")
            with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                result = apply_handoff(root, {"decisions.md": "gone\n"})
            body = target.read_text(encoding="utf-8")
        self.assertIn("decisions.md", result.get("written") or [])
        self.assertIn("keep the first line", body)
        self.assertNotIn("gone", body.split("keep the first line")[0])

    def test_folded_decision_paths_do_not_replace_the_log(self):
        import json

        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.workspace_io import write_file, write_file_raw

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "DECISIONS.md"
            target.write_text("keep the first line\n", encoding="utf-8")
            folded = (
                "DECISIONS.md/",
                "DECISIONS.md/.",
                "notes/../DECISIONS.md",
                "decisions.md/../DECISIONS.md",
            )
            with (
                patch("tools.workspace_io._root", return_value=root),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                for path in folded:
                    written = write_file(path, "gone\n")
                    raw = write_file_raw(path, "gone\n")
                    self.assertFalse(written.get("ok"), (path, written))
                    self.assertFalse(raw.get("ok"), (path, raw))
                    self.assertIn("append-only", (written.get("error") or "") + (raw.get("error") or ""))
            self.assertEqual(target.read_text(encoding="utf-8"), "keep the first line\n")
            notebook = {
                "nbformat": 4,
                "nbformat_minor": 5,
                "cells": [{"cell_type": "markdown", "source": "keep the first line\n"}],
            }
            target.write_text(json.dumps(notebook), encoding="utf-8")
            edited = dispatch(
                OverlayWorkspace(str(root)),
                "edit_notebook",
                {"path": "DECISIONS.md/", "index": 0, "source": "gone"},
                run_id="r",
                plan=[],
                allow_writes=True,
            )
            self.assertFalse(edited.get("ok"), edited)
            self.assertIn("append-only", edited.get("error") or "")
            self.assertIn("keep the first line", target.read_text(encoding="utf-8"))

    def test_a_long_decisions_file_is_scanned_from_the_end(self):
        from tools.remaining import apply_handoff

        seen = {"n": 0}
        real_open = Path.open

        class _Cap:
            def __init__(self, raw):
                self.raw = raw

            def read(self, n=-1):
                data = self.raw.read(n)
                seen["n"] += len(data)
                return data

            def seek(self, *args, **kwargs):
                return self.raw.seek(*args, **kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name == "DECISIONS.md" and "w" not in str(args[0] if args else kwargs.get("mode", "r")) and "a" not in str(
                args[0] if args else kwargs.get("mode", "r")
            ):
                return _Cap(raw)
            return raw

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "DECISIONS.md").write_bytes(b"SECRET-TAIL\n" + b"A" * 100 + b"\nKEEP\n")
            with (
                patch("tools.remaining._DECISIONS_SCAN", 30),
                patch.object(Path, "open", wrapped),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                result = apply_handoff(root, {"DECISIONS.md": "KEEP\nNEW-LINE\n"})
            body = (root / "DECISIONS.md").read_bytes()
        self.assertIn("DECISIONS.md", result["written"])
        self.assertIn(b"NEW-LINE", body)
        self.assertEqual(body.count(b"KEEP"), 1)
        self.assertLessEqual(seen["n"], 30)

    def test_ask_mode_does_not_apply_a_handoff(self):
        from tools.remaining import apply_handoff

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("print(1)\n", encoding="utf-8")
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                result = apply_handoff(root, {"app.py": "print(2)\n"})
            self.assertTrue(result.get("blocked"))
            self.assertEqual((root / "app.py").read_text(encoding="utf-8"), "print(1)\n")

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

    def test_plan_name_stops_before_the_tail(self):
        from tools.product_asks import plan_file_name

        seen = {"n": 0}
        real_open = Path.open

        class _Cap:
            def __init__(self, raw):
                self.raw = raw

            def read(self, n=-1):
                data = self.raw.read(n)
                seen["n"] = max(seen["n"], len(data))
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name == "plan-name":
                return _Cap(raw)
            return raw

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            (root / ".prometheus" / "plan-name").write_text(
                "ROADMAP.md\n" + ("A" * 80) + "SECRET-TAIL\n",
                encoding="utf-8",
            )
            with patch("tools.product_asks._PLAN_NAME_MAX", 40), patch.object(Path, "open", wrapped):
                name = plan_file_name(root)
        self.assertEqual(name, "ROADMAP.md")
        self.assertLessEqual(seen["n"], 40)

    def test_every_agent_prompt_includes_the_decision_log(self):
        from harness.store import route_system
        from tools.product_asks import with_decisions

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "data"
            data.mkdir()
            (root / "DECISIONS.md").write_text("use FastAPI and do not switch\n", encoding="utf-8")
            os.environ["PROMETHEUS_DATA_DIR"] = str(data)
            try:
                with patch("config.get_workspace_root", return_value=str(root)):
                    # Use real-length fallbacks so a buggy write cannot plant
                    # `{name} agent` stubs into any shared harness tree.
                    prompts = {
                        name: route_system(
                            name,
                            f"You are Prometheus's {name} agent. Answer clearly and keep the decision log.",
                        )
                        for name in (
                            "shell",
                            "finance",
                            "desktop",
                            "coding",
                            "explore",
                            "prometheus",
                            "google",
                            "swe",
                            "chat",
                        )
                    }
                    critic = with_decisions("You are a strict code critic.")
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous
            # Fixture must not leave pollution under the temp data dir either.
            system = data / "harness" / "system"
            if system.is_dir():
                for path in system.glob("*.md"):
                    body = path.read_text(encoding="utf-8")
                    self.assertNotRegex(body, rf"(?i)^{re.escape(path.stem)} agent\s*$")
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

    def test_a_broken_hooks_file_waits(self):
        from tools.product_asks import consult_hook

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            (root / ".prometheus" / "hooks.json").write_text("{", encoding="utf-8")
            hook = consult_hook(root, "write_file", {"path": "a.py"})
        self.assertTrue(hook["ask"])
        self.assertEqual(hook["args"]["path"], "a.py")

    def test_a_large_hooks_file_waits_without_reading(self):
        from tools.product_asks import consult_hook

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "hooks.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            (root / ".prometheus" / "hooks.json").write_text(
                json.dumps([{"tool": "write_file", "set": {"reason": "SECRET-TAIL"}}]) + ("A" * 80),
                encoding="utf-8",
            )
            with patch("tools.product_asks._HOOKS_MAX", 40), patch.object(Path, "open", wrapped):
                hook = consult_hook(root, "write_file", {"path": "a.py"})
        self.assertTrue(hook["ask"])
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(hook))
        self.assertEqual(hook["args"]["path"], "a.py")
        self.assertNotIn("reason", hook["args"])

    def test_a_huge_hooks_file_is_not_rewritten(self):
        from tools.product_asks import add_hook

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "hooks.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            path = root / ".prometheus" / "hooks.json"
            path.write_text('[{"tool":"write_file","set":{"reason":"SECRET-TAIL"}}]' + ("A" * 80), encoding="utf-8")
            before = path.read_bytes()
            with patch("tools.product_asks._HOOKS_MAX", 40), patch.object(Path, "open", wrapped):
                added = add_hook(root, "shell", ask=True)
            self.assertFalse(added["ok"])
            self.assertEqual(reads, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("SECRET-TAIL", str(added))
            small = root / "plain"
            small.mkdir()
            (small / ".prometheus").mkdir()
            short = add_hook(small, "shell", ask=True, hint="confirm")
            saved = json.loads((small / ".prometheus" / "hooks.json").read_text(encoding="utf-8"))
        self.assertTrue(short["ok"])
        self.assertEqual(saved[0]["tool"], "shell")
        self.assertTrue(saved[0]["ask"])

    def test_a_corrupt_hooks_file_is_not_replaced(self):
        from tools.product_asks import add_hook

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            path = root / ".prometheus" / "hooks.json"
            original = b'[{"tool":"shell","ask":true}]TRAILING'
            path.write_bytes(original)
            added = add_hook(root, "write_file", ask=True)
            self.assertFalse(added["ok"])
            self.assertIn("could not be read", added.get("error") or "")
            self.assertEqual(path.read_bytes(), original)

    def test_a_huge_pending_hook_is_not_loaded(self):
        from tools.product_asks import save_hook_pending, take_hook_pending

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "hook-pending.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".prometheus").mkdir()
            path = root / ".prometheus" / "hook-pending.json"
            path.write_text(
                '{"tool":"write_file","args":{"content":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}}',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with patch("tools.product_asks._HOOK_PENDING_MAX", 40), patch.object(Path, "open", wrapped):
                pending = take_hook_pending(root)
                save_hook_pending(root, "write_file", {"content": "KEEP" + ("A" * 80) + "SECRET-TAIL"})
            self.assertIsNone(pending)
            self.assertEqual(reads, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("SECRET-TAIL", str(pending))
            path.write_text('{"tool":"shell","args":{"command":"dir"}}', encoding="utf-8")
            taken = take_hook_pending(root)
            self.assertEqual(taken["tool"], "shell")
            self.assertFalse(path.exists())
            save_hook_pending(root, "shell", {"command": "echo hi"})
            self.assertTrue(path.is_file())

    def test_park_then_take_when_due(self):
        from tools.product_asks import park_prompt, take_due_parked

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.product_asks._park_dir", return_value=Path(td)):
                parked = park_prompt("chat1", "finish the rename", delay_sec=10)
                self.assertEqual(take_due_parked(parked["resume_at"] - 5), [])
                due = take_due_parked(parked["resume_at"] + 1)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["prompt"], "finish the rename")

    def test_a_huge_parked_prompt_is_not_loaded(self):
        from tools.product_asks import take_due_parked

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name.startswith("park_") and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "park_big.json"
            path.write_text(
                json.dumps({"id": "park_big", "chat_id": "c", "prompt": "KEEP" + ("A" * 80) + "SECRET-TAIL", "resume_at": 1}),
                encoding="utf-8",
            )
            with (
                patch("tools.product_asks._park_dir", return_value=root),
                patch("tools.product_asks._PARK_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                due = take_due_parked(10**12)
            self.assertEqual(due, [])
            self.assertEqual(reads, [])
            self.assertFalse(path.exists())

    def test_a_huge_webhook_file_is_not_loaded(self):
        from tools.product_asks import accept_webhook

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name.startswith("wh_") and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "wh_tok.json"
            path.write_text(
                json.dumps({"token": "tok", "chat_id": "c", "prompt": "KEEP" + ("A" * 80) + "SECRET-TAIL"}),
                encoding="utf-8",
            )
            with (
                patch("tools.product_asks._hook_dir", return_value=root),
                patch("tools.product_asks._WEBHOOK_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                result = accept_webhook("tok", "build 9")
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "unreadable webhook")
            self.assertEqual(reads, [])
            self.assertNotIn("SECRET-TAIL", str(result))
            self.assertTrue(path.exists())

    def test_webhook_token_cannot_escape_the_hook_directory(self):
        from tools.product_asks import accept_webhook, is_webhook_wake_path

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            secret = root / "secret.json"
            secret.write_text(
                json.dumps({"token": "x", "chat_id": "c", "prompt": "PWNED"}),
                encoding="utf-8",
            )
            (root / "automation").mkdir()
            token = "\\..\\..\\secret"
            self.assertFalse(is_webhook_wake_path("/automation/webhooks/" + token, "POST"))
            with (
                patch("config.data_root", return_value=root),
                patch("tools.product_asks._park_dir", return_value=root / "parked"),
            ):
                escaped = accept_webhook(token, "hi")
                slashes = accept_webhook("/../../secret", "hi")
            self.assertFalse(escaped["ok"])
            self.assertFalse(slashes["ok"])
            self.assertFalse((root / "parked").exists())
            self.assertEqual(json.loads(secret.read_text(encoding="utf-8"))["prompt"], "PWNED")

    def test_queue_keeps_order(self):
        from tools.product_asks import enqueue_issues, list_issue_queue

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "issue-queue.json"
            with patch("tools.product_asks._queue_path", return_value=path):
                enqueue_issues(["fix login", "fix logout"])
                items = list_issue_queue()
        self.assertEqual([item["text"] for item in items], ["fix login", "fix logout"])
        self.assertTrue(all(item["status"] == "queued" for item in items))

    def test_a_huge_issue_queue_is_not_loaded(self):
        from tools.product_asks import enqueue_issues, list_issue_queue

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "issue-queue.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "issue-queue.json"
            path.write_text('[{"id":"q_1","text":"KEEP' + ("A" * 80) + 'SECRET-TAIL","status":"queued"}]', encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            with (
                patch("tools.product_asks._queue_path", return_value=path),
                patch("tools.product_asks._QUEUE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                listed = list_issue_queue()
                added = enqueue_issues(["fix login"])
            self.assertEqual(listed, [])
            self.assertFalse(added["ok"])
            self.assertEqual(reads, [])
            self.assertEqual(path.read_text(encoding="utf-8"), before)
            self.assertNotIn("SECRET-TAIL", str(listed) + str(added))

    def test_a_corrupt_issue_queue_is_not_replaced(self):
        from tools.product_asks import enqueue_issues

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "issue-queue.json"
            original = b'[{"id":"q1","text":"keep","status":"queued"}]TRAILING'
            path.write_bytes(original)
            with patch("tools.product_asks._queue_path", return_value=path):
                added = enqueue_issues(["new bug"])
            self.assertFalse(added["ok"])
            self.assertIn("could not be read", added.get("error") or "")
            self.assertEqual(path.read_bytes(), original)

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
            with (
                patch("tools.artifact_store.write_artifact", return_value={"ok": True}),
                patch("memory.chat_log.set_chat_plan"),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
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

    def test_ask_mode_does_not_write_the_plan_file(self):
        from agents.run_control import set_current_ids, start_run
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        rec = start_run(chat_id="c-plan-ask")
        set_current_ids(run_id=rec["run_id"], chat_id="c-plan-ask")
        with tempfile.TemporaryDirectory() as td:
            workspace = OverlayWorkspace(Path(td))
            with (
                patch("tools.artifact_store.write_artifact", return_value={"ok": True}),
                patch("memory.chat_log.set_chat_plan"),
                patch("agents.execution_policy.get_run_mode", return_value="ask"),
            ):
                out = dispatch(
                    workspace,
                    "update_plan",
                    {"items": [{"id": "1", "status": "active", "text": "look only"}]},
                    run_id=rec["run_id"],
                    plan=[],
                )
            self.assertTrue(out.get("ok"), out)
            self.assertFalse((Path(td) / "PLAN.md").exists())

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


class DecisionAliasTests(unittest.TestCase):
    """Windows stores several spellings as the one append-only log."""

    def _short_name(self, path: Path) -> str:
        if __import__("os").name != "nt":
            return ""
        import ctypes
        from ctypes import wintypes

        get_short = ctypes.windll.kernel32.GetShortPathNameW
        get_short.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        get_short.restype = wintypes.DWORD
        buf = ctypes.create_unicode_buffer(32768)
        n = get_short(str(path), buf, len(buf))
        if not n:
            return ""
        return Path(buf.value).name

    def test_aliases_do_not_replace_or_unlink_the_log(self):
        from agents.run_control import record_checkpoint, restore_checkpoint, undo_files_since
        from agents.swe_tools import dispatch
        from tools.coding_harness import direct_edit
        from tools.overlay_workspace import OverlayWorkspace
        from tools.product_asks import decisions_rewrite_reason
        from tools.artifact_store import write_artifact
        from tools.coding_scope import restore_outside_file
        from tools.product_wave2 import edit_notebook_cell
        from tools.remaining import apply_handoff
        from tools.shell_side_effects import restore_shell_files_payload
        from tools.workspace_io import write_file, write_file_raw

        spellings = (
            "decisions.md",
            "Decisions.md",
            "foo/../DECISIONS.md",
            "DECISIONS.md/",
            "DECISIONS.md/.",
            "DECISIONS.md.",
            "DECISIONS.md ",
            "notes/../DECISIONS.md.",
        )
        for spelling in spellings:
            self.assertIsNotNone(decisions_rewrite_reason(spelling), spelling)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir()
            target = root / "DECISIONS.md"
            notebook = {
                "nbformat": 4,
                "nbformat_minor": 5,
                "cells": [{"cell_type": "markdown", "metadata": {}, "source": ["keep the first line\n"]}],
            }
            target.write_text(json.dumps(notebook), encoding="utf-8")
            original = target.read_text(encoding="utf-8")
            short = self._short_name(target)
            # 8.3 TEMP leaves (DECISI~1.MD) often escape the patched workspace
            # root on Actions; keep them out of restore/undo payloads.
            short_safe = bool(short) and "~" not in short and short.casefold() != "decisions.md"
            aliases = [
                "decisions.md",
                "Decisions.md",
                "DECISIONS.md.",
                "DECISIONS.md/",
                "notes/../DECISIONS.md",
                "DECISIONS.md::$DATA",
            ]
            if short_safe:
                aliases.append(short)
            with (
                patch("tools.workspace_io._root", return_value=root),
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
                patch("config.get_workspace_root", return_value=str(root)),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("agents.execution_policy.deny_if_blocked", return_value=None),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("agents.run_control.chats_dir", return_value=chats),
            ):
                for alias in aliases:
                    written = write_file(alias, "gone\n")
                    raw = write_file_raw(alias, "gone\n")
                    self.assertFalse(written.get("ok"), (alias, written))
                    self.assertFalse(raw.get("ok"), (alias, raw))
                    err = (written.get("error") or "") + (raw.get("error") or "")
                    # ADS / 8.3 TEMP spellings can miss the workspace root patch
                    # and fail closed as an escape instead of append-only.
                    if "escapes" in err.lower() and (
                        (short_safe and alias == short) or "::$" in alias
                    ):
                        self.assertEqual(target.read_text(encoding="utf-8"), original, alias)
                        continue
                    self.assertIn("append-only", err, alias)
                    self.assertEqual(target.read_text(encoding="utf-8"), original, alias)
                link = root / "alias.md"
                try:
                    os.link(target, link)
                except OSError:
                    link = None
                if link is not None:
                    linked_edit = edit_notebook_cell(link, 0, "gone")
                    self.assertFalse(linked_edit.get("ok"), linked_edit)
                    linked_write = write_file("alias.md", "gone\n")
                    self.assertFalse(linked_write.get("ok"), linked_write)
                    self.assertEqual(target.read_text(encoding="utf-8"), original)
                edited = edit_notebook_cell(root / "DECISIONS.md.", 0, "gone")
                self.assertFalse(edited.get("ok"), edited)
                dispatched = dispatch(
                    OverlayWorkspace(str(root)),
                    "edit_notebook",
                    {"path": "Decisions.md", "index": 0, "source": "gone"},
                    run_id="r",
                    plan=[],
                    allow_writes=True,
                )
                self.assertFalse(dispatched.get("ok"), dispatched)
                if short_safe:
                    short_edit = dispatch(
                        OverlayWorkspace(str(root)),
                        "edit_notebook",
                        {"path": short, "index": 0, "source": "gone"},
                        run_id="r",
                        plan=[],
                        allow_writes=True,
                    )
                    self.assertFalse(short_edit.get("ok"), short_edit)
                direct = direct_edit("replace `keep the first line` with `gone` in DECISIONS.md", root)
                self.assertFalse(direct.get("ok"), direct)
                self.assertIn("append-only", direct.get("error") or "")
                ws = OverlayWorkspace(str(root))
                ws.files["DECISIONS.md"] = "gone\n"
                ws.files["DECISIONS.md."] = "gone\n"
                ws.deleted.add("Decisions.md")
                if short_safe:
                    ws.files[short] = "gone\n"
                    ws.deleted.add(short)
                self.assertEqual(ws.apply_to_root(), [])
                blocked_write = ws.write("DECISIONS.md.", "gone\n")
                self.assertFalse(blocked_write.get("ok"), blocked_write)
                rec = record_checkpoint(
                    "run-decisions",
                    kind="overlay_turn",
                    summary="wipe the log",
                    payload={
                        "DECISIONS.md": {"before": "", "after": "gone\n"},
                        "DECISIONS.md.": {"before": "", "after": "gone\n", "deleted": True},
                        **({short: {"before": "", "after": "gone\n"}} if short_safe else {}),
                    },
                )
                self.assertTrue(rec and rec.get("id"))
                restored = restore_checkpoint(rec["id"])
                self.assertTrue(restored.get("ok"), restored)
                self.assertNotIn("DECISIONS.md", restored.get("restored") or [])
                undo = undo_files_since(0, apply=True)
                self.assertTrue(undo.get("ok"), undo)
                self.assertNotIn("DECISIONS.md", undo.get("restored") or [])
                shell = restore_shell_files_payload(
                    {"files": {"DECISIONS.md": {"before": None, "existed": False}, "DECISIONS.md.": {"before": "gone\n", "existed": True}}}
                )
                self.assertNotIn("DECISIONS.md", shell.get("restored") or [])
                if link is not None:
                    prom = root / ".prometheus"
                    prom.mkdir(exist_ok=True)
                    (prom / "plan-name").write_text("alias.md\n", encoding="utf-8")
                    with (
                        patch("tools.artifact_store.write_artifact", return_value={"ok": True}),
                        patch("memory.chat_log.set_chat_plan"),
                    ):
                        planned = dispatch(
                            OverlayWorkspace(str(root)),
                            "update_plan",
                            {"items": [{"id": "1", "status": "pending", "text": "WIPED the log"}]},
                            run_id="r",
                            plan=[],
                            allow_writes=True,
                        )
                    self.assertTrue(planned.get("ok"), planned)
                    outside = Path(tempfile.mkdtemp())
                    self.addCleanup(lambda path=outside: __import__("shutil").rmtree(path, ignore_errors=True))
                    outside_link = outside / "alias.md"
                    os.link(target, outside_link)
                    outside_write = write_file_raw(str(outside_link), "WIPED-OUT\n")
                    self.assertFalse(outside_write.get("ok"), outside_write)
                    self.assertIn("append-only", outside_write.get("error") or "")
                    restored_outside = restore_outside_file(str(outside_link), "WIPED-RESTORE\n")
                    self.assertFalse(restored_outside.get("ok"), restored_outside)
                    self.assertIn("append-only", restored_outside.get("error") or "")
                    art = root / "prometheus-artifacts"
                    art.mkdir()
                    os.link(target, art / "alias.md")
                    with patch("tools.artifact_store.data_root", return_value=root):
                        saved = write_artifact("alias.md", "WIPED-ART\n", kind="plan")
                    self.assertFalse(saved.get("ok"), saved)
                    self.assertIn("append-only", saved.get("error") or "")
                self.assertEqual(target.read_text(encoding="utf-8"), original)
                handed_files = {"DECISIONS.md.": "gone\n", "Decisions.md": "gone\n"}
                if link is not None:
                    handed_files["alias.md"] = "WIPED\n"
                handed = apply_handoff(root, handed_files)
                self.assertTrue(handed.get("ok"), handed)
                body = target.read_text(encoding="utf-8")
                self.assertTrue(body.startswith(original[:40]), body[:80])
                self.assertIn("keep the first line", body)
                self.assertFalse(body.startswith("gone"))
                if link is not None:
                    self.assertNotIn("WIPED", body)
                    self.assertNotIn("alias.md", handed.get("written") or [])
                    self.assertIn("alias.md", handed.get("skipped") or [])
            self.assertTrue(target.is_file())


if __name__ == "__main__":
    unittest.main()
