"""S1 launch-slice E2E — task-machine persistence + hard budget exhaustion.

Closes the automated slice named in ``docs/release/s1-evidence.md``:

1. Crash pause → immutable snapshot → resume keeps spent step budget.
2. Step budget exhaustion through ``_run_agent_plan_body`` pauses the durable
   task (never complete) and records a ``budget_halt`` event.
3. Replan-depth exhaustion pauses without inventing a replan storm.

Does **not** claim S1 Go: full store migration, leap commit, and Actions remain
open. Auto-replan *execution* foundations landed separately
(``test_s1_auto_replan_execution``).
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch


def _reset_task_store() -> None:
    from agents import tasks

    tasks._PATH = None
    tasks._CACHE = None
    tasks._CACHE_STAMP = None


def _iso_root(root: Path):
    return (
        patch("agents.tasks.data_root", return_value=root),
        patch("agents.task_machine._data_root", return_value=root),
        patch("agents.tasks.chats_dir", return_value=root / "chats"),
        patch("agents.agent_state.chats_dir", return_value=root / "chats"),
        patch("agents.execution_policy.get_run_mode", return_value="agent"),
        patch("observability.spans.span", return_value=nullcontext()),
    )


class CrashPersistenceE2ETests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset_task_store()
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_crash_pause_snapshot_resume_preserves_spent_budget(self) -> None:
        from agents.agent_state import begin_run, load_state, record_action_signature, resume_run
        from agents.run_control import start_run
        from agents.task_machine import latest_snapshot, list_task_events
        from agents.tasks import get_task, pause_inflight

        _reset_task_store()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with _iso_root(root)[0], _iso_root(root)[1], _iso_root(root)[2], _iso_root(root)[3]:
                rec = start_run(chat_id="crash-budget")
                ast = begin_run(
                    "crash-budget",
                    {
                        "goal": "durable work",
                        "budget": {"max_steps": 3, "max_specialists": 4, "max_replans": 2},
                    },
                    [
                        {
                            "agent": "shell",
                            "tool": "shell",
                            "goal": "step-a",
                        },
                        {
                            "agent": "shell",
                            "tool": "shell",
                            "goal": "step-b",
                        },
                    ],
                    run_id=rec["run_id"],
                )
                tid = ast["task_id"]
                self.assertTrue(tid)
                ast = record_action_signature(ast, "shell|0|step-a")
                ast = record_action_signature(ast, "shell|1|step-b")
                self.assertEqual(int(ast["budget"]["steps_used"]), 2)

                self.assertEqual(pause_inflight(), 1)
                paused = get_task(tid)
                assert paused is not None
                self.assertEqual(paused["status"], "paused")
                snap = latest_snapshot(tid)
                self.assertIsNotNone(snap)
                assert snap is not None
                self.assertEqual(snap.get("status"), "paused")
                kinds = [e.get("kind") for e in list_task_events(tid)]
                self.assertIn("crash_pause", kinds)

                # Crash pause must freeze spent counters onto the durable row.
                self.assertEqual(int((paused.get("budget") or {}).get("steps_used") or 0), 2)

                # Simulate process restart: drop caches, wipe live counters, resume from row.
                _reset_task_store()
                reloaded = load_state("crash-budget")
                self.assertEqual(int(reloaded["budget"]["steps_used"]), 2)
                reloaded["budget"] = {
                    "max_steps": 3,
                    "max_specialists": 4,
                    "steps_used": 0,
                    "replans": 0,
                    "max_replans": 2,
                }
                from agents.agent_state import save_state

                save_state(reloaded)
                resumed = resume_run("crash-budget", get_task(tid), preferred_run_id="http-resume")
                self.assertEqual(int(resumed["budget"]["steps_used"]), 2)
                self.assertEqual(get_task(tid)["status"], "active")
                self.assertNotEqual(get_task(tid)["status"], "complete")


class StepBudgetExhaustionE2ETests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset_task_store()
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_pre_step_budget_halt_pauses_task_never_complete(self) -> None:
        from agents.agent_state import begin_run, save_state
        from agents.router import _run_agent_plan_body
        from agents.run_control import start_run
        from agents.task_machine import list_task_events
        from agents.tasks import get_task

        calls: list[str] = []

        def fake(goal, skill_name="", **kwargs):
            calls.append(goal)
            return "ok", None

        _reset_task_store()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            patches = _iso_root(root)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                rec = start_run(chat_id="halt-pre")
                ast = begin_run(
                    "halt-pre",
                    {
                        "goal": "too many steps",
                        "budget": {"max_steps": 1, "max_specialists": 5, "max_replans": 2},
                    },
                    [
                        {"agent": "shell", "tool": "shell", "goal": "one"},
                        {"agent": "shell", "tool": "shell", "goal": "two"},
                    ],
                    run_id=rec["run_id"],
                )
                # Spend the only step slot before the plan runner starts.
                ast["budget"]["steps_used"] = 1
                save_state(ast)
                with patch("agents.skill_subagent.run_subagent", side_effect=fake):
                    out = asyncio.run(
                        _run_agent_plan_body(
                            {
                                "message": "run plan",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "halt-pre",
                                "run_id": rec["run_id"],
                                "agent_state": ast,
                                "supervisor_decision": {
                                    "run_agent": True,
                                    "agents": [
                                        {"agent": "shell", "tool": "shell", "goal": "one"},
                                        {"agent": "shell", "tool": "shell", "goal": "two"},
                                    ],
                                },
                            }
                        )
                    )
                self.assertEqual(calls, [])
                self.assertEqual(out.get("failure_class"), "termination")
                self.assertIn("budget_exhausted", out.get("reply") or "")
                task = get_task(ast["task_id"])
                assert task is not None
                self.assertEqual(task["status"], "paused")
                self.assertNotEqual(task["status"], "complete")
                self.assertEqual(int((task.get("budget") or {}).get("steps_used") or 0), 1)
                kinds = [e.get("kind") for e in list_task_events(ast["task_id"])]
                self.assertIn("budget_halt", kinds)
                halt = [e for e in list_task_events(ast["task_id"]) if e.get("kind") == "budget_halt"][-1]
                self.assertEqual(halt.get("data", {}).get("reason"), "budget_exhausted")

    def test_mid_plan_budget_stops_second_step_and_pauses(self) -> None:
        from agents.agent_state import begin_run
        from agents.router import _run_agent_plan_body
        from agents.run_control import start_run
        from agents.task_machine import list_task_events
        from agents.tasks import get_task

        calls: list[str] = []

        def fake(goal, skill_name="", **kwargs):
            calls.append(str(goal).split("\n", 1)[0])
            return "did it", None

        _reset_task_store()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            patches = _iso_root(root)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                rec = start_run(chat_id="halt-mid")
                ast = begin_run(
                    "halt-mid",
                    {
                        "goal": "two steps one budget",
                        "budget": {"max_steps": 1, "max_specialists": 5, "max_replans": 2},
                    },
                    [
                        {"agent": "shell", "tool": "shell", "goal": "first"},
                        {"agent": "shell", "tool": "shell", "goal": "second"},
                    ],
                    run_id=rec["run_id"],
                )
                with patch("agents.skill_subagent.run_subagent", side_effect=fake), patch(
                    "tools.web_search.augment_goal_with_web_search",
                    side_effect=lambda s: (s.get("goal") or "", None),
                ):
                    out = asyncio.run(
                        _run_agent_plan_body(
                            {
                                "message": "run both",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "halt-mid",
                                "run_id": rec["run_id"],
                                # Skip shape_delegation_plan merge so both serial waves remain.
                                "resume_task_id": ast["task_id"],
                                "agent_state": ast,
                                "supervisor_decision": {
                                    "run_agent": True,
                                    "agents": [
                                        {"agent": "shell", "tool": "shell", "goal": "first"},
                                        {"agent": "shell", "tool": "shell", "goal": "second"},
                                    ],
                                },
                            }
                        )
                    )
                # First wave consumes the step; second wave must halt.
                self.assertEqual(calls, ["first"])
                self.assertEqual(out.get("failure_class"), "termination")
                self.assertIn("budget_exhausted", (out.get("reply") or "").lower())
                task = get_task(ast["task_id"])
                assert task is not None
                self.assertEqual(task["status"], "paused")
                self.assertNotEqual(task["status"], "complete")
                leftover = [s for s in (task.get("plan") or []) if s.get("goal") == "second"]
                self.assertTrue(leftover)
                self.assertIn(leftover[0].get("status"), {"pending", "active"})
                self.assertIn("budget_halt", [e.get("kind") for e in list_task_events(ast["task_id"])])


class ReplanLimitE2ETests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset_task_store()
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_replan_limit_halts_without_storm(self) -> None:
        from agents.agent_state import begin_run, save_state
        from agents.router import _run_agent_plan_body
        from agents.run_control import start_run
        from agents.task_machine import MAX_REPLAN_DEPTH, list_task_events
        from agents.tasks import get_task

        def fake(goal, skill_name="", **kwargs):
            return "still stuck", None

        _reset_task_store()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            patches = _iso_root(root)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                rec = start_run(chat_id="halt-replan")
                ast = begin_run(
                    "halt-replan",
                    {
                        "goal": "stall forever",
                        "budget": {
                            "max_steps": 20,
                            "max_specialists": 5,
                            "max_replans": MAX_REPLAN_DEPTH,
                        },
                    },
                    [{"agent": "shell", "tool": "shell", "goal": "nudge"}],
                    run_id=rec["run_id"],
                )
                # Already at replan cap; force should_replan true via signatures.
                ast["budget"]["replans"] = MAX_REPLAN_DEPTH
                ast["action_signatures"] = [f"shell|0|nudge-{i}" for i in range(6)]
                save_state(ast)
                with patch("agents.skill_subagent.run_subagent", side_effect=fake), patch(
                    "tools.web_search.augment_goal_with_web_search",
                    side_effect=lambda s: (s.get("goal") or "", None),
                ):
                    out = asyncio.run(
                        _run_agent_plan_body(
                            {
                                "message": "try again",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "halt-replan",
                                "run_id": rec["run_id"],
                                "agent_state": ast,
                                "supervisor_decision": {
                                    "run_agent": True,
                                    "agents": [
                                        {"agent": "shell", "tool": "shell", "goal": "nudge"},
                                    ],
                                },
                            }
                        )
                    )
                self.assertEqual(out.get("failure_class"), "termination")
                # Cap must not climb past max_replans.
                final_budget = (out.get("agent_state") or {}).get("budget") or {}
                self.assertLessEqual(int(final_budget.get("replans") or 0), MAX_REPLAN_DEPTH)
                task = get_task(ast["task_id"])
                assert task is not None
                self.assertEqual(task["status"], "paused")
                self.assertNotEqual(task["status"], "complete")
                halt_reasons = [
                    (e.get("data") or {}).get("reason")
                    for e in list_task_events(ast["task_id"])
                    if e.get("kind") == "budget_halt"
                ]
                self.assertIn("replan_limit", halt_reasons)


if __name__ == "__main__":
    unittest.main()
