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
            with patch("tools.remaining._DECISIONS_SCAN", 30), patch.object(Path, "open", wrapped):
                result = apply_handoff(root, {"DECISIONS.md": "KEEP\nNEW-LINE\n"})
            body = (root / "DECISIONS.md").read_bytes()
        self.assertIn("DECISIONS.md", result["written"])
        self.assertIn(b"NEW-LINE", body)
        self.assertEqual(body.count(b"KEEP"), 1)
        self.assertLessEqual(seen["n"], 30)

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

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "DECISIONS.md").write_text("use FastAPI and do not switch\n", encoding="utf-8")
            with patch("config.get_workspace_root", return_value=str(root)):
                prompts = {
                    name: route_system(name, f"{name} agent")
                    for name in ("shell", "finance", "desktop", "coding", "explore", "prometheus", "google", "swe", "chat")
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


if __name__ == "__main__":
    unittest.main()
