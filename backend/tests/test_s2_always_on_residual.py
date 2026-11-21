"""S2 always-on residual oracles — chat exactly-once + unattended patch staging.

Closes the named residuals after simulated external zero-dupe:

1. Crash between chat append and outbox ``sent`` → reclaim → one chat line (OUT-01).
2. Unattended / schedule coding → stage for approval; live tree unchanged until approve.
3. Ambient unattended ``admit_coding_patch_write`` still denies live publish (F06).

Does **not** claim S2 Go (leap / Actions / live Google still open).
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


def _now() -> datetime:
    return datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)


class ChatLogExactlyOnceTests(unittest.TestCase):
    def test_crash_between_append_and_settle_delivers_once(self) -> None:
        """OUT-01: append succeeds, process dies before sent → reclaim → one pair."""
        from custom_agents import cycle
        from custom_agents.scheduler import _append_delivery
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir()
            with (
                patch("config.data_root", return_value=root),
                patch.object(cl, "chats_dir", return_value=chats),
                patch.object(cl, "_current_path", None),
            ):
                try:
                    from config import invalidate_chats_dir_cache

                    invalidate_chats_dir_cache()
                except Exception:
                    pass
                chat_id = cl.create_new_chat()
                agent = {
                    "id": "a1",
                    "chat_id": chat_id,
                    "outbox": [
                        {
                            "key": "build-digest",
                            "chat_id": chat_id,
                            "prompt": "Check the build",
                            "body": "One build failed.",
                            "status": "pending",
                        }
                    ],
                }
                # Stage → append (chat durable) → crash before settle.
                staged = cycle.stage_outbox(agent, now=_now())
                self.assertEqual(len(staged), 1)
                self.assertEqual(agent["outbox"][0]["status"], "sending")
                self.assertTrue(_append_delivery(staged[0]))
                # Crash: leave status=sending with an aged lease.
                agent["outbox"][0]["sending_at"] = (_now() - timedelta(minutes=3)).isoformat()

                data = cl._load(cl._chat_path(chat_id))
                msgs = [m for m in (data.get("messages") or []) if isinstance(m, dict)]
                assistants = [m for m in msgs if m.get("role") == "assistant"]
                self.assertEqual(len(assistants), 1)
                self.assertEqual(assistants[0].get("content"), "One build failed.")

                # Reclaim stale sending → pending, then retry delivery with same key.
                self.assertTrue(cycle.reclaim_outbox(agent, _now()))
                self.assertEqual(agent["outbox"][0]["status"], "pending")
                restaged = cycle.stage_outbox(agent, now=_now())
                self.assertTrue(_append_delivery(restaged[0]))
                cycle.settle_outbox(agent, sent_keys=["build-digest"], retry_keys=[])

                data2 = cl._load(cl._chat_path(chat_id))
                msgs2 = [m for m in (data2.get("messages") or []) if isinstance(m, dict)]
                assistants2 = [m for m in msgs2 if m.get("role") == "assistant"]
                users2 = [m for m in msgs2 if m.get("role") == "user"]
                self.assertEqual(len(assistants2), 1, msgs2)
                self.assertEqual(len(users2), 1, msgs2)
                self.assertEqual(agent["outbox"][0]["status"], "sent")

    def test_append_delivery_has_no_non_idempotent_fallback(self) -> None:
        import inspect

        from custom_agents import scheduler

        src = inspect.getsource(scheduler._append_delivery)
        self.assertNotIn("append_chat_log", src)
        self.assertIn("commit_turn_pair", src)
        self.assertIn("routine:", src)


class UnattendedPatchStagingTests(unittest.TestCase):
    def setUp(self) -> None:
        import agents.hitl as hitl
        from agents.execution_policy import reset_for_tests

        reset_for_tests()
        hitl._PENDING.clear()

    def tearDown(self) -> None:
        import agents.hitl as hitl
        from agents.execution_policy import reset_for_tests

        reset_for_tests()
        hitl._PENDING.clear()

    def test_ambient_unattended_write_is_denied_live_unchanged(self) -> None:
        from agents.execution_policy import unattended_scope
        from agents.unattended_patch import unattended_live_write_blocked

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "note.py"
            target.write_text("alpha = 1\n", encoding="utf-8")
            before = target.read_bytes()
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("config.get_run_mode", return_value="agent"),
                unattended_scope(True),
            ):
                out = unattended_live_write_blocked(str(root), "note.py", "alpha = 2\n")
            self.assertTrue(out.get("blocked") or out.get("receipt") == "AuthorizationDenied")
            self.assertEqual(out.get("receipt"), "AuthorizationDenied")
            self.assertTrue(out.get("unattended"))
            self.assertEqual(target.read_bytes(), before)

    def test_schedule_patch_stages_for_approval_live_unchanged(self) -> None:
        from agents.execution_policy import unattended_scope
        from agents.hitl import list_pending, resolve_approval
        from agents.unattended_patch import stage_unattended_coding_patch_for_approval

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "note.py"
            target.write_text("alpha = 1\n", encoding="utf-8")
            before = target.read_bytes()
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("config.get_run_mode", return_value="agent"),
                patch("config.data_root", return_value=root),
                unattended_scope(True),
            ):
                staged = stage_unattended_coding_patch_for_approval(
                    str(root),
                    "note.py",
                    "alpha = 2\n",
                    chat_id="c-s2",
                    mode="agent",
                )
            self.assertEqual(staged.get("receipt"), "UnattendedPatchStaged")
            self.assertEqual(staged.get("outcome"), "staged_for_approval")
            self.assertTrue(staged.get("pending_approval"))
            self.assertTrue(staged.get("live_unchanged"))
            self.assertEqual(target.read_bytes(), before)
            aid = str(staged.get("approval_id") or "")
            self.assertTrue(aid)
            pending = list_pending("c-s2")
            self.assertTrue(any(p.get("id") == aid for p in pending))

            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("config.get_run_mode", return_value="agent"),
                patch("config.data_root", return_value=root),
            ):
                resolved = resolve_approval(aid, True, chat_id="c-s2")
            self.assertTrue(resolved.get("ok"), resolved)
            self.assertEqual(target.read_text(encoding="utf-8"), "alpha = 2\n")

    def test_deny_without_approval_keeps_live_clean(self) -> None:
        from agents.execution_policy import unattended_scope
        from agents.hitl import resolve_approval
        from agents.unattended_patch import stage_unattended_coding_patch_for_approval

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "note.py"
            target.write_text("alpha = 1\n", encoding="utf-8")
            before = target.read_bytes()
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("config.get_run_mode", return_value="agent"),
                patch("config.data_root", return_value=root),
                unattended_scope(True),
            ):
                staged = stage_unattended_coding_patch_for_approval(
                    str(root),
                    "note.py",
                    "alpha = 9\n",
                    chat_id="c-deny",
                )
            aid = str(staged.get("approval_id") or "")
            with patch("config.data_root", return_value=root):
                denied = resolve_approval(aid, False, chat_id="c-deny")
            self.assertTrue(denied.get("ok"))
            self.assertEqual(denied.get("status"), "denied")
            self.assertEqual(target.read_bytes(), before)

    def test_stage_helper_requires_unattended_scope(self) -> None:
        from agents.unattended_patch import stage_unattended_coding_patch_for_approval

        with tempfile.TemporaryDirectory() as td:
            out = stage_unattended_coding_patch_for_approval(
                td, "x.py", "print(1)\n"
            )
        self.assertEqual(out.get("receipt"), "AuthorizationDenied")
        self.assertIn("unattended", str(out.get("error") or "").lower())


if __name__ == "__main__":
    unittest.main()
