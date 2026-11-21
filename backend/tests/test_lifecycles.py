"""Explicit lifecycle machines: states, legal transitions, call-site wiring."""
from __future__ import annotations

import unittest

from agents.lifecycles import (
    ActionRisk,
    ApprovalStatus,
    BrowserPhase,
    ChessPhase,
    DesktopPhase,
    IllegalTransition,
    OfferPhase,
    PlanStepStatus,
    RunMode,
    RunStatus,
    SpecialistOutcome,
    TaskStatus,
    VoicePhase,
    advance_plan_step,
    classify_specialist_outcome,
    derive_task_status,
    finish_run_status,
    resolve_approval_status,
    set_browser_phase,
    set_desktop_phase,
    set_voice_phase,
    start_run_status,
)
from agents.lifecycles.mode import autonomy_needs_approval, parse_run_mode
from agents.lifecycles.schedule import set_offer_phase
from custom_agents.scope_lifecycle import ScopePhase, advance_scope, phase_from_scope


class TaskLifecycleTests(unittest.TestCase):
    def test_derive_waiting_approval(self):
        plan = [{"status": "blocked"}, {"status": "pending"}]
        self.assertEqual(
            derive_task_status(plan, pending_approval=True),
            TaskStatus.WAITING_APPROVAL,
        )

    def test_advance_plan_activates_next(self):
        plan = [
            {"status": PlanStepStatus.ACTIVE.value},
            {"status": PlanStepStatus.PENDING.value},
        ]
        advance_plan_step(plan, 0, PlanStepStatus.COMPLETE)
        self.assertEqual(plan[0]["status"], PlanStepStatus.COMPLETE.value)
        self.assertEqual(plan[1]["status"], PlanStepStatus.ACTIVE.value)


class RunLifecycleTests(unittest.TestCase):
    def test_cancelled_stays_cancelled_on_restart(self):
        self.assertEqual(start_run_status(RunStatus.CANCELLED), RunStatus.CANCELLED)

    def test_finish_from_running(self):
        self.assertEqual(finish_run_status(RunStatus.RUNNING, "complete"), RunStatus.COMPLETE)
        self.assertEqual(finish_run_status(RunStatus.CANCELLED, "complete"), RunStatus.CANCELLED)


class ApprovalLifecycleTests(unittest.TestCase):
    def test_resolve_paths(self):
        self.assertEqual(
            resolve_approval_status(ApprovalStatus.PENDING, approve=True),
            ApprovalStatus.APPROVED,
        )
        self.assertEqual(
            resolve_approval_status(ApprovalStatus.PENDING, approve=False),
            ApprovalStatus.DENIED,
        )
        self.assertEqual(
            resolve_approval_status(ApprovalStatus.PENDING, expired=True),
            ApprovalStatus.EXPIRED,
        )

    def test_double_resolve_is_illegal(self):
        with self.assertRaises(IllegalTransition):
            resolve_approval_status(ApprovalStatus.APPROVED, approve=False)


class ModeLifecycleTests(unittest.TestCase):
    def test_parse_run_mode(self):
        self.assertEqual(parse_run_mode("ASK"), RunMode.ASK)
        self.assertEqual(parse_run_mode("nope", default=RunMode.AGENT), RunMode.AGENT)

    def test_autonomy_gates(self):
        from agents.lifecycles.mode import autonomy_authorization_table, parse_autonomy

        self.assertTrue(autonomy_needs_approval("confirm", ActionRisk.WRITE))
        self.assertTrue(autonomy_needs_approval("gated", ActionRisk.WRITE))
        self.assertFalse(autonomy_needs_approval("assist", ActionRisk.WRITE))
        self.assertFalse(autonomy_needs_approval("low_risk_auto", ActionRisk.WRITE))
        self.assertTrue(autonomy_needs_approval("assist", ActionRisk.HIGH_IMPACT))
        self.assertEqual(parse_autonomy("recommend").value, "confirm")
        self.assertEqual(parse_autonomy("limited_auto").value, "assist")
        table = autonomy_authorization_table()
        self.assertEqual([row["id"] for row in table], ["confirm", "assist"])


class SpecialistLifecycleTests(unittest.TestCase):
    def test_blocked_beats_ok_false(self):
        out = classify_specialist_outcome(
            "shell",
            "Awaiting user confirmation",
            {"result": {"ok": False, "pending_approval": True}},
        )
        self.assertEqual(out, SpecialistOutcome.BLOCKED)

    def test_a_failed_office_check_is_not_a_finished_step(self):
        failed = classify_specialist_outcome(
            "coding",
            "Coding task.\n\nThe run is not done until this check passes.",
            {
                "name": "python_sandbox",
                "result": {
                    "ok": True,
                    "office_checks": [{"ok": False, "name": "bad.docx", "errors": ["not a document"]}],
                },
            },
        )
        self.assertEqual(failed, SpecialistOutcome.ERROR)
        swe = classify_specialist_outcome(
            "coding",
            "**SWE task:** make a deck\n\n**Office check:** failed. The run is not done.",
            {"name": "swe_loop", "result": '{"ok": true, "changed": ["deck.pptx"]}'},
        )
        self.assertEqual(swe, SpecialistOutcome.ERROR)


class ScopeLifecycleTests(unittest.TestCase):
    def test_phase_from_scope(self):
        self.assertEqual(phase_from_scope({}), ScopePhase.NEED_OUTCOME)
        self.assertEqual(
            phase_from_scope({"outcome": "x", "boundary": "y"}),
            ScopePhase.NEED_CADENCE,
        )
        self.assertEqual(
            phase_from_scope({"outcome": "x", "boundary": "y", "cadence": "z"}),
            ScopePhase.READY,
        )

    def test_skip_to_ready(self):
        self.assertEqual(
            advance_scope(ScopePhase.NEED_OUTCOME, skip_to_ready=True),
            ScopePhase.READY,
        )


class DesktopBrowserVoiceTests(unittest.TestCase):
    def test_desktop_phase(self):
        self.assertEqual(set_desktop_phase("observe", "plan"), DesktopPhase.PLAN)
        self.assertEqual(set_desktop_phase("plan 1/3", "act"), DesktopPhase.ACT)

    def test_browser_phase(self):
        self.assertEqual(set_browser_phase(BrowserPhase.OBSERVE, "act"), BrowserPhase.ACT)
        self.assertEqual(set_browser_phase(BrowserPhase.ACT, "done"), BrowserPhase.DONE)

    def test_voice_phase(self):
        self.assertEqual(set_voice_phase(VoicePhase.IDLE, "connecting"), VoicePhase.CONNECTING)
        self.assertEqual(
            set_voice_phase(VoicePhase.CONNECTING, "listening"),
            VoicePhase.LISTENING,
        )

    def test_chess_phase(self):
        self.assertEqual(ChessPhase.INGAME, ChessPhase("ingame"))


class OfferLifecycleTests(unittest.TestCase):
    def test_offer_accept(self):
        self.assertEqual(
            set_offer_phase(OfferPhase.OFFERED, OfferPhase.ACCEPTED),
            OfferPhase.ACCEPTED,
        )


class SupervisorControlSweTests(unittest.TestCase):
    def test_supervisor_route(self):
        from agents.lifecycles.supervisor import SupervisorRoute, classify_supervisor_decision

        self.assertEqual(
            classify_supervisor_decision({"scheduled": {"id": "1"}}),
            SupervisorRoute.SCHEDULED,
        )
        self.assertEqual(
            classify_supervisor_decision({"run_agent": True, "agents": [{"tool": "shell"}]}),
            SupervisorRoute.PLAN,
        )
        self.assertEqual(classify_supervisor_decision({}), SupervisorRoute.CHAT)

    def test_swe_write_mode(self):
        from agents.lifecycles.swe import SweWriteMode, classify_swe_write_mode

        self.assertEqual(
            classify_swe_write_mode(architect=True),
            SweWriteMode.ARCHITECT,
        )
        self.assertEqual(
            classify_swe_write_mode(apply_writes=False),
            SweWriteMode.NO_WRITES,
        )

    def test_model_switch_gate(self):
        from agents.lifecycles.model_switch import ModelSwitchGate, classify_model_switch_gate

        self.assertEqual(
            classify_model_switch_gate({"status": "running"}),
            ModelSwitchGate.BLOCKED_LIVE_RUN,
        )
        self.assertEqual(
            classify_model_switch_gate({"status": "complete"}),
            ModelSwitchGate.ALLOWED,
        )

    def test_model_job_download_remove(self):
        from agents.lifecycles.model_job import LocalModelJobStatus, set_model_job_status

        self.assertEqual(
            {status.value for status in LocalModelJobStatus},
            {"idle", "downloading", "loading", "removing", "ready", "error", "cancelled"},
        )
        self.assertEqual(
            set_model_job_status("idle", "downloading"),
            LocalModelJobStatus.DOWNLOADING,
        )
        self.assertEqual(
            set_model_job_status("ready", "removing"),
            LocalModelJobStatus.REMOVING,
        )

    def test_google_pending(self):
        from agents.lifecycles.google_auth import GoogleAuthStatus, classify_google_auth

        self.assertEqual(
            classify_google_auth(configured=True, connected=False, pending=True),
            GoogleAuthStatus.PENDING,
        )

    def test_google_connected_survives_unconfigured(self):
        from agents.lifecycles.google_auth import (
            GoogleAuthStatus,
            classify_google_auth,
            google_status_payload,
        )

        self.assertEqual(
            classify_google_auth(configured=False, connected=True),
            GoogleAuthStatus.CONNECTED,
        )
        payload = google_status_payload(
            connected=True,
            configured=False,
            user={"email": "ada@example.com"},
        )
        self.assertTrue(payload["connected"])
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["status"], GoogleAuthStatus.CONNECTED.value)


class ProductStreamSweTodoTests(unittest.TestCase):
    def test_issue_queue_transitions(self):
        from agents.lifecycles.product import IssueQueueStatus, set_issue_status

        self.assertEqual(
            set_issue_status(IssueQueueStatus.QUEUED, IssueQueueStatus.STARTED),
            IssueQueueStatus.STARTED,
        )
        self.assertEqual(
            set_issue_status(IssueQueueStatus.STARTED, IssueQueueStatus.DONE),
            IssueQueueStatus.DONE,
        )

    def test_a2a_complete(self):
        from agents.lifecycles.product import A2aTaskState, set_a2a_state

        self.assertEqual(
            set_a2a_state(A2aTaskState.SUBMITTED, A2aTaskState.COMPLETED),
            A2aTaskState.COMPLETED,
        )

    def test_stream_and_swe_todo(self):
        from agents.lifecycles.stream import StreamPhase, set_stream_phase
        from agents.lifecycles.swe import SweTodoStatus, set_swe_todo_status

        self.assertEqual(
            set_stream_phase(StreamPhase.CONTEXT, StreamPhase.SUPERVISOR),
            StreamPhase.SUPERVISOR,
        )
        self.assertEqual(
            set_swe_todo_status(SweTodoStatus.PENDING, SweTodoStatus.ACTIVE),
            SweTodoStatus.ACTIVE,
        )


class OfficeCodingRuntimeTests(unittest.TestCase):
    def test_office_check_outcome(self):
        from agents.lifecycles.office import OfficeCheckOutcome, set_office_check

        self.assertEqual(
            set_office_check(OfficeCheckOutcome.SKIPPED, OfficeCheckOutcome.PASSED),
            OfficeCheckOutcome.PASSED,
        )
        self.assertEqual(
            set_office_check(OfficeCheckOutcome.PASSED, OfficeCheckOutcome.FAILED),
            OfficeCheckOutcome.FAILED,
        )

    def test_coding_route_priority(self):
        from agents.lifecycles.coding import CodingRoute, classify_coding_route

        self.assertEqual(
            classify_coding_route(snippet=True, swe=True, workspace_propose=True),
            CodingRoute.SNIPPET,
        )
        self.assertEqual(
            classify_coding_route(swe=True, workspace_propose=True),
            CodingRoute.SWE,
        )
        self.assertEqual(
            classify_coding_route(workspace_propose=True),
            CodingRoute.WORKSPACE_PROPOSE,
        )
        self.assertEqual(classify_coding_route(), CodingRoute.SANDBOX)

    def test_runtime_health(self):
        from agents.lifecycles.model_job import RuntimeHealth, classify_runtime_health

        self.assertEqual(
            classify_runtime_health(ready=True, process_alive=True),
            RuntimeHealth.READY,
        )
        self.assertEqual(
            classify_runtime_health(ready=False, process_alive=True),
            RuntimeHealth.LOADING,
        )
        self.assertEqual(classify_runtime_health(), RuntimeHealth.IDLE)

    def test_dream_job_and_mode(self):
        from agents.lifecycles.dream import (
            DreamJobPhase,
            DreamRunMode,
            classify_dream_mode,
            set_dream_job,
        )

        self.assertEqual(
            set_dream_job(DreamJobPhase.IDLE, DreamJobPhase.RUNNING),
            DreamJobPhase.RUNNING,
        )
        self.assertEqual(
            set_dream_job(DreamJobPhase.RUNNING, DreamJobPhase.IDLE),
            DreamJobPhase.IDLE,
        )
        self.assertEqual(classify_dream_mode(llm=True), DreamRunMode.LLM)
        self.assertEqual(classify_dream_mode(heuristic=True), DreamRunMode.HEURISTIC)
        self.assertEqual(classify_dream_mode(), DreamRunMode.NOOP)


class ResumeAndOpenTaskTests(unittest.TestCase):
    def test_error_is_open_and_terminal_tasks_do_not_resume(self):
        from agents.lifecycles.task import is_open_task, task_can_resume
        from agents.tasks import resume_agents_for

        self.assertTrue(is_open_task("error"))
        self.assertTrue(task_can_resume("paused"))
        self.assertTrue(task_can_resume("waiting_approval"))
        self.assertFalse(task_can_resume("cancelled"))
        self.assertFalse(task_can_resume("canceled"))
        self.assertFalse(task_can_resume("complete"))
        self.assertFalse(task_can_resume("completed"))
        self.assertFalse(task_can_resume("skipped"))
        self.assertFalse(task_can_resume(""))
        self.assertFalse(task_can_resume(None))
        self.assertFalse(is_open_task("nope"))
        self.assertIsNone(
            resume_agents_for(
                {
                    "status": "",
                    "plan": [{"status": "pending", "agent": "shell", "tool": "shell", "goal": "rm notes"}],
                }
            )
        )
        leftover = {
            "status": "cancelled",
            "goal": "wipe the notes",
            "plan": [{"status": "pending", "agent": "shell", "tool": "shell", "goal": "rm notes"}],
        }
        self.assertEqual(resume_agents_for(leftover), [])
        self.assertEqual(resume_agents_for({**leftover, "status": "canceled"}), [])
        paused = {
            "status": "paused",
            "goal": "finish the notes",
            "plan": [{"status": "pending", "agent": "shell", "tool": "shell", "goal": "list notes"}],
        }
        agents = resume_agents_for(paused)
        self.assertEqual(agents[0]["goal"], "list notes")

    def test_resume_run_leaves_a_cancelled_task_alone(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from agents.agent_state import resume_run

        with tempfile.TemporaryDirectory() as td:
            with patch("agents.agent_state.chats_dir", return_value=Path(td)):
                state = resume_run(
                    "chat-cancelled",
                    {
                        "id": "tsk_done",
                        "status": "cancelled",
                        "goal": "wipe the notes",
                        "plan": [{"status": "pending", "tool": "shell", "goal": "rm notes"}],
                    },
                )
        self.assertNotEqual(state.get("goal"), "wipe the notes")
        self.assertEqual(state.get("plan") or [], [])

    def test_a_blank_status_is_not_rewritten_into_active(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from agents import tasks
        from agents.tasks import create_task, pause_inflight, sync_from_agent_state

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with (
                    patch("agents.tasks.data_root", return_value=root),
                    patch("agents.tasks.chats_dir", return_value=root / "chats"),
                ):
                    created = create_task(
                        run_id="run-new",
                        goal="start",
                        plan=[{"status": "pending", "agent": "shell", "goal": "list"}],
                    )
                    self.assertEqual(created["status"], "active")
                    path = root / "memory" / "tasks.json"
                    data = json.loads(path.read_text(encoding="utf-8"))
                    data["tasks"].append(
                        {
                            "id": "tsk_blank",
                            "run_id": "run-blank",
                            "status": "",
                            "goal": "revive me",
                            "plan": [
                                {
                                    "status": "pending",
                                    "agent": "shell",
                                    "tool": "shell",
                                    "goal": "rm notes",
                                }
                            ],
                            "resumable": True,
                        }
                    )
                    path.write_text(json.dumps(data), encoding="utf-8")
                    tasks._CACHE = None
                    tasks._CACHE_STAMP = None
                    self.assertEqual(pause_inflight(), 1)
                    kept = tasks.get_task("tsk_blank")
                    self.assertEqual(kept["status"], "")
                    self.assertIsNone(tasks.resume_agents_for(kept))
                    synced = sync_from_agent_state(
                        {
                            "run_id": "run-blank",
                            "chat_id": "",
                            "plan": [{"status": "active", "agent": "shell", "goal": "rm notes"}],
                            "findings": [],
                            "errors": [],
                        }
                    )
                    self.assertEqual(synced["status"], "")
                    updated = tasks.update_task("tsk_blank", status="active")
                    self.assertEqual(updated["status"], "")
                    self.assertEqual(tasks.get_task("tsk_blank")["status"], "")
        finally:
            tasks._PATH = None
            tasks._CACHE = None
            tasks._CACHE_STAMP = None


class StoppedCodingResumeTests(unittest.TestCase):
    def test_a_stopped_coding_task_is_not_resumed(self):
        """A cancelled task, or a run that already stopped, does not start another coding step.

        An unfinished thread on an error or blocked task may still resume.
        A complete task still accepts a new coding plan.
        """
        import asyncio
        import tempfile
        from contextlib import nullcontext
        from pathlib import Path
        from unittest.mock import patch

        from agents.agent_state import begin_run, resume_run, save_state
        from agents.router import _run_agent_plan_body, _supervisor_node
        from agents.run_control import cancel_run, is_cancelled, start_run
        from agents.tasks import get_task, list_tasks, resume_agents_for

        calls: list[str] = []

        def fake(goal, skill_name="", **kwargs):
            calls.append(goal)
            return "edited", None

        async def turn(state):
            sup = await _supervisor_node(state)
            merged = dict(state)
            merged.update(sup)
            with patch("agents.skill_subagent.run_subagent", side_effect=fake):
                await _run_agent_plan_body(merged)
            return sup

        def unfinished(chat_id: str, task_id: str, run_id: str, goal: str):
            save_state(
                {
                    "chat_id": chat_id,
                    "run_id": run_id,
                    "task_id": task_id,
                    "goal": goal,
                    "status": "unfinished",
                    "last_status": "unfinished",
                    "last_route": "coding",
                    "last_goal": goal,
                    "plan": [
                        {
                            "status": "cancelled",
                            "agent": "coding",
                            "tool": "coding",
                            "skill": "code-task",
                            "goal": goal,
                        }
                    ],
                }
            )

        coding = {
            "tool": "coding",
            "agent": "coding",
            "skill": "code-task",
            "goal": "Fix pkg.py",
        }

        import agents.tasks as tasks

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with (
                    patch("agents.tasks.data_root", return_value=root),
                    patch("agents.tasks.chats_dir", return_value=root / "chats"),
                    patch("agents.agent_state.chats_dir", return_value=root / "chats"),
                    patch("agents.execution_policy.get_run_mode", return_value="agent"),
                    patch("observability.spans.span", return_value=nullcontext()),
                    patch("memory.chat_log.recent_chat_turns", return_value=[]),
                    patch("agents.orchestrator_schedule.schedule_from_turn", return_value=None),
                ):
                    from agents.tasks import create_task, update_task

                    rec = start_run(chat_id="stop-cancelled")
                    created = create_task(
                        chat_id="stop-cancelled",
                        run_id=rec["run_id"],
                        goal="Fix pkg.py",
                        plan=[
                            dict(coding),
                            {
                                "status": "pending",
                                "agent": "coding",
                                "tool": "coding",
                                "skill": "code-task",
                                "goal": "Add tests for pkg.py",
                            },
                        ],
                    )
                    cancelled = update_task(
                        created["id"],
                        status="cancelled",
                        plan=[
                            {**coding, "status": "cancelled"},
                            {
                                "status": "pending",
                                "agent": "coding",
                                "tool": "coding",
                                "skill": "code-task",
                                "goal": "Add tests for pkg.py",
                            },
                        ],
                    )
                    unfinished("stop-cancelled", cancelled["id"], rec["run_id"], "Fix pkg.py")
                    self.assertEqual(resume_agents_for(get_task(cancelled["id"])), [])
                    calls.clear()
                    out = asyncio.run(
                        turn(
                            {
                                "message": "Fix pkg.py",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "stop-cancelled",
                                "run_id": "http-cancelled",
                                "resume_task_id": cancelled["id"],
                                "coding_mode": True,
                                "supervisor_decision": {
                                    "run_agent": True,
                                    "agents": [dict(coding)],
                                },
                            }
                        )
                    )
                    self.assertEqual(calls, [])
                    self.assertEqual(out["supervisor_decision"]["agents"], [])
                    self.assertFalse(out["supervisor_decision"]["run_agent"])
                    self.assertEqual(out["agent_state"]["status"], "unfinished")
                    self.assertEqual(get_task(cancelled["id"])["status"], "cancelled")
                    self.assertEqual(len(list_tasks(chat_id="stop-cancelled")), 1)

                    held = start_run(chat_id="stop-held")
                    ast = begin_run(
                        "stop-held",
                        {"goal": "Fix pkg.py"},
                        [dict(coding)],
                        run_id=held["run_id"],
                    )
                    self.assertEqual(resume_agents_for(get_task(ast["task_id"]))[0]["goal"], "Fix pkg.py")
                    cancel_run(held["run_id"], "user_stop")
                    self.assertTrue(is_cancelled(held["run_id"]))
                    self.assertEqual(get_task(ast["task_id"])["status"], "active")
                    self.assertEqual(resume_agents_for(get_task(ast["task_id"])), [])
                    kept = resume_run(
                        "stop-held",
                        get_task(ast["task_id"]),
                        preferred_run_id="http-direct",
                    )
                    self.assertEqual(kept.get("run_id"), held["run_id"])
                    self.assertEqual(get_task(ast["task_id"])["run_id"], held["run_id"])
                    self.assertEqual(get_task(ast["task_id"])["status"], "active")
                    calls.clear()
                    asyncio.run(
                        turn(
                            {
                                "message": "Resume the paused task.",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "stop-held",
                                "run_id": "http-held",
                                "resume_task_id": ast["task_id"],
                                "supervisor_decision": {"run_agent": False, "agents": []},
                            }
                        )
                    )
                    self.assertEqual(calls, [])
                    self.assertEqual(get_task(ast["task_id"])["status"], "active")
                    self.assertEqual(get_task(ast["task_id"])["run_id"], held["run_id"])

                    for label, status in (("stop-error", "error"), ("stop-blocked", "blocked")):
                        rec_open = start_run(chat_id=label)
                        opened = create_task(
                            chat_id=label,
                            run_id=rec_open["run_id"],
                            goal="Fix pkg.py",
                            plan=[{**coding, "status": status}],
                        )
                        update_task(opened["id"], status=status, plan=[{**coding, "status": status}])
                        cancel_run(rec_open["run_id"], "user_stop")
                        self.assertTrue(is_cancelled(rec_open["run_id"]))
                        save_state(
                            {
                                "chat_id": label,
                                "run_id": rec_open["run_id"],
                                "task_id": opened["id"],
                                "goal": "Fix pkg.py",
                                "status": "unfinished",
                                "last_status": "unfinished",
                                "last_route": "coding",
                                "last_goal": "Fix pkg.py",
                                "plan": [{**coding, "status": status}],
                            }
                        )
                        self.assertEqual(
                            resume_agents_for(get_task(opened["id"]))[0]["goal"],
                            "Fix pkg.py",
                        )
                        calls.clear()
                        asyncio.run(
                            turn(
                                {
                                    "message": "Resume the paused task.",
                                    "api_key": "k",
                                    "provider": "openai",
                                    "chat_id": label,
                                    "run_id": f"http-{label}",
                                    "resume_task_id": opened["id"],
                                    "supervisor_decision": {"run_agent": False, "agents": []},
                                }
                            )
                        )
                        self.assertEqual(len(calls), 1, label)
                        self.assertIn("Fix pkg.py", calls[0])

                    done_run = start_run(chat_id="stop-complete")
                    done = create_task(
                        chat_id="stop-complete",
                        run_id=done_run["run_id"],
                        goal="Fix pkg.py",
                        plan=[{**coding, "status": "complete"}],
                    )
                    update_task(done["id"], status="complete", plan=[{**coding, "status": "complete"}])
                    self.assertIsNone(resume_agents_for(get_task(done["id"])))
                    calls.clear()
                    asyncio.run(
                        turn(
                            {
                                "message": "Fix other.py",
                                "api_key": "k",
                                "provider": "openai",
                                "chat_id": "stop-complete",
                                "run_id": "http-complete",
                                "resume_task_id": done["id"],
                                "supervisor_decision": {
                                    "run_agent": True,
                                    "agents": [
                                        {
                                            "tool": "coding",
                                            "agent": "coding",
                                            "skill": "code-task",
                                            "goal": "Fix other.py",
                                        }
                                    ],
                                },
                            }
                        )
                    )
                    self.assertEqual(len(calls), 1)
                    self.assertIn("Fix other.py", calls[0])
                    self.assertEqual(get_task(done["id"])["status"], "complete")
        finally:
            from agents import agent_state

            for chat_id in ("stop-cancelled", "stop-held", "stop-error", "stop-blocked", "stop-complete"):
                agent_state._STATE_MEM.pop(chat_id, None)
            tasks._PATH = None
            tasks._CACHE = None
            tasks._CACHE_STAMP = None


class SpendShellTitleTests(unittest.TestCase):
    def test_spend_phase_matches_the_meter(self):
        from agents.lifecycles.spend import SpendPhase, classify_spend_phase

        self.assertEqual(classify_spend_phase(0, 80000, 40000), SpendPhase.OK)
        self.assertEqual(classify_spend_phase(40000, 80000, 40000), SpendPhase.WARN)
        self.assertEqual(classify_spend_phase(60000, 80000, 40000), SpendPhase.WARN)
        self.assertEqual(classify_spend_phase(72000, 80000, 40000), SpendPhase.CRITICAL)
        self.assertEqual(classify_spend_phase(80000, 80000, 40000), SpendPhase.CAPPED)
        self.assertEqual(classify_spend_phase(0, 0, 0), SpendPhase.CAPPED)

    def test_shell_session_phase(self):
        from agents.lifecycles.shell_session import ShellSessionPhase, classify_shell_session

        self.assertEqual(classify_shell_session(present=False), ShellSessionPhase.MISSING)
        self.assertEqual(
            classify_shell_session(present=True, alive=True),
            ShellSessionPhase.OPEN,
        )
        self.assertEqual(
            classify_shell_session(present=True, alive=False),
            ShellSessionPhase.CLOSED,
        )

    def test_chat_title_placeholder(self):
        from agents.lifecycles.chat_title import ChatTitlePhase, classify_chat_title

        self.assertEqual(classify_chat_title(""), ChatTitlePhase.PLACEHOLDER)
        self.assertEqual(classify_chat_title("New chat"), ChatTitlePhase.PLACEHOLDER)
        self.assertEqual(classify_chat_title("Fix the meter"), ChatTitlePhase.NAMED)


if __name__ == "__main__":
    unittest.main()
