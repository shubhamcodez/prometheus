"""Defects in HITL resume, custom-agent routines, and Google send/delete flags."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


class ResumeAndRoutineTests(unittest.TestCase):
    def test_approval_pause_stays_blocked_and_resumes(self):
        from agents.router import classify_specialist_outcome
        from agents.tasks import remaining_plan

        payload = json.dumps(
            {"ok": False, "pending_approval": True, "error": "Awaiting user confirmation before running this command."}
        )
        status = classify_specialist_outcome(
            "shell",
            "**Shell task**\n\nPaused for confirmation: `rm notes.txt`",
            {"name": "shell", "result": payload},
        )
        self.assertEqual(status, "blocked")
        leftover = remaining_plan(
            {
                "goal": "clean notes",
                "plan": [
                    {"agent": "shell", "goal": "rm notes.txt", "status": "blocked"},
                    {"agent": "coding", "goal": "edit readme", "status": "pending"},
                    {"agent": "finance", "goal": "done already", "status": "complete"},
                ],
            }
        )
        self.assertEqual([step["agent"] for step in leftover], ["shell", "coding"])

    def test_a_skill_step_without_an_agent_still_resumes(self):
        from agents.tasks import remaining_plan

        leftover = remaining_plan(
            {
                "goal": "write the recap",
                "plan": [
                    {"skill": "handoff", "goal": "Write the recap", "status": "pending"},
                    {"goal": "missing a runtime", "status": "pending"},
                    {"agent": "coding", "goal": "done", "status": "complete"},
                ],
            }
        )
        self.assertEqual([step["skill"] for step in leftover], ["handoff"])
        self.assertEqual(leftover[0]["goal"], "Write the recap")

    def test_a_skill_only_step_stays_on_resume(self):
        from agents.router import apply_supervisor_gates
        from agents.tasks import remaining_plan

        leftover = remaining_plan(
            {
                "goal": "fix the report",
                "plan": [
                    {"skill": "code-task", "goal": "fix the failing test", "status": "pending"},
                    {"agent": "shell", "goal": "run the suite", "status": "pending"},
                    {"skill": "office-files", "goal": "write the memo", "status": "complete"},
                ],
            }
        )
        self.assertEqual(
            [step.get("skill") or step.get("agent") for step in leftover],
            ["code-task", "shell"],
        )
        decision = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"agent": "coding", "goal": "fresh plan"}]},
            resume_agents=leftover,
            mode="agent",
        )
        self.assertTrue(decision.get("run_agent"))
        self.assertEqual(decision["agents"][0].get("skill"), "code-task")
        self.assertEqual(decision["agents"][0].get("goal"), "fix the failing test")

    def test_a_blocked_step_marks_the_task_blocked(self):
        from agents.tasks import create_task, sync_from_agent_state

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("agents.hitl.list_pending", return_value=[]),
            ):
                create_task(
                    run_id="run1",
                    plan=[{"status": "active", "agent": "shell", "goal": "rm notes"}],
                )
                updated = sync_from_agent_state(
                    {
                        "run_id": "run1",
                        "chat_id": "",
                        "plan": [{"status": "blocked", "agent": "shell", "goal": "rm notes"}],
                        "findings": [],
                        "errors": [],
                    }
                )
        self.assertEqual(updated["status"], "blocked")

    def test_failed_shell_is_still_an_error(self):
        from agents.router import classify_specialist_outcome

        status = classify_specialist_outcome(
            "shell",
            "**Shell task** failed to finish",
            {"name": "shell", "result": '{"ok": false, "error": "timeout"}'},
        )
        self.assertEqual(status, "error")

    def test_a_success_that_mentions_failed_stays_complete(self):
        from agents.router import classify_specialist_outcome

        status = classify_specialist_outcome(
            "coding",
            "edited the file",
            {"name": "coding", "result": "The earlier deploy failed. This edit is saved."},
        )
        self.assertEqual(status, "complete")

    def test_continue_routine_uses_the_open_chat_and_cannot_send_or_click(self):
        from custom_agents import scheduler

        captured = {}

        class _Graph:
            async def ainvoke(self, state, config=None):
                captured["state"] = state
                return {"reply": "checked"}

        agent = {
            "id": "a1",
            "chat_id": "agent-chat",
            "tools": ["google", "desktop", "send", "delete", "coding"],
            "skills": [],
            "routines": [
                {
                    "id": "r1",
                    "prompt": "morning digest",
                    "run_mode": "continue",
                    "enabled": True,
                    "respect_quiet_hours": True,
                    "schedule": {"kind": "daily", "time": "08:00"},
                }
            ],
        }
        with (
            patch("custom_agents.store.get_agent", return_value=agent),
            patch("custom_agents.store.save_agent", side_effect=lambda item: item),
            patch("config.in_quiet_hours", return_value=False),
            patch("config.get_llm_api_key", return_value="k"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("memory.chat_log.get_current_chat_id", return_value="live-chat"),
            patch("memory.chat_log.append_chat_log"),
            patch("custom_agents.context.build_agent_system_prompt", return_value="system"),
            patch("agents.router.create_router_graph", return_value=_Graph()),
        ):
            out = asyncio.run(scheduler.execute_routine("a1", "r1"))
        self.assertEqual(out["status"], "ok")
        self.assertEqual(captured["state"]["chat_id"], "live-chat")
        self.assertEqual(captured["state"]["custom_agent_tools"], ["google"])

    def test_quiet_hours_hold_until_the_window_ends(self):
        from custom_agents import scheduler

        end = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)
        agent = {
            "id": "a1",
            "chat_id": "agent-chat",
            "tools": [],
            "routines": [
                {
                    "id": "r1",
                    "prompt": "digest",
                    "enabled": True,
                    "respect_quiet_hours": True,
                    "schedule": {"kind": "daily", "time": "08:00", "weekdays": [0, 1, 2, 3, 4]},
                    "next_run_at": "2020-01-01T00:00:00+00:00",
                }
            ],
        }
        saved = {}

        def _save(item):
            saved["agent"] = item
            return item

        with (
            patch("custom_agents.store.get_agent", return_value=agent),
            patch("custom_agents.store.save_agent", side_effect=_save),
            patch("config.in_quiet_hours", return_value=True),
            patch("custom_agents.schedule.quiet_hours_end", return_value=end),
        ):
            out = asyncio.run(scheduler.execute_routine("a1", "r1"))
        self.assertEqual(out["status"], "quiet_hours")
        self.assertEqual(saved["agent"]["routines"][0]["next_run_at"], end.isoformat())
        self.assertEqual(saved["agent"]["routines"][0]["last_status"], "quiet_hours")

    def test_custom_agent_send_and_delete_flags(self):
        from agents.hitl import maybe_gate_google

        ran = []

        def _run():
            ran.append("sent")
            return {"ok": True}

        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.hitl.get_autonomy_level", return_value="gated"),
            patch("agents.hitl.enqueue_approval", return_value={"id": "ap1"}) as queued,
        ):
            blocked = maybe_gate_google(
                "gmail_send",
                {"to": "a@b.c", "subject": "hi", "body": "x"},
                execute=_run,
                custom_agent_tools=["google"],
            )
            deleted = maybe_gate_google(
                "event_delete",
                {"event_id": "e1"},
                execute=_run,
                custom_agent_tools=["google", "send"],
            )
            allowed = maybe_gate_google(
                "gmail_send",
                {"to": "a@b.c", "subject": "hi", "body": "x"},
                execute=_run,
                custom_agent_tools=["google", "send"],
            )
        self.assertTrue(blocked.get("blocked"))
        self.assertIn("send", blocked.get("error") or "")
        self.assertTrue(deleted.get("blocked"))
        self.assertIn("delete", deleted.get("error") or "")
        self.assertTrue(allowed.get("pending_approval"))
        self.assertFalse(ran)
        queued.assert_called_once()

    def test_finance_only_tool_list_blocks_google_send_and_delete(self):
        from agents.hitl import _custom_agent_google_block

        send = _custom_agent_google_block("gmail_send", ["finance"])
        delete = _custom_agent_google_block("event_delete", ["finance"])
        allowed = _custom_agent_google_block("gmail_send", ["finance", "send"])
        self.assertTrue(send.get("blocked"))
        self.assertIn("send", send.get("error") or "")
        self.assertTrue(delete.get("blocked"))
        self.assertIn("delete", delete.get("error") or "")
        self.assertIsNone(allowed)


if __name__ == "__main__":
    unittest.main()
