"""S1 auto-replan *execution* foundations (0.2.0).

Closes the residual named after Wave17 checkpointed product graph:

1. Deterministic ``build_replan_agents`` / stall-signal clear.
2. ``admit_replan`` increments budget + persists a ``replan`` event.
3. Router actually executes a bounded replan (not only records a failure class).
4. Hard ``max_replans`` still refuses storms.

Does **not** claim S1 Go (leap, Actions, always-on checkpoint default, full
JSON→SQLite migration still open).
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


class BuildReplanAgentsTests(unittest.TestCase):
    def test_prefers_unfinished_plan_and_narrows_goal(self) -> None:
        from agents.control_loop import build_replan_agents, unfinished_plan_steps

        state = {
            "budget": {"max_steps": 10, "max_specialists": 3, "steps_used": 1, "replans": 0},
            "goal": "ship patch",
            "plan": [
                {"tool": "shell", "agent": "shell", "goal": "done already", "status": "complete"},
                {"tool": "coding", "agent": "coding", "goal": "apply fix", "status": "error"},
                {"tool": "desktop", "agent": "desktop", "goal": "click", "status": "pending"},
            ],
        }
        unfinished = unfinished_plan_steps(state)
        self.assertEqual(len(unfinished), 2)
        agents = build_replan_agents(state, "plan_stalled")
        self.assertEqual(len(agents), 2)
        self.assertEqual(agents[0]["tool"], "coding")
        self.assertIn("Replan after plan_stalled", agents[0]["goal"])
        self.assertEqual(agents[1]["tool"], "desktop")

    def test_falls_back_to_prior_agents_without_elevating(self) -> None:
        from agents.control_loop import build_replan_agents

        state = {
            "budget": {"max_steps": 10, "max_specialists": 2, "steps_used": 2, "replans": 0},
            "goal": "nudge",
            "plan": [
                {"tool": "shell", "agent": "shell", "goal": "nudge", "status": "complete"},
            ],
        }
        agents = build_replan_agents(
            state,
            "repeated_action_signatures",
            prior_agents=[{"tool": "shell", "agent": "shell", "goal": "nudge"}],
        )
        self.assertEqual(len(agents), 1)
        self.assertEqual(agents[0]["tool"], "shell")
        self.assertNotIn("desktop", [a["tool"] for a in agents])

    def test_clips_to_specialist_budget(self) -> None:
        from agents.control_loop import build_replan_agents

        state = {
            "budget": {"max_steps": 10, "max_specialists": 1, "steps_used": 0, "replans": 0},
            "plan": [
                {"tool": "shell", "goal": "a", "status": "pending"},
                {"tool": "coding", "goal": "b", "status": "pending"},
            ],
        }
        agents = build_replan_agents(state, "plan_stalled")
        self.assertEqual(len(agents), 1)

    def test_clear_stall_signals_keeps_budget(self) -> None:
        from agents.control_loop import clear_replan_stall_signals

        state = {
            "action_signatures": ["shell|0|nudge"] * 4,
            "budget": {"max_steps": 10, "steps_used": 3, "replans": 1, "max_replans": 2},
            "errors": ["boom"],
        }
        cleared = clear_replan_stall_signals(state)
        self.assertEqual(cleared["action_signatures"], [])
        self.assertEqual(cleared["budget"]["steps_used"], 3)
        self.assertEqual(cleared["budget"]["replans"], 1)
        self.assertEqual(cleared["errors"], ["boom"])


class AdmitReplanTests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset_task_store()

    def test_admit_increments_and_records_event(self) -> None:
        from agents.agent_state import begin_run, save_state
        from agents.run_control import start_run
        from agents.task_machine import admit_replan, list_task_events
        from agents.tasks import get_task

        _reset_task_store()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with _iso_root(root)[0], _iso_root(root)[1], _iso_root(root)[2], _iso_root(root)[3]:
                rec = start_run(chat_id="admit-replan")
                ast = begin_run(
                    "admit-replan",
                    {"goal": "work", "budget": {"max_steps": 8, "max_specialists": 3, "max_replans": 2}},
                    [{"agent": "shell", "tool": "shell", "goal": "nudge"}],
                    run_id=rec["run_id"],
                )
                save_state(ast)
                out = admit_replan(
                    ast,
                    reason="plan_stalled",
                    agents=[{"tool": "shell", "agent": "shell", "goal": "Replan after plan_stalled: narrow and finish — nudge"}],
                )
                self.assertEqual(int(out["budget"]["replans"]), 1)
                task = get_task(ast["task_id"])
                assert task is not None
                self.assertEqual(int((task.get("budget") or {}).get("replans") or 0), 1)
                kinds = [e.get("kind") for e in list_task_events(ast["task_id"])]
                self.assertIn("replan", kinds)

    def test_admit_at_cap_raises(self) -> None:
        from agents.lifecycles.control import StopReason
        from agents.task_machine import BudgetExhausted, MAX_REPLAN_DEPTH, admit_replan

        with self.assertRaises(BudgetExhausted) as ctx:
            admit_replan(
                {
                    "budget": {
                        "max_steps": 10,
                        "steps_used": 1,
                        "replans": MAX_REPLAN_DEPTH,
                        "max_replans": MAX_REPLAN_DEPTH,
                    }
                },
                reason="plan_stalled",
                agents=[{"tool": "shell", "goal": "x"}],
            )
        self.assertEqual(ctx.exception.stop_reason, StopReason.REPLAN_LIMIT.value)


class AutoReplanExecutionE2ETests(unittest.TestCase):
    def tearDown(self) -> None:
        _reset_task_store()
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_router_executes_bounded_replan(self) -> None:
        from agents.agent_state import begin_run, save_state
        from agents.router import _run_agent_plan_body
        from agents.run_control import start_run
        from agents.task_machine import list_task_events
        from agents.tasks import get_task

        calls: list[str] = []

        def fake(goal, skill_name="", **kwargs):
            calls.append(" ".join(str(goal or "").split())[:120])
            return "still working", None

        _reset_task_store()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            patches = _iso_root(root)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                rec = start_run(chat_id="auto-replan")
                ast = begin_run(
                    "auto-replan",
                    {
                        "goal": "nudge",
                        "budget": {
                            "max_steps": 20,
                            "max_specialists": 3,
                            "max_replans": 2,
                        },
                    },
                    [{"agent": "shell", "tool": "shell", "goal": "nudge"}],
                    run_id=rec["run_id"],
                )
                # Two identical signatures already; the first step adds a third → replan.
                ast["action_signatures"] = ["shell|0|nudge", "shell|0|nudge"]
                save_state(ast)
                with patch("agents.skill_subagent.run_subagent", side_effect=fake), patch(
                    "tools.web_search.augment_goal_with_web_search",
                    side_effect=lambda s: (s.get("goal") or "", None),
                ):
                    out = asyncio.run(
                        _run_agent_plan_body(
                            {
                                "message": "keep going",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "auto-replan",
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
                reply = (out.get("reply") or "").lower()
                self.assertIn("automatic replan executed", reply)
                self.assertGreaterEqual(len(calls), 2)
                self.assertTrue(any("replan after" in c.lower() for c in calls[1:]))
                final_budget = (out.get("agent_state") or {}).get("budget") or {}
                self.assertGreaterEqual(int(final_budget.get("replans") or 0), 1)
                self.assertLessEqual(int(final_budget.get("replans") or 0), 2)
                task = get_task(ast["task_id"])
                assert task is not None
                kinds = [e.get("kind") for e in list_task_events(ast["task_id"])]
                self.assertIn("replan", kinds)

    def test_replan_storm_still_refused(self) -> None:
        from agents.agent_state import begin_run, save_state
        from agents.router import _run_agent_plan_body
        from agents.run_control import start_run
        from agents.task_machine import MAX_REPLAN_DEPTH, list_task_events
        from agents.tasks import get_task

        def fake(goal, skill_name="", **kwargs):
            return "stuck", None

        _reset_task_store()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            patches = _iso_root(root)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                rec = start_run(chat_id="replan-storm")
                ast = begin_run(
                    "replan-storm",
                    {
                        "goal": "stall",
                        "budget": {
                            "max_steps": 20,
                            "max_specialists": 3,
                            "max_replans": MAX_REPLAN_DEPTH,
                        },
                    },
                    [{"agent": "shell", "tool": "shell", "goal": "nudge"}],
                    run_id=rec["run_id"],
                )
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
                                "message": "again",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "replan-storm",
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
                final_budget = (out.get("agent_state") or {}).get("budget") or {}
                self.assertLessEqual(int(final_budget.get("replans") or 0), MAX_REPLAN_DEPTH)
                task = get_task(ast["task_id"])
                assert task is not None
                self.assertEqual(task["status"], "paused")
                halt_reasons = [
                    (e.get("data") or {}).get("reason")
                    for e in list_task_events(ast["task_id"])
                    if e.get("kind") == "budget_halt"
                ]
                self.assertIn("replan_limit", halt_reasons)


if __name__ == "__main__":
    unittest.main()
