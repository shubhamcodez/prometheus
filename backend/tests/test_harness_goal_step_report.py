"""A failed coding step stays unsuccessful and keeps the assertion line."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ASSERTION = "AssertionError: 2 != 5"
GOAL = "Fix the login check in pkg.py"
_SUCCESS = {"complete", "completed", "done", "success", "verified", "verified-complete"}


def _reply(summary: str, *, verified: bool, verification: str) -> str:
    tests = "\n\n**Tests:** " + ("passed" if verified else "failed")
    if summary:
        tests += f"\n```\n{summary[:1800]}\n```"
    reply = (
        f"**SWE task:** {GOAL}\n\n"
        "Changed files: pkg.py\n"
        "Steps: 4. Isolation: overlay worktree — review diffs before apply."
        + tests
    )
    if not verified:
        reply += f"\n\n**Verification:** {verification}."
    return reply


def _tool(*, verified: bool, phase: str, summary: str, verification: str) -> dict:
    payload = {
        "verified": verified,
        "executed": True,
        "attempted": True,
        "completion": "verified" if verified else "executed",
        "verification": verification,
        "changed": ["pkg.py"],
        "tests": {"passed": bool(verified)},
        "phase": phase,
        "ok": True,
        "summary": summary,
    }
    return {
        "name": "swe_loop",
        "input": GOAL,
        "result": json.dumps(payload, ensure_ascii=False)[:8000],
        "verified": verified,
        "verification": verification,
    }


def _store(reply: str, tool: dict, chat: str) -> dict:
    from agents.agent_state import begin_run
    from agents.router import _run_agent_plan_body, _shared_finding
    from agents.run_control import start_run
    from agents.tasks import get_task
    from memory.task_brief import build_task_brief, snapshot_from_agent_state

    import agents.tasks as tasks

    tasks._PATH = None
    tasks._CACHE = None
    tasks._CACHE_STAMP = None
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        with (
            patch("agents.tasks.data_root", return_value=root),
            patch("agents.tasks.chats_dir", return_value=root / "chats"),
            patch("agents.agent_state.chats_dir", return_value=root / "chats"),
            patch("agents.skill_subagent.load_task_brief_text", return_value=""),
        ):
            rec = start_run(chat_id=chat)
            rid = rec["run_id"]
            agents = [{"tool": "coding", "skill": "code-task", "goal": GOAL}]
            ast = begin_run(chat, {"goal": GOAL}, agents, run_id=rid)

            def fake(goal, skill_name="", **kwargs):
                return reply, tool

            with patch("agents.skill_subagent.run_subagent", side_effect=fake):
                out = asyncio.run(
                    _run_agent_plan_body(
                        {
                            "message": GOAL,
                            "api_key": "k",
                            "provider": "openai",
                            "run_id": rid,
                            "chat_id": chat,
                            "agent_state": ast,
                            "supervisor_decision": {"agents": agents},
                        }
                    )
                )
            state = out.get("agent_state") or {}
            plan = state.get("plan") or []
            findings = state.get("findings") or []
            task = get_task(state.get("task_id") or "")
            return {
                "step": plan[0].get("status") if plan else None,
                "finding": findings[-1] if findings else "",
                "summary": str(state.get("last_summary") or ""),
                "artifact": "" if not task else str(task.get("artifact") or ""),
                "reply": str(out.get("reply") or ""),
                "brief": build_task_brief(snapshot_from_agent_state(state), max_chars=8000),
                "shared": _shared_finding("Subagent · /code-task", reply, frozenset()),
            }


class FailedCodingStepReportTests(unittest.TestCase):
    def test_a_failed_step_keeps_the_assertion_inside_the_report_budget(self):
        """Phase failed and verified false is not a success, and the assertion stays."""
        banner = "collected output " * 40
        summary = banner + "\nE       " + ASSERTION + "\n"
        reply = _reply(summary, verified=False, verification="tests_failed")
        tool = _tool(verified=False, phase="failed", summary=summary, verification="tests_failed")
        self.assertIn(ASSERTION, tool["result"])
        self.assertGreater(reply.find(ASSERTION), 600)
        self.assertLessEqual(len(ASSERTION), 400)
        self.assertLessEqual(len(ASSERTION), 500)
        self.assertLessEqual(len(ASSERTION), 600)
        stored = _store(reply, tool, "goal-step-report-failed")
        self.assertNotIn(stored["step"], _SUCCESS)
        self.assertEqual(stored["step"], "error")
        self.assertIn(ASSERTION, stored["reply"])
        self.assertLessEqual(len(stored["finding"]), 400)
        self.assertLess(len(stored["finding"]), len(reply))
        self.assertIn(ASSERTION, stored["finding"])
        self.assertLessEqual(len(stored["artifact"]), 400)
        self.assertIn(ASSERTION, stored["artifact"])
        self.assertLessEqual(len(stored["summary"]), 600)
        self.assertIn(ASSERTION, stored["summary"])
        shared_body = stored["shared"].split("\n", 1)[1]
        self.assertLessEqual(len(shared_body), 500)
        self.assertIn(ASSERTION, shared_body)
        self.assertIn(ASSERTION, stored["brief"])

    def test_a_verified_finish_is_still_stored_as_success(self):
        reply = _reply("1 passed", verified=True, verification="tests_passed")
        tool = _tool(verified=True, phase="finished", summary="1 passed", verification="tests_passed")
        stored = _store(reply, tool, "goal-step-report-finished")
        self.assertEqual(stored["step"], "complete")
        self.assertNotIn(ASSERTION, stored["finding"])

    def test_a_failed_step_keeps_the_filename_beside_the_assertion(self):
        """A filename that fits beside the assertion stays inside the same clips."""
        filename = "policy.py"
        self.assertEqual(len(filename), 9)
        self.assertEqual(len(ASSERTION), 22)
        together = len(filename) + 1 + len(ASSERTION)
        self.assertLessEqual(together, 400)
        self.assertLessEqual(together, 500)
        self.assertLessEqual(together, 600)
        banner = "collected output " * 60
        summary = banner + "\n" + filename + "\n" + ASSERTION + "\n"
        reply = _reply(summary, verified=False, verification="tests_failed")
        flat = " ".join(reply.split())
        self.assertGreater(reply.find(filename), 600)
        self.assertGreater(reply.find(ASSERTION), 600)
        self.assertNotIn(filename, reply[:600])
        self.assertNotIn(ASSERTION, reply[:600])
        self.assertNotIn(filename, flat[:500])
        self.assertNotIn(ASSERTION, flat[:500])
        self.assertLess(summary.find(filename), 1800)
        tool = _tool(verified=False, phase="failed", summary=summary, verification="tests_failed")
        self.assertIn(filename, tool["result"])
        self.assertIn(ASSERTION, tool["result"])
        stored = _store(reply, tool, "goal-step-report-filename")
        self.assertNotIn(stored["step"], _SUCCESS)
        self.assertEqual(stored["step"], "error")
        self.assertIn(filename, stored["reply"])
        self.assertIn(ASSERTION, stored["reply"])
        self.assertLessEqual(len(stored["finding"]), 400)
        self.assertLess(len(stored["finding"]), len(reply))
        self.assertIn(ASSERTION, stored["finding"])
        self.assertIn(filename, stored["finding"])
        self.assertLessEqual(len(stored["artifact"]), 400)
        self.assertIn(filename, stored["artifact"])
        self.assertIn(ASSERTION, stored["artifact"])
        self.assertLessEqual(len(stored["summary"]), 600)
        self.assertIn(filename, stored["summary"])
        self.assertIn(ASSERTION, stored["summary"])
        shared_body = stored["shared"].split("\n", 1)[1]
        self.assertLessEqual(len(shared_body), 500)
        self.assertIn(filename, shared_body)
        self.assertIn(ASSERTION, shared_body)
        self.assertIn(filename, stored["brief"])
        self.assertIn(ASSERTION, stored["brief"])

        from memory.thread_context import clip_keeping_assertion

        unfit = ("n" * 576) + ".py"
        self.assertGreater(len(unfit) + 1 + len(ASSERTION), 600)
        wide = ("m " * 400) + "\n" + unfit + "\n" + ASSERTION + "\n"
        self.assertGreater(wide.find(unfit), 600)
        for cap in (400, 500, 600):
            clip = clip_keeping_assertion(wide, cap)
            self.assertLessEqual(len(clip), cap)
            self.assertIn(ASSERTION, clip)
            self.assertNotIn(unfit, clip)
        partial = ("n" * 378) + ".py"
        self.assertGreater(len(partial) + 1 + len(ASSERTION), 400)
        self.assertLessEqual(len(partial) + 1 + len(ASSERTION), 500)
        body = ("m " * 400) + "\n" + partial + "\n" + ASSERTION + "\n"
        self.assertGreater(body.find(partial), 600)
        clip400 = clip_keeping_assertion(body, 400)
        self.assertLessEqual(len(clip400), 400)
        self.assertIn(ASSERTION, clip400)
        self.assertNotIn(partial, clip400)
        for cap in (500, 600):
            clip = clip_keeping_assertion(body, cap)
            self.assertLessEqual(len(clip), cap)
            self.assertIn(partial, clip)
            self.assertIn(ASSERTION, clip)
        neighbor = ("collected output " * 40) + "\nnot-a-filename\n" + ASSERTION + "\n"
        kept = clip_keeping_assertion(neighbor, 400)
        self.assertLessEqual(len(kept), 400)
        self.assertIn(ASSERTION, kept)
        self.assertNotIn("not-a-filename", kept)
        huge_line = "AssertionError: " + ("z" * 600)
        huge = ("q " * 400) + "\n" + huge_line
        self.assertGreater(len(huge_line), 600)
        self.assertGreater(huge.find("AssertionError:"), 600)
        for cap in (400, 500, 600):
            dropped = clip_keeping_assertion(huge, cap)
            self.assertLessEqual(len(dropped), cap)
            self.assertNotIn("AssertionError:", dropped)

    def test_a_failed_step_keeps_a_second_assertion_that_fits(self):
        """A later assertion that still fits stays after the filename and the first."""
        filename = "policy.py"
        second = "AssertionError: 3 != 4"
        self.assertEqual(len(filename), 9)
        self.assertEqual(len(ASSERTION), 22)
        self.assertEqual(len(second), 22)
        together = len(filename) + 1 + len(ASSERTION) + 1 + len(second)
        self.assertLessEqual(together, 400)
        self.assertLessEqual(together, 500)
        self.assertLessEqual(together, 600)
        banner = "collected output " * 60
        summary = banner + "\n" + filename + "\n" + ASSERTION + "\n" + second + "\n"
        reply = _reply(summary, verified=False, verification="tests_failed")
        flat = " ".join(reply.split())
        self.assertGreater(reply.find(filename), 600)
        self.assertGreater(reply.find(ASSERTION), 600)
        self.assertGreater(reply.find(second), 600)
        self.assertNotIn(filename, reply[:600])
        self.assertNotIn(ASSERTION, reply[:600])
        self.assertNotIn(second, reply[:600])
        self.assertNotIn(filename, flat[:500])
        self.assertNotIn(ASSERTION, flat[:500])
        self.assertNotIn(second, flat[:500])
        self.assertLess(summary.find(second), 1800)
        tool = _tool(verified=False, phase="failed", summary=summary, verification="tests_failed")
        self.assertIn(filename, tool["result"])
        self.assertIn(ASSERTION, tool["result"])
        self.assertIn(second, tool["result"])
        stored = _store(reply, tool, "goal-step-report-second-assertion")
        self.assertNotIn(stored["step"], _SUCCESS)
        self.assertEqual(stored["step"], "error")
        self.assertIn(filename, stored["reply"])
        self.assertIn(ASSERTION, stored["reply"])
        self.assertIn(second, stored["reply"])
        self.assertLessEqual(len(stored["finding"]), 400)
        self.assertLess(len(stored["finding"]), len(reply))
        self.assertIn(ASSERTION, stored["finding"])
        self.assertIn(filename, stored["finding"])
        self.assertIn(second, stored["finding"])
        self.assertLess(stored["finding"].find(filename), stored["finding"].find(ASSERTION))
        self.assertLess(stored["finding"].find(ASSERTION), stored["finding"].find(second))
        self.assertLessEqual(len(stored["artifact"]), 400)
        self.assertIn(filename, stored["artifact"])
        self.assertIn(ASSERTION, stored["artifact"])
        self.assertIn(second, stored["artifact"])
        self.assertLess(stored["artifact"].find(filename), stored["artifact"].find(ASSERTION))
        self.assertLess(stored["artifact"].find(ASSERTION), stored["artifact"].find(second))
        self.assertLessEqual(len(stored["summary"]), 600)
        self.assertIn(filename, stored["summary"])
        self.assertIn(ASSERTION, stored["summary"])
        self.assertIn(second, stored["summary"])
        self.assertLess(stored["summary"].find(filename), stored["summary"].find(ASSERTION))
        self.assertLess(stored["summary"].find(ASSERTION), stored["summary"].find(second))
        shared_body = stored["shared"].split("\n", 1)[1]
        self.assertLessEqual(len(shared_body), 500)
        self.assertIn(filename, shared_body)
        self.assertIn(ASSERTION, shared_body)
        self.assertIn(second, shared_body)
        self.assertLess(shared_body.find(filename), shared_body.find(ASSERTION))
        self.assertLess(shared_body.find(ASSERTION), shared_body.find(second))
        self.assertIn(filename, stored["brief"])
        self.assertIn(ASSERTION, stored["brief"])
        self.assertIn(second, stored["brief"])

        from memory.thread_context import assertion_line, clip_keeping_assertion

        mark = "AssertionError: "
        blocked = mark + ("9" * (545 - len(mark)))
        later = "AssertionError: 1 != 0"
        self.assertEqual(len(blocked), 545)
        self.assertEqual(len(later), 22)
        self.assertGreater(together + 1 + len(blocked), 600)
        self.assertLessEqual(together + 1 + len(later), 400)
        wide = (
            ("m " * 400)
            + "\n"
            + filename
            + "\n"
            + ASSERTION
            + "\n"
            + second
            + "\n"
            + blocked
            + "\n"
            + later
            + "\n"
        )
        self.assertGreater(wide.find(filename), 600)
        for cap in (400, 500, 600):
            clip = clip_keeping_assertion(wide, cap)
            self.assertLessEqual(len(clip), cap)
            self.assertIn(filename, clip)
            self.assertIn(ASSERTION, clip)
            self.assertIn(second, clip)
            self.assertLess(clip.find(filename), clip.find(ASSERTION))
            self.assertLess(clip.find(ASSERTION), clip.find(second))
            self.assertNotIn(blocked, clip)
            self.assertNotIn(later, clip)
        flat_wide = " ".join(wide.split())
        collapsed = clip_keeping_assertion(flat_wide, 500, line=assertion_line(wide))
        self.assertLessEqual(len(collapsed), 500)
        self.assertIn(filename, collapsed)
        self.assertIn(ASSERTION, collapsed)
        self.assertIn(second, collapsed)
        self.assertLess(collapsed.find(filename), collapsed.find(ASSERTION))
        self.assertLess(collapsed.find(ASSERTION), collapsed.find(second))
        self.assertNotIn(blocked, collapsed)
        self.assertNotIn(later, collapsed)

        partial = mark + ("7" * (345 - len(mark)))
        self.assertEqual(len(partial), 345)
        self.assertGreater(together + 1 + len(partial), 400)
        self.assertLessEqual(together + 1 + len(partial), 500)
        partial_body = ("m " * 400) + "\n" + filename + "\n" + ASSERTION + "\n" + second + "\n" + partial + "\n"
        self.assertGreater(partial_body.find(partial), 600)
        partial_400 = clip_keeping_assertion(partial_body, 400)
        self.assertLessEqual(len(partial_400), 400)
        self.assertIn(filename, partial_400)
        self.assertIn(ASSERTION, partial_400)
        self.assertIn(second, partial_400)
        self.assertNotIn(partial, partial_400)
        for cap in (500, 600):
            clip = clip_keeping_assertion(partial_body, cap)
            self.assertLessEqual(len(clip), cap)
            self.assertIn(filename, clip)
            self.assertIn(ASSERTION, clip)
            self.assertIn(second, clip)
            self.assertIn(partial, clip)
            self.assertLess(clip.find(ASSERTION), clip.find(second))
            self.assertLess(clip.find(second), clip.find(partial))

        occupied = len(filename) + 1 + len(ASSERTION) + 1
        for cap in (400, 500, 600):
            second_len = cap - occupied + 1
            long_second = mark + ("8" * (second_len - len(mark)))
            self.assertEqual(len(long_second), second_len)
            self.assertGreater(occupied + second_len, cap)
            self.assertLessEqual(second_len, cap)
            self.assertLessEqual(len(filename) + 1 + second_len, cap)
            body = ("q " * 400) + "\n" + filename + "\n" + ASSERTION + "\n" + long_second + "\n"
            self.assertGreater(body.find(ASSERTION), cap)
            clip = clip_keeping_assertion(body, cap)
            self.assertLessEqual(len(clip), cap)
            self.assertIn(filename, clip)
            self.assertIn(ASSERTION, clip)
            self.assertNotIn(long_second, clip)
            self.assertLess(clip.find(filename), clip.find(ASSERTION))
            flat_body = " ".join(body.split())
            flat_clip = clip_keeping_assertion(flat_body, cap, line=assertion_line(body))
            self.assertLessEqual(len(flat_clip), cap)
            self.assertIn(filename, flat_clip)
            self.assertIn(ASSERTION, flat_clip)
            self.assertNotIn(long_second, flat_clip)
            self.assertLess(flat_clip.find(filename), flat_clip.find(ASSERTION))

        duplicate = ("m " * 400) + "\n" + filename + "\n" + ASSERTION + "\n" + ASSERTION + "\n" + second + "\n"
        kept_once = clip_keeping_assertion(duplicate, 400)
        self.assertLessEqual(len(kept_once), 400)
        self.assertEqual(kept_once.count(ASSERTION), 1)
        self.assertIn(filename, kept_once)
        self.assertIn(second, kept_once)
        self.assertLess(kept_once.find(filename), kept_once.find(ASSERTION))
        self.assertLess(kept_once.find(ASSERTION), kept_once.find(second))
