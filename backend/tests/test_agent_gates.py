"""Run-mode gates: plan resume, custom-agent filter, architect writes, draft desktop, critic retries."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch


def _pending(td: str):
    path = Path(td) / "pending_approvals.json"
    return (
        patch("agents.hitl._pending_path", return_value=path),
        patch("agents.hitl._LOADED", True),
        patch("agents.hitl._PENDING", {}),
    )


class SupervisorGateTests(unittest.TestCase):
    def test_plan_resume_does_not_reopen_the_plan(self):
        from agents.router import _supervisor_node

        task = {
            "id": "t1",
            "chat_id": "c1",
            "run_id": "old",
            "goal": "wipe the folder",
            "plan": [{"id": 1, "agent": "shell", "goal": "rm -rf temp", "status": "active"}],
        }
        state = {
            "message": "resume",
            "api_key": "k",
            "provider": "openai",
            "chat_id": "c1",
            "run_id": "http-run",
            "resume_task_id": "t1",
            "supervisor_decision": {"run_agent": False, "agents": [], "reasoning": "chat"},
        }

        async def invoke():
            return await _supervisor_node(state)

        with (
            patch("observability.spans.span", return_value=nullcontext()),
            patch("memory.chat_log.read_chat_log", return_value=[]),
            patch("agents.agent_state.load_state", return_value={"chat_id": "c1"}),
            patch("agents.tasks.get_task", return_value=task),
            patch("agents.agent_state.resume_run", side_effect=AssertionError("plan mode resumed")) as resume,
            patch("agents.agent_state.begin_run", side_effect=AssertionError("plan mode started")) as begin,
            patch("agents.execution_policy.get_run_mode", return_value="plan"),
        ):
            out = asyncio.run(invoke())
        self.assertEqual(out["supervisor_decision"]["agents"], [])
        self.assertFalse(out["supervisor_decision"]["run_agent"])
        resume.assert_not_called()
        begin.assert_not_called()

    def test_resume_keeps_only_the_custom_agent_specialists(self):
        from agents.router import apply_supervisor_gates

        out = apply_supervisor_gates(
            {"run_agent": False, "agents": []},
            tools=["coding"],
            resume_agents=[
                {"index": 0, "agent": "shell", "goal": "npm install"},
                {"index": 1, "agent": "coding", "goal": "fix the test"},
            ],
            mode="agent",
        )
        self.assertEqual([step["agent"] for step in out["agents"]], ["coding"])
        self.assertEqual(out["agents"][0]["index"], 1)
        self.assertTrue(out["run_agent"])

    def test_architect_keeps_the_plan(self):
        from agents.router import apply_supervisor_gates

        out = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"agent": "coding", "goal": "add login"}]},
            mode="architect",
        )
        self.assertEqual(out["agents"][0]["agent"], "coding")
        self.assertTrue(out["run_agent"])

    def test_compact_decision_is_not_dropped(self):
        from agents.router import apply_supervisor_gates

        out = apply_supervisor_gates(
            {"run_agent": True, "agent": "finance", "goal": "quote AAPL", "agents": []},
            mode="agent",
        )
        self.assertEqual(out["agent"], "finance")
        self.assertEqual(out["agents"][0]["goal"], "quote AAPL")
        self.assertEqual(out["agents"][0]["skill"], "market-data")
        self.assertEqual(out["agents"][0]["tool"], "finance")

    def test_finished_resume_replaces_a_new_plan(self):
        from agents.router import apply_supervisor_gates

        out = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"agent": "shell", "goal": "rm x"}]},
            resume_agents=[],
            mode="agent",
        )
        self.assertEqual(out["agents"], [])
        self.assertFalse(out["run_agent"])

    def test_ask_keeps_finance_and_drops_writes(self):
        from agents.router import apply_supervisor_gates

        decision = {
            "run_agent": True,
            "agents": [
                {"agent": "finance", "tool": "finance", "skill": "market-data", "goal": "AAPL YTD"},
                {"agent": "shell", "tool": "shell", "skill": "shell-task", "goal": "rm x"},
            ],
        }
        ask = apply_supervisor_gates(decision, mode="ask")
        self.assertEqual([step["tool"] for step in ask["agents"]], ["finance"])
        self.assertTrue(ask["run_agent"])
        self.assertEqual(ask["agent"], "finance")
        plan = apply_supervisor_gates(decision, mode="plan")
        self.assertEqual([step["tool"] for step in plan["agents"]], ["finance"])
        shell_only = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"agent": "shell", "tool": "shell", "goal": "ls"}]},
            mode="ask",
        )
        self.assertEqual(shell_only["agents"], [])
        self.assertFalse(shell_only["run_agent"])

    def test_ask_coding_mode_drops_set_value_to(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "set value to 2 in a.py"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("what is the set of tests"))
        self.assertFalse(_asks_for_edit("explain the offset in parser.py"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        readonly = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "what is the set of tests"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in readonly["agents"]], ["coding"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the offset in parser.py"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])
        mixed = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [
                    {"tool": "finance", "agent": "finance", "goal": "AAPL YTD"},
                    {"tool": "coding", "goal": goal},
                    {"tool": "shell", "goal": "echo hi"},
                ],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in mixed["agents"]], ["finance"])

    def test_ask_coding_mode_drops_turn_into(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "turn the flag into true"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("what is the turn of the century"))
        self.assertFalse(_asks_for_edit("explain the offset in parser.py"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        century = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "what is the turn of the century"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in century["agents"]], ["coding"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the offset in parser.py"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])

    def test_ask_coding_mode_drops_switch_to(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "switch the default to dark"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("explain the switch in parser.py"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the switch in parser.py"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])

    def test_ask_coding_mode_drops_bump_the_version(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "bump the version"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("explain the bump in the chart"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the bump in the chart"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])

    def test_ask_coding_mode_drops_make_return(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "make a.py return 2"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("make a list of the callers"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        listed = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "make a list of the callers"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in listed["agents"]], ["coding"])

    def test_ask_coding_mode_drops_convert_into(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "convert the flag into true"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("explain the convert function in parser.py"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the convert function in parser.py"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])

    def test_ask_coding_mode_drops_swap_for(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "swap the flag for true"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("what is a swap file"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        swap_file = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "what is a swap file"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in swap_file["agents"]], ["coding"])

    def test_ask_coding_mode_drops_flip_to(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "flip the flag to true"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("explain the flip in the animation"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the flip in the animation"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])

    def test_ask_coding_mode_drops_toggle_the(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        goal = "toggle the flag"
        self.assertTrue(_asks_for_edit(goal))
        self.assertFalse(_asks_for_edit("what is a toggle"))
        self.assertFalse(_asks_for_edit("explain the toggle in the settings"))
        gated = apply_supervisor_gates(
            {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
            mode="ask",
            coding_mode=True,
        )
        tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
        self.assertNotIn("coding", tools)
        self.assertFalse(gated["run_agent"])
        what = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "what is a toggle"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in what["agents"]], ["coding"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the toggle in the settings"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])

    def test_ask_coding_mode_drops_enable_and_disable(self):
        from agents.router import _asks_for_edit, apply_supervisor_gates

        enable = "enable the flag"
        disable = "disable the flag"
        self.assertTrue(_asks_for_edit(enable))
        self.assertTrue(_asks_for_edit(disable))
        self.assertFalse(_asks_for_edit("explain the enable function"))
        self.assertFalse(_asks_for_edit("what is a disable switch"))
        for goal in (enable, disable):
            gated = apply_supervisor_gates(
                {"run_agent": True, "agents": [{"tool": "coding", "goal": goal}]},
                mode="ask",
                coding_mode=True,
            )
            tools = [str(step.get("tool") or step.get("agent") or "") for step in gated["agents"]]
            self.assertNotIn("coding", tools)
            self.assertFalse(gated["run_agent"])
        explained = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "explain the enable function"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in explained["agents"]], ["coding"])
        what = apply_supervisor_gates(
            {
                "run_agent": True,
                "agents": [{"tool": "coding", "goal": "what is a disable switch"}],
            },
            mode="ask",
            coding_mode=True,
        )
        self.assertEqual([step["tool"] for step in what["agents"]], ["coding"])


class FinanceHeuristicTests(unittest.TestCase):
    def test_company_shares_this_year_routes_to_finance(self):
        from agents.supervisor import _heuristic_finance_task

        q = "How have Apple and Microsoft shares done this year? Keep it short."
        out = _heuristic_finance_task(q)
        self.assertIsNotNone(out)
        self.assertTrue(out["run_agent"])
        self.assertEqual(out["agents"][0]["tool"], "finance")
        self.assertEqual(out["agents"][0]["skill"], "market-data")

    def test_ask_gate_keeps_heuristic_finance_plan(self):
        from agents.router import apply_supervisor_gates
        from agents.supervisor import _heuristic_finance_task

        decision = _heuristic_finance_task(
            "How have Apple and Microsoft shares done this year? Keep it short."
        )
        gated = apply_supervisor_gates(decision, mode="ask")
        self.assertTrue(gated["run_agent"])
        self.assertEqual(gated["agents"][0]["tool"], "finance")


class WebSearchDecisionTests(unittest.TestCase):
    def test_prometheus_web_search_flag_resolves_query(self):
        from tools.web_search import resolve_web_search_query

        q = "what's happening in Iran"
        self.assertEqual(
            resolve_web_search_query(message=q, explicit="", decision={"web_search": True}),
            q,
        )
        self.assertEqual(
            resolve_web_search_query(message=q, explicit="", decision={"web_search": False}),
            "",
        )
        self.assertEqual(
            resolve_web_search_query(message=q, explicit="override", decision={"web_search": True}),
            "override",
        )

    def test_search_the_web_colon_extracts_query(self):
        from tools.web_search import resolve_web_search_query, try_extract_web_search_query

        msg = "Search the web: what is the latest stable version of Tauri?"
        self.assertEqual(
            try_extract_web_search_query(msg),
            "what is the latest stable version of Tauri?",
        )
        self.assertEqual(
            resolve_web_search_query(message=msg, explicit="", decision={"web_search": False}),
            "what is the latest stable version of Tauri?",
        )

    def test_decision_with_agents_keeps_web_search(self):
        from agents.router import apply_supervisor_gates
        from agents.supervisor import _decision_with_agents

        decision = _decision_with_agents([], "Needs fresh facts.", "", web_search=True)
        self.assertTrue(decision.get("web_search"))
        self.assertFalse(decision.get("run_agent"))
        gated = apply_supervisor_gates(decision, mode="ask")
        self.assertTrue(gated.get("web_search"))
        self.assertEqual(gated.get("agents"), [])


class SanitizeTests(unittest.TestCase):
    def test_calendar_mail_subgoal_reroutes_to_google(self):
        from agents.supervisor import _sanitize_plan_entry

        inbox = _sanitize_plan_entry("desktop", "check my inbox", "check my inbox")
        self.assertEqual(inbox["agent"], "google")
        mail = _sanitize_plan_entry("coding", "send an email to ada@example.com", "send an email to ada@example.com")
        self.assertEqual(mail["agent"], "google")
        code = _sanitize_plan_entry("desktop", "run python factorial", "run python factorial")
        self.assertEqual(code["agent"], "coding")


class RealWriteGateTests(unittest.TestCase):
    def _notebook(self, root: Path) -> Path:
        path = root / "n.ipynb"
        path.write_text(
            json.dumps({"cells": [{"cell_type": "code", "source": "print(1)\n", "outputs": [{"text": ["1\n"]}]}]}),
            encoding="utf-8",
        )
        return path

    def test_architect_blocks_notebook_and_decision_writes(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            notebook = self._notebook(root)
            ws = OverlayWorkspace(str(root))
            with patch("agents.execution_policy.get_run_mode", return_value="architect"):
                edited = dispatch(
                    ws,
                    "edit_notebook",
                    {"path": "n.ipynb", "index": 0, "source": "print(9)\n"},
                    run_id="r",
                    plan=[],
                )
                decided = dispatch(ws, "record_decision", {"text": "ship it"}, run_id="r", plan=[])
                trees = dispatch(ws, "fan_worktrees", {"count": 2}, run_id="r", plan=[])
            saved = json.loads(notebook.read_text(encoding="utf-8"))
        self.assertTrue(edited.get("blocked"))
        self.assertIn("print(1)", "".join(saved["cells"][0]["source"]))
        self.assertTrue(decided.get("blocked"))
        self.assertFalse((root / "DECISIONS.md").exists())
        self.assertTrue(trees.get("blocked"))

    def test_draft_notebook_waits_and_then_writes(self):
        from agents.hitl import resolve_approval
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            notebook = self._notebook(root)
            holds = _pending(td)
            with (
                holds[0],
                holds[1],
                holds[2],
                patch("agents.execution_policy.get_run_mode", return_value="draft"),
                patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
            ):
                result = dispatch(
                    OverlayWorkspace(str(root)),
                    "edit_notebook",
                    {"path": "n.ipynb", "index": 0, "source": "print(4)\n"},
                    run_id="r",
                    plan=[],
                )
                self.assertTrue(result.get("pending_approval"))
                self.assertIn("print(1)", "".join(json.loads(notebook.read_text(encoding="utf-8"))["cells"][0]["source"]))
                resolved = resolve_approval(result["approval_id"], True)
            saved = "".join(json.loads(notebook.read_text(encoding="utf-8"))["cells"][0]["source"])
        self.assertTrue(resolved.get("ok"), resolved)
        self.assertIn("print(4)", saved)


class DesktopGateTests(unittest.TestCase):
    def test_architect_does_not_start_the_desktop_loop(self):
        from agents.desktop_agent import run_desktop_agent

        with (
            patch("agents.execution_policy.get_run_mode", return_value="architect"),
            patch("agents.hitl.is_desktop_armed", return_value=True),
            patch("agents.desktop_agent.run_computer_use_loop") as loop,
        ):
            reply = run_desktop_agent("click the start button", api_key="k")
        loop.assert_not_called()
        self.assertIn("Architect", reply)

    def test_draft_desktop_clicks_only_after_approval(self):
        from agents.desktop_agent import run_desktop_agent
        from agents.hitl import resolve_approval

        with tempfile.TemporaryDirectory() as td:
            holds = _pending(td)
            with (
                holds[0],
                holds[1],
                holds[2],
                patch("agents.execution_policy.get_run_mode", return_value="draft"),
                patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
                patch("agents.hitl.is_desktop_armed", return_value=True),
                patch("agents.desktop_agent.run_computer_use_loop", return_value="done") as loop,
            ):
                reply = run_desktop_agent("click the start button", api_key="k", chat_id=None)
                loop.assert_not_called()
                self.assertIn("awaiting user confirmation", reply.lower())
                approval_id = reply.split("Approval ", 1)[1].rstrip(".")
                resolve_approval(approval_id, True)
        loop.assert_called_once()

    def test_approval_resolve_rechecks_the_current_mode(self):
        from agents.desktop_agent import run_desktop_agent
        from agents.hitl import resolve_approval

        with tempfile.TemporaryDirectory() as td:
            holds = _pending(td)
            mode = {"value": "draft"}

            def current_mode():
                return mode["value"]

            with (
                holds[0],
                holds[1],
                holds[2],
                patch("agents.execution_policy.get_run_mode", side_effect=current_mode),
                patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
                patch("agents.hitl.is_desktop_armed", return_value=True),
                patch("agents.desktop_agent.run_computer_use_loop", return_value="done") as loop,
            ):
                reply = run_desktop_agent("click the start button", api_key="k", chat_id=None)
                approval_id = reply.split("Approval ", 1)[1].rstrip(".")
                mode["value"] = "ask"
                resolved = resolve_approval(approval_id, True)
        loop.assert_not_called()
        self.assertFalse(resolved.get("ok"))
        self.assertTrue(resolved.get("blocked"))

    def test_pointer_action_is_blocked_in_architect_mode(self):
        from agents.computer_use.actions import execute_action

        with patch("agents.execution_policy.get_run_mode", return_value="architect"):
            out = execute_action({"action": "click", "x": 10, "y": 10})
        self.assertIn("Architect", out or "")

    def test_a_click_is_refused_when_desktop_is_not_armed(self):
        import agents.computer_use.actions as actions

        clicks = []

        class _Mouse:
            def click(self, x, y):
                clicks.append((x, y))

        previous = actions.pyautogui
        previous_flag = actions.HAS_PYAUTOGUI
        actions.pyautogui = _Mouse()
        actions.HAS_PYAUTOGUI = True
        try:
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("agents.hitl.is_desktop_armed", return_value=False),
                patch("agents.hitl.needs_approval", return_value=False),
            ):
                out = actions.execute_action({"action": "click", "x": 12, "y": 34})
        finally:
            actions.pyautogui = previous
            actions.HAS_PYAUTOGUI = previous_flag
        self.assertIn("not armed", (out or "").lower())
        self.assertEqual(clicks, [])

    def test_low_risk_auto_still_refuses_a_click_without_approval(self):
        import agents.computer_use.actions as actions

        clicks = []

        class _Mouse:
            def click(self, x, y):
                clicks.append((x, y))

        previous = actions.pyautogui
        previous_flag = actions.HAS_PYAUTOGUI
        actions.pyautogui = _Mouse()
        actions.HAS_PYAUTOGUI = True
        try:
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("agents.hitl.is_desktop_armed", return_value=True),
                patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
            ):
                out = actions.execute_action({"action": "click", "x": 12, "y": 34})
        finally:
            actions.pyautogui = previous
            actions.HAS_PYAUTOGUI = previous_flag
        self.assertIn("confirmation", (out or "").lower())
        self.assertEqual(clicks, [])


class SweGateTests(unittest.TestCase):
    def test_critic_stops_after_two_retries(self):
        from agents.swe_loop import run_swe_loop

        calls = {"n": 0}

        def llm(*_args, **_kwargs):
            calls["n"] += 1
            return json.dumps({"tool": "finish", "args": {"summary": "done"}})

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            with (
                patch("tools.artifact_store.data_root", return_value=root),
                patch("agents.swe_loop._llm_json", side_effect=llm),
                patch(
                    "agents.swe_loop.critic_evaluate",
                    return_value={"passed": False, "score": 0.1, "issues": ["still wrong"], "retry_instructions": "fix"},
                ),
            ):
                run_swe_loop("change a", str(root), api_key="", max_steps=18)
        self.assertEqual(calls["n"], 3)

    def test_a_high_critic_score_does_not_pass_a_rejection(self):
        from agents.swe_loop import run_swe_loop

        calls = {"n": 0}

        def llm(*_args, **_kwargs):
            calls["n"] += 1
            return json.dumps({"tool": "finish", "args": {"summary": "done"}})

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            with (
                patch("tools.artifact_store.data_root", return_value=root),
                patch("agents.swe_loop._llm_json", side_effect=llm),
                patch(
                    "agents.swe_loop.critic_evaluate",
                    return_value={"passed": False, "score": 0.9, "issues": ["still wrong"], "retry_instructions": "fix"},
                ),
            ):
                run_swe_loop("change a", str(root), api_key="", max_steps=18)
        self.assertEqual(calls["n"], 3)

    def test_architect_apply_does_not_touch_the_tree(self):
        from agents.swe_loop import run_swe_loop

        script = [
            json.dumps({"tool": "apply_patch", "args": {"path": "a.py", "old": "x = 1\n", "new": "x = 2\n"}}),
            json.dumps({"tool": "run_tests", "args": {}}),
            json.dumps({"tool": "finish", "args": {"summary": "patched"}}),
        ]

        def llm(*_args, **_kwargs):
            return script.pop(0)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            with (
                patch("tools.artifact_store.data_root", return_value=root),
                patch("agents.execution_policy.get_run_mode", return_value="architect"),
                patch("agents.swe_loop._llm_json", side_effect=llm),
                patch("agents.swe_tools.run_python_tests", return_value={"passed": True, "ok": True, "summary": "ok"}),
                patch("agents.swe_tools.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_tools.lsp_check_python", return_value={"ok": True}),
                patch(
                    "agents.swe_loop.critic_evaluate",
                    return_value={"passed": True, "score": 1, "issues": []},
                ),
            ):
                reply, meta = run_swe_loop("change a", str(root), api_key="", apply_writes=True)
            self.assertEqual((root / "a.py").read_text(encoding="utf-8"), "x = 1\n")
            self.assertIn("Changed files: (none)", reply)
            self.assertFalse((root / ".prometheus" / "architect-proposal.md").exists())
            proposal = str(meta.get("architect_proposal") or "")
        self.assertIn("Architect proposal", proposal)
        self.assertIn("Architect proposal", reply)
        self.assertIn("architect proposal is saved", reply.lower())


class ApprovalPathTests(unittest.TestCase):
    def test_listing_approvals_does_not_create_the_memory_dir(self):
        from agents import hitl

        saved_loaded = hitl._LOADED
        saved_pending = dict(hitl._PENDING)
        hitl._LOADED = False
        hitl._PENDING.clear()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with patch("agents.hitl.data_root", return_value=root):
                    self.assertEqual(hitl.list_pending(), [])
                    self.assertFalse((root / "memory").exists())
                    args = {"command": "dir"}
                    saved = hitl.enqueue_approval(
                        kind="shell",
                        summary="run dir",
                        args=args,
                        chat_id=None,
                    )
                    self.assertTrue(saved.get("id"))
                    self.assertTrue((root / "memory" / "pending_approvals.json").is_file())
                    listed = hitl.list_pending()
                    self.assertEqual(listed[0]["summary"], "run dir")
                    args["command"] = "CHANGED"
                    listed[0]["args"]["command"] = "CHANGED"
                    saved["args"]["command"] = "CHANGED"
                    again = hitl.list_pending()
                    self.assertEqual(again[0]["args"]["command"], "dir")
                    self.assertEqual(hitl._PENDING[saved["id"]]["args"]["command"], "dir")
                    ran: list[str] = []
                    waiting = hitl.enqueue_approval(
                        kind="shell",
                        summary="run dir",
                        args={"command": "dir"},
                        chat_id=None,
                        execute=lambda: ran.append("ran") or "ran",
                    )
                    with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                        held = hitl.resolve_approval(waiting["id"], True)
                    self.assertFalse(held.get("ok"), held)
                    self.assertIn("Ask", held.get("error") or "")
                    self.assertEqual(ran, [])
                    self.assertEqual(hitl._PENDING[waiting["id"]]["status"], "pending")
        finally:
            hitl._LOADED = saved_loaded
            hitl._PENDING.clear()
            hitl._PENDING.update(saved_pending)

    def test_a_second_resolve_does_not_run_the_stored_action(self):
        from agents import hitl

        saved_loaded = hitl._LOADED
        saved_pending = dict(hitl._PENDING)
        hitl._LOADED = False
        hitl._PENDING.clear()
        calls = {"n": 0}

        def execute():
            calls["n"] += 1
            return "ran"

        try:
            with tempfile.TemporaryDirectory() as td:
                with patch("agents.hitl.data_root", return_value=Path(td)):
                    pending = hitl.enqueue_approval(
                        kind="note",
                        summary="keep this",
                        args={"text": "hi"},
                        chat_id=None,
                        execute=execute,
                    )
                    first = hitl.resolve_approval(pending["id"], True)
                    second = hitl.resolve_approval(pending["id"], True)
            self.assertTrue(first.get("ok"), first)
            self.assertEqual(first.get("result"), "ran")
            self.assertEqual(calls["n"], 1)
            self.assertFalse(second.get("ok"))
            self.assertEqual(second.get("error"), "already_resolved")
            self.assertEqual(calls["n"], 1)
        finally:
            hitl._LOADED = saved_loaded
            hitl._PENDING.clear()
            hitl._PENDING.update(saved_pending)


class PendingFileTests(unittest.TestCase):
    def test_a_huge_approval_file_is_not_loaded(self):
        from agents import hitl

        saved_loaded = hitl._LOADED
        saved_pending = dict(hitl._PENDING)
        hitl._LOADED = False
        hitl._PENDING.clear()
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "pending_approvals.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / "memory").mkdir()
                path = root / "memory" / "pending_approvals.json"
                path.write_text(
                    '[{"id":"a1","status":"pending","summary":"KEEP' + ("A" * 80) + 'SECRET-TAIL","created_at":1}]',
                    encoding="utf-8",
                )
                before = path.read_bytes()
                with (
                    patch("agents.hitl.data_root", return_value=root),
                    patch("agents.hitl._PENDING_FILE_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    listed = hitl.list_pending()
                    added = hitl.enqueue_approval(kind="shell", summary="KEEP", args={})
                self.assertEqual(listed, [])
                self.assertEqual(added["summary"], "KEEP")
                self.assertEqual(reads, [])
                self.assertEqual(path.read_bytes(), before)
                self.assertNotIn("SECRET-TAIL", str(listed) + str(added))
        finally:
            hitl._LOADED = saved_loaded
            hitl._PENDING.clear()
            hitl._PENDING.update(saved_pending)

    def test_a_corrupt_approval_file_is_not_replaced(self):
        from agents import hitl

        saved_loaded = hitl._LOADED
        saved_pending = dict(hitl._PENDING)
        hitl._LOADED = False
        hitl._PENDING.clear()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / "memory").mkdir()
                path = root / "memory" / "pending_approvals.json"
                original = b'[{"id":"a1","status":"pending","summary":"keep me"}]TRAILING'
                path.write_bytes(original)
                with patch("agents.hitl.data_root", return_value=root):
                    listed = hitl.list_pending()
                    hitl.enqueue_approval(kind="shell", summary="new", args={})
                self.assertEqual(listed, [])
                self.assertEqual(path.read_bytes(), original)
        finally:
            hitl._LOADED = saved_loaded
            hitl._PENDING.clear()
            hitl._PENDING.update(saved_pending)


class CodingHarnessMayWriteTests(unittest.TestCase):
    def test_freeze_allows_the_fast_path_for_agent_only(self):
        from agents.execution_policy import coding_harness_may_write

        for mode in ("ask", "plan", "architect", "draft"):
            with patch("agents.execution_policy.get_run_mode", return_value=mode):
                self.assertFalse(coding_harness_may_write(), mode)
        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            self.assertTrue(coding_harness_may_write())

    def test_coding_freeze_flags_default_safe_and_env_overrides(self):
        import os

        from config import (
            coding_engine_v2_enabled,
            patch_pipeline_v2_enabled,
            sandbox_enforced,
            verification_v2_enabled,
        )

        self.assertTrue(coding_engine_v2_enabled())
        self.assertTrue(patch_pipeline_v2_enabled())
        self.assertTrue(sandbox_enforced())
        self.assertTrue(verification_v2_enabled())
        keys = {
            "PROMETHEUS_CODING_ENGINE_V2": "1",
            "PROMETHEUS_PATCH_PIPELINE_V2": "0",
            "PROMETHEUS_SANDBOX_ENFORCED": "0",
            "PROMETHEUS_VERIFICATION_V2": "0",
        }
        previous = {name: os.environ.get(name) for name in keys}
        os.environ.update(keys)
        try:
            self.assertTrue(coding_engine_v2_enabled())
            self.assertFalse(patch_pipeline_v2_enabled())
            self.assertFalse(sandbox_enforced())
            self.assertFalse(verification_v2_enabled())
            from agents.execution_policy import coding_harness_may_write

            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                self.assertFalse(coding_harness_may_write())
            with patch("agents.execution_policy.get_run_mode", return_value="plan"):
                self.assertFalse(coding_harness_may_write())
            with patch("agents.execution_policy.get_run_mode", return_value="draft"):
                self.assertFalse(coding_harness_may_write())
        finally:
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


class SimpleChatFastPathTests(unittest.TestCase):
    def test_greetings_skip_the_supervisor_llm(self):
        from agents.supervisor import compute_supervisor_decision, _heuristic_simple_chat

        for text in ("Hi", "hello!", "Hey there", "thanks", "ok", "what's up?"):
            hit = _heuristic_simple_chat(text)
            self.assertIsNotNone(hit, text)
            self.assertFalse(hit["run_agent"], text)
            self.assertEqual(hit["agents"], [], text)

        with patch(
            "agents.supervisor.get_llm_client",
            side_effect=AssertionError("supervisor LLM must not run for Hi"),
        ):
            out = compute_supervisor_decision("k", "xai", "Hi")
        self.assertFalse(out["run_agent"])
        self.assertEqual(out["agents"], [])
        self.assertIn("Fast path", out.get("reasoning") or "")

    def test_real_tasks_still_reach_the_planner(self):
        from agents.supervisor import _heuristic_simple_chat

        for text in (
            "fix the login bug",
            "run pytest",
            "open chrome and book a flight",
            "schedule a meeting tomorrow",
            "search for the latest news on AI",
            "edit backend/main.py",
        ):
            self.assertIsNone(_heuristic_simple_chat(text), text)


if __name__ == "__main__":
    unittest.main()
