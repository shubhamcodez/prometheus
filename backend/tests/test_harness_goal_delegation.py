"""Delegation quality: one step when the scope is one, slots, conflicts, and context."""
from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


def _run_plan(state, fake):
    from agents.router import _run_agent_plan_body

    with (
        patch("agents.skill_subagent.run_subagent", side_effect=fake),
        patch("agents.skill_subagent.load_task_brief_text", return_value="BRIEF-CANONICAL"),
    ):
        return asyncio.run(_run_agent_plan_body(state))


class DelegationContextTests(unittest.TestCase):
    def test_brief_includes_criteria_files_decisions_and_task_brief(self):
        from agents.skill_subagent import brief_for_subagent, run_subagent

        text, _names = brief_for_subagent(
            "fix parser.py",
            completion=["Tests pass"],
            constraints=["Stay in the workspace"],
            files_touched=["parser.py"],
            decisions="Use the overlay.",
            task_brief="BRIEF-CANONICAL",
        )
        self.assertTrue(text.startswith("fix parser.py"))
        self.assertIn("Tests pass", text)
        self.assertIn("Stay in the workspace", text)
        self.assertIn("parser.py", text)
        self.assertIn("Use the overlay.", text)
        self.assertIn("BRIEF-CANONICAL", text)
        self.assertIn("Completion criteria:", text)
        self.assertIn("Task brief:", text)
        from tools.skills import display_goal

        self.assertEqual(display_goal(text), "fix parser.py")

        with patch("agents.coding_agent.run_coding_agent", return_value=("ok", None)) as coding:
            run_subagent(
                "fix parser.py",
                "code-task",
                tool="coding",
                api_key="k",
                completion=["Tests pass"],
                constraints=["Stay in the workspace"],
                files_touched=["src/parser.py"],
                decisions="Use the overlay.",
                task_brief="BRIEF-CANONICAL",
            )
        brief = coding.call_args.args[0]
        self.assertTrue(brief.startswith("fix parser.py"))
        self.assertIn("Tests pass", brief)
        self.assertIn("BRIEF-CANONICAL", brief)
        self.assertIn("src/parser.py", brief)

    def test_task_brief_is_empty_when_the_module_is_missing(self):
        from agents.skill_subagent import load_task_brief_text

        with patch("agents.skill_subagent._import_task_brief", side_effect=ImportError("not ready")):
            self.assertEqual(load_task_brief_text({"goal": "fix parser.py"}), "")

        def build(source):
            return {"goal": source.get("goal")}

        def render(brief):
            return f"GOAL {brief['goal']}"

        with patch("agents.skill_subagent._import_task_brief", return_value=(build, render)):
            self.assertEqual(load_task_brief_text({"goal": "fix parser.py"}), "GOAL fix parser.py")

    def test_live_task_brief_api_keeps_the_goal(self):
        from agents.skill_subagent import load_task_brief_text

        text = load_task_brief_text(
            {
                "original_request": "Fix the parser without dropping the original request",
                "goal": "Keep the parser fix",
                "constraints": ["Stay in the workspace"],
                "chat_id": "missing-chat-for-harness-goal",
                "provider": "local",
                "max_chars": 4000,
            }
        )
        self.assertIn("TASK STATE", text)
        self.assertIn("Fix the parser without dropping the original request", text)
        self.assertIn("Keep the parser fix", text)
        self.assertIn("Stay in the workspace", text)
        self.assertNotIn("(empty —", text)

        tight = load_task_brief_text(
            {
                "original_request": "Fix the parser " + ("and retain this fact " * 30),
                "goal": "Keep the parser fix",
                "constraints": ["Stay in the workspace"],
                "max_chars": 220,
            }
        )
        self.assertIn("[truncated]", tight)
        self.assertLessEqual(len(tight), 220)

    def test_peer_handoff_carries_criteria_and_boundary(self):
        from custom_agents.dialogue import delegate_turn

        calls = {}

        class Client:
            def chat(self, api_key, message, system_content=None, **kwargs):
                calls["message"] = message
                calls["system"] = system_content
                return "Three messages need a reply."

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        with (
            patch("custom_agents.store.data_root", return_value=root),
            patch("memory.chat_log.create_new_chat", side_effect=["c1", "c2"]),
            patch("memory.chat_log.rename_chat"),
            patch("memory.chat_log.append_chat_log"),
            patch("agents.models.get_llm_client", return_value=Client()),
            patch("agents.skill_subagent.load_task_brief_text", return_value="PEER-BRIEF"),
        ):
            from custom_agents.store import create_agent, set_scope, update_agent

            caller = create_agent(name="Lead")
            peer = create_agent(name="Inbox")
            set_scope(caller["id"], ready=True, scope={"outcome": "coordinate"})
            set_scope(
                peer["id"],
                ready=True,
                scope={"outcome": "sort mail", "boundary": "Never send mail"},
            )
            # Disjoint grants → prompt-only path still carries brief/boundary (F23).
            update_agent(caller["id"], {"tools": ["coding"]})
            update_agent(peer["id"], {"tools": ["google"]})
            reply = delegate_turn(
                {**caller, "scope_ready": True, "tools": ["coding"]},
                "Ask Inbox to draft the morning summary",
                api_key="k",
                provider="openai",
            )
        self.assertIn("prompt-only", reply.lower())
        self.assertIn("Three messages need a reply.", reply)
        self.assertIn("From Lead:", calls["message"])
        self.assertIn("Completion criteria:", calls["system"])
        self.assertIn("Do not ask a third agent.", calls["system"])
        self.assertIn("Never send mail", calls["system"])
        self.assertIn("PEER-BRIEF", calls["system"])


class PlanShapeTests(unittest.TestCase):
    def test_same_goal_and_same_files_collapse_to_one_step(self):
        from agents.supervisor import shape_delegation_plan

        agents = [
            {"tool": "coding", "skill": "code-task", "goal": "Fix parser.py"},
            {"tool": "coding", "skill": "code-task", "goal": "Fix parser.py"},
        ]
        shaped = shape_delegation_plan(agents, "Fix parser.py")
        self.assertEqual(len(shaped), 1)
        self.assertEqual(shaped[0]["goal"], "Fix parser.py")

    def test_one_coding_scope_is_not_fanned_out(self):
        from agents.supervisor import _decision_with_agents, shape_delegation_plan

        agents = [
            {"tool": "coding", "agent": "coding", "skill": "code-task", "goal": "Fix the bug in parser.py"},
            {"tool": "coding", "agent": "coding", "skill": "code-task", "goal": "Add tests for parser.py"},
        ]
        shaped = shape_delegation_plan(agents, "Fix the bug in parser.py")
        self.assertEqual(len(shaped), 1)
        self.assertIn("parser.py", shaped[0]["goal"])
        self.assertIn("Add tests for parser.py", shaped[0]["goal"])

        decision = _decision_with_agents(agents, "split", "", user_message="Fix the bug in parser.py")
        self.assertEqual(len(decision["agents"]), 1)
        self.assertTrue(decision["run_agent"])

        disjoint = shape_delegation_plan(
            [
                {"tool": "coding", "goal": "Fix parser.py"},
                {"tool": "coding", "goal": "Fix cli.py"},
            ],
            "Fix parser.py and cli.py",
        )
        self.assertEqual(len(disjoint), 2)

    def test_parallel_request_keeps_independent_plugin_calls(self):
        from agents.supervisor import shape_delegation_plan

        agents = [
            {"tool": "mcp", "skill": "plugin-task", "goal": "Use Desk tool ping"},
            {"tool": "mcp", "skill": "plugin-task", "goal": "Use Desk tool list"},
        ]
        self.assertEqual(len(shape_delegation_plan(agents, "check Desk")), 2)

    def test_ten_step_cap_stays_ten(self):
        from agents.supervisor import MAX_AGENTS_PER_PLAN, shape_delegation_plan

        agents = [{"tool": "coding", "goal": f"Edit file{i}.py"} for i in range(12)]
        shaped = shape_delegation_plan(agents, "in parallel edit each file")
        self.assertEqual(MAX_AGENTS_PER_PLAN, 10)
        self.assertEqual(len(shaped), 10)

    def test_runner_does_not_launch_a_second_worker_for_one_scope(self):
        calls = []

        def fake(goal, skill_name="", **kwargs):
            calls.append({"goal": goal, **kwargs})
            return "edited", None

        result = _run_plan(
            {
                "message": "Fix the bug in parser.py",
                "api_key": "k",
                "provider": "openai",
                "supervisor_decision": {
                    "agents": [
                        {"tool": "coding", "skill": "code-task", "goal": "Fix the bug in parser.py"},
                        {"tool": "coding", "skill": "code-task", "goal": "Add tests for parser.py"},
                    ]
                },
                "task_spec": {
                    "success_criteria": ["Tests pass"],
                    "constraints": ["Stay in the workspace"],
                },
            },
            fake,
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("Add tests for parser.py", calls[0]["goal"])
        self.assertIn("Tests pass", calls[0]["completion"])
        self.assertEqual(calls[0]["task_brief"], "BRIEF-CANONICAL")
        self.assertEqual(result["reply"].count("### "), 1)
        self.assertNotIn("### Conflict", result["reply"])


class SlotAndWaveTests(unittest.TestCase):
    def test_missing_budget_falls_back_to_one_slot(self):
        import agents.hardware as hardware
        from agents.router import local_inference_slots, local_slot_available

        with patch.object(hardware, "inference_budget", side_effect=RuntimeError("no budget"), create=True):
            self.assertEqual(local_inference_slots(), 1)
        with patch.object(hardware, "inference_budget", return_value={"max_concurrent_local_slots": 0}, create=True):
            self.assertEqual(local_inference_slots(), 1)
        with patch.object(hardware, "inference_budget", return_value={"max_concurrent_local_slots": 2}, create=True):
            self.assertEqual(local_inference_slots(), 2)
        with patch.object(hardware, "inference_budget", return_value={"max_concurrent_local_slots": 99}, create=True):
            self.assertEqual(local_inference_slots(), 10)
        self.assertFalse(local_slot_available(1, slots=1))
        self.assertTrue(local_slot_available(1, slots=2))
        self.assertTrue(local_slot_available(0, slots=1))

    def test_wave_cap_reads_the_cached_plan_without_a_probe(self):
        import agents.hardware as hardware
        from agents.router import execution_waves, local_inference_slots

        probes = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            if allow_probe:
                raise AssertionError(f"hardware probe allow_probe={allow_probe}")
            return {"max_concurrent_local_slots": 2}

        plan = [
            {"tool": "coding", "goal": "Edit a.py"},
            {"tool": "coding", "goal": "Edit b.py"},
            {"tool": "coding", "goal": "Edit c.py"},
        ]
        with patch.object(hardware, "inference_budget", budget):
            self.assertEqual(local_inference_slots(), 2)
            self.assertEqual(execution_waves(plan, provider="local"), [[0, 1], [2]])
            self.assertEqual(execution_waves(plan, provider="npu"), [[0, 1], [2]])
            before_cloud = len(probes)
            self.assertEqual(execution_waves(plan, provider="openai"), [[0, 1, 2]])
            self.assertEqual(len(probes), before_cloud)
        self.assertEqual(probes, [False, False, False])

    def test_local_slot_serializes_and_cloud_runs_disjoint_files_together(self):
        from agents.router import execution_waves

        plan = [
            {"tool": "coding", "goal": "Edit a.py"},
            {"tool": "coding", "goal": "Edit b.py"},
            {"tool": "coding", "goal": "Edit c.py"},
        ]
        with patch("agents.router.local_inference_slots", return_value=1):
            self.assertEqual(execution_waves(plan, provider="local"), [[0], [1], [2]])
        with patch("agents.router.local_inference_slots", return_value=2):
            self.assertEqual(execution_waves(plan, provider="local"), [[0, 1], [2]])
        self.assertEqual(execution_waves(plan, provider="openai"), [[0, 1, 2]])
        shells = [
            {"tool": "shell", "goal": "git status"},
            {"tool": "shell", "goal": "git diff"},
        ]
        self.assertEqual(execution_waves(shells, provider="openai"), [[0], [1]])
        dependent = [
            {"tool": "coding", "goal": "Edit a.py"},
            {"tool": "coding", "goal": "Edit b.py using the result"},
        ]
        self.assertEqual(execution_waves(dependent, provider="openai"), [[0], [1]])
        same = [
            {"tool": "coding", "goal": "Edit parser.py"},
            {"tool": "coding", "goal": "Retest parser.py"},
        ]
        self.assertEqual(execution_waves(same, provider="openai"), [[0], [1]])

    def test_one_slot_keeps_local_and_npu_in_separate_waves(self):
        """One slot keeps a local plan and an npu plan in separate waves.

        A coding plan is local or npu for every step. With one slot those two
        providers each get a wave per step. OpenAI still shares one wave.
        The generation lease is a separate check.
        """
        import agents.hardware as hardware
        from agents.router import execution_waves, local_inference_slots, provider_uses_local_inference

        probes = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            if allow_probe:
                raise AssertionError(f"hardware probe allow_probe={allow_probe}")
            return {"max_concurrent_local_slots": 1}

        plan = [
            {"tool": "coding", "skill": "code-task", "goal": "Edit a.py"},
            {"tool": "coding", "skill": "code-task", "goal": "Edit b.py"},
        ]
        with patch.object(hardware, "inference_budget", budget):
            self.assertEqual(local_inference_slots(), 1)
            local_waves = execution_waves(plan, provider="local")
            npu_waves = execution_waves(plan, provider="npu")
            before_cloud = len(probes)
            cloud_waves = execution_waves(plan, provider="openai")
            self.assertEqual(len(probes), before_cloud)
        self.assertEqual(probes, [False, False, False])
        self.assertTrue(provider_uses_local_inference("local"))
        self.assertTrue(provider_uses_local_inference("npu"))
        self.assertFalse(provider_uses_local_inference("openai"))
        self.assertEqual(local_waves, [[0], [1]])
        self.assertEqual(npu_waves, [[0], [1]])
        self.assertEqual(sorted(index for wave in npu_waves for index in wave), [0, 1])
        self.assertNotIn([0, 1], local_waves)
        self.assertNotIn([0, 1], npu_waves)
        self.assertEqual(cloud_waves, [[0, 1]])

    def test_runner_overlaps_cloud_steps_and_serializes_local_steps(self):
        def _drive(provider, slots):
            state = {"in": 0, "max": 0, "overlapped": False}
            lock = threading.Lock()
            barrier = threading.Barrier(2)

            def fake(goal, skill_name="", **kwargs):
                with lock:
                    state["in"] += 1
                    state["max"] = max(state["max"], state["in"])
                try:
                    barrier.wait(0.4)
                    state["overlapped"] = True
                except threading.BrokenBarrierError:
                    pass
                finally:
                    with lock:
                        state["in"] -= 1
                return f"done {goal}", None

            with patch("agents.router.local_inference_slots", return_value=slots):
                _run_plan(
                    {
                        "message": "Edit parser.py and cli.py",
                        "api_key": "k",
                        "provider": provider,
                        "supervisor_decision": {
                            "reasoning": "Use the overlay.",
                            "agents": [
                                {"tool": "coding", "skill": "code-task", "goal": "Edit parser.py"},
                                {"tool": "coding", "skill": "code-task", "goal": "Edit cli.py"},
                            ],
                        },
                        "task_spec": {
                            "success_criteria": ["Tests pass"],
                            "constraints": ["Stay in the workspace"],
                        },
                    },
                    fake,
                )
            return state

        cloud = _drive("openai", 4)
        self.assertGreaterEqual(cloud["max"], 2)
        self.assertTrue(cloud["overlapped"])
        local = _drive("local", 1)
        self.assertEqual(local["max"], 1)
        self.assertFalse(local["overlapped"])


class ConflictAndIsolationTests(unittest.TestCase):
    def test_conflicting_writer_results_stay_visible(self):
        from agents.control_loop import find_result_conflicts

        calls = []

        def fake(goal, skill_name="", **kwargs):
            calls.append({"goal": goal, **kwargs})
            if len(calls) == 1:
                reply = "HEAD " + ("x" * 800) + " TAIL-MARKER-XYZ"
            else:
                reply = "RAISE-ERROR"
            return reply, None

        result = _run_plan(
            {
                "message": "in parallel edit parser.py",
                "api_key": "k",
                "provider": "openai",
                "supervisor_decision": {
                    "reasoning": "Use the overlay.",
                    "agents": [
                        {"tool": "coding", "skill": "code-task", "goal": "Edit parser.py"},
                        {"tool": "coding", "skill": "code-task", "goal": "Edit parser.py again"},
                    ],
                },
                "task_spec": {"success_criteria": ["Tests pass"], "constraints": ["Stay in the workspace"]},
            },
            fake,
        )
        self.assertEqual(len(calls), 2)
        self.assertNotIn("untrusted context", calls[0]["goal"])
        self.assertNotIn("TAIL-MARKER-XYZ", calls[0]["goal"])
        self.assertIn("untrusted context", calls[1]["goal"])
        self.assertIn("HEAD", calls[1]["goal"])
        self.assertNotIn("TAIL-MARKER-XYZ", calls[1]["goal"])
        self.assertIn("Tests pass", calls[0]["completion"])
        self.assertEqual(calls[0]["task_brief"], "BRIEF-CANONICAL")
        self.assertIn("Use the overlay.", calls[0]["decisions"])
        self.assertIn("Stay in the workspace", calls[0]["constraints"])
        self.assertIn("HEAD", result["reply"])
        self.assertIn("RAISE-ERROR", result["reply"])
        self.assertIn("### Conflict", result["reply"])
        self.assertIn("`parser.py`", result["reply"])
        self.assertTrue(result["delegation_conflicts"])

        same = find_result_conflicts(
            [
                {"index": 0, "tool": "coding", "title": "A", "reply": "edited parser.py", "files": ["parser.py"], "status": "complete"},
                {"index": 1, "tool": "coding", "title": "B", "reply": "edited parser.py", "files": ["parser.py"], "status": "complete"},
            ]
        )
        self.assertEqual(same, [])
        blocked = find_result_conflicts(
            [
                {"index": 0, "tool": "coding", "title": "A", "reply": "awaiting", "files": ["parser.py"], "status": "blocked"},
                {"index": 1, "tool": "coding", "title": "B", "reply": "other", "files": ["parser.py"], "status": "complete"},
            ]
        )
        self.assertEqual(blocked, [])

    def test_parallel_steps_do_not_see_each_others_goals(self):
        calls = []

        def fake(goal, skill_name="", **kwargs):
            calls.append({"goal": goal, "files": list(kwargs.get("files_touched") or [])})
            return "edited", None

        _run_plan(
            {
                "message": "Edit parser.py and cli.py",
                "api_key": "k",
                "provider": "openai",
                "supervisor_decision": {
                    "agents": [
                        {"tool": "coding", "skill": "code-task", "goal": "Edit only parser.py"},
                        {"tool": "coding", "skill": "code-task", "goal": "Edit only cli.py"},
                    ]
                },
            },
            fake,
        )
        self.assertEqual(len(calls), 2)
        parser = next(item for item in calls if "parser.py" in item["goal"])
        cli = next(item for item in calls if "cli.py" in item["goal"])
        self.assertNotIn("untrusted context", parser["goal"])
        self.assertNotIn("untrusted context", cli["goal"])
        self.assertNotIn("cli.py", parser["goal"])
        self.assertNotIn("parser.py", cli["goal"])
        self.assertEqual(parser["files"], [])
        self.assertEqual(cli["files"], [])

    def test_blocked_approval_stops_the_later_step(self):
        from agents.lifecycles.specialist import SpecialistOutcome, classify_specialist_outcome
        from agents.tasks import remaining_plan

        self.assertEqual(
            classify_specialist_outcome(
                "coding",
                "Awaiting user confirmation",
                {"ok": False, "pending_approval": True},
            ),
            SpecialistOutcome.BLOCKED,
        )
        calls = []

        def fake(goal, skill_name="", **kwargs):
            calls.append(goal)
            return "Awaiting user confirmation", {"pending_approval": True}

        result = _run_plan(
            {
                "message": "list files then edit parser.py",
                "api_key": "k",
                "provider": "openai",
                "supervisor_decision": {
                    "agents": [
                        {"tool": "shell", "skill": "shell-task", "goal": "list the directory"},
                        {"tool": "coding", "skill": "code-task", "goal": "Edit parser.py"},
                    ]
                },
            },
            fake,
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("Awaiting user confirmation", result["reply"])
        self.assertNotIn("### Conflict", result["reply"])
        leftover = remaining_plan(
            {
                "goal": "edit",
                "plan": [
                    {"agent": "coding", "goal": "Edit parser.py", "status": "blocked"},
                    {"agent": "coding", "goal": "Edit cli.py", "status": "pending"},
                ],
            }
        )
        self.assertEqual([step["goal"] for step in leftover], ["Edit parser.py", "Edit cli.py"])

    def test_resume_keeps_both_steps(self):
        calls = []

        def fake(goal, skill_name="", **kwargs):
            calls.append(goal)
            return "edited", None

        _run_plan(
            {
                "message": "Fix parser.py",
                "resume_task_id": "t-resume",
                "api_key": "k",
                "provider": "openai",
                "supervisor_decision": {
                    "agents": [
                        {"tool": "coding", "skill": "code-task", "goal": "Fix parser.py"},
                        {"tool": "coding", "skill": "code-task", "goal": "Add tests for parser.py"},
                    ]
                },
            },
            fake,
        )
        self.assertEqual(len(calls), 2)


class GateAndScheduleTests(unittest.TestCase):
    def test_ask_and_plan_still_drop_write_tools(self):
        from agents.router import apply_supervisor_gates
        from agents.supervisor import shape_delegation_plan

        decision = {
            "run_agent": True,
            "agents": [
                {"agent": "finance", "tool": "finance", "skill": "market-data", "goal": "AAPL YTD"},
                {"agent": "shell", "tool": "shell", "skill": "shell-task", "goal": "rm x"},
                {"agent": "coding", "tool": "coding", "skill": "code-task", "goal": "Edit parser.py"},
            ],
        }
        for mode in ("ask", "plan"):
            gated = apply_supervisor_gates(decision, mode=mode)
            self.assertEqual([step["tool"] for step in gated["agents"]], ["finance"])
            shaped = shape_delegation_plan(gated["agents"], "AAPL YTD and rm x")
            self.assertEqual([step["tool"] for step in shaped], ["finance"])
        architect = apply_supervisor_gates(decision, mode="architect")
        self.assertEqual(
            [step["tool"] for step in architect["agents"]],
            ["finance", "shell", "coding"],
        )

    def test_a_coding_task_without_a_clock_is_not_scheduled(self):
        from agents.orchestrator_schedule import parse_user_schedule

        with patch("config.in_quiet_hours", return_value=False):
            self.assertIsNone(parse_user_schedule("Fix parser.py and cli.py"))
            saved = parse_user_schedule("remind me in 30 minutes to check the build")
        self.assertIsNotNone(saved)
        self.assertEqual(saved["kind"], "once")

    def test_explore_keeps_its_own_short_history(self):
        from agents.subagents import _trim_explore_history

        history = [{"role": "user", "content": "Find the bug"}]
        history += [{"role": "assistant", "content": f"dump {i} " + ("x" * 40)} for i in range(10)]
        trimmed = _trim_explore_history(history, ["parser.py"])
        self.assertLess(len(trimmed), len(history))
        self.assertIn("Find the bug", trimmed[0]["content"])
        self.assertIn("parser.py", trimmed[0]["content"])
        self.assertNotIn("dump 0", trimmed[0]["content"])


if __name__ == "__main__":
    unittest.main()
