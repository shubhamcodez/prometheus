"""F10 / PR-07 foundations: strict transitions, budgets, resume after blocked."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class IllegalTransitionTests(unittest.TestCase):
    def test_complete_to_active_is_rejected(self) -> None:
        from agents.lifecycles._base import IllegalTransition
        from agents.lifecycles.task import TaskStatus
        from agents.task_machine import assert_task_transition, transition_task_row

        with self.assertRaises(IllegalTransition):
            assert_task_transition(TaskStatus.COMPLETE, TaskStatus.ACTIVE)

        row = {
            "id": "tsk_done",
            "status": TaskStatus.COMPLETE.value,
            "version": 1,
            "sequence": 0,
            "goal": "done",
            "plan": [],
        }
        with self.assertRaises(IllegalTransition):
            transition_task_row(row, TaskStatus.ACTIVE, persist_snapshot=False)

    def test_update_task_strict_status_rejects_illegal(self) -> None:
        from agents.lifecycles._base import IllegalTransition
        from agents import tasks
        from agents.tasks import create_task, transition_task, update_task

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.task_machine._data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
            ):
                created = create_task(goal="ship it", plan=[{"status": "active", "agent": "shell", "goal": "echo"}])
                done = transition_task(created["id"], "complete", reason="finished")
                self.assertEqual(done["status"], "complete")
                self.assertGreaterEqual(int(done["version"]), 2)
                with self.assertRaises(IllegalTransition):
                    update_task(created["id"], status="active", strict_status=True)


class BudgetExhaustionTests(unittest.TestCase):
    def tearDown(self) -> None:
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_step_budget_raises_and_should_stop(self) -> None:
        from agents.control_loop import enforce_plan_budgets, should_replan, should_stop
        from agents.lifecycles.control import StopReason
        from agents.task_machine import BudgetExhausted, assert_budget_allows_step, consume_step

        budget = {"max_steps": 2, "max_specialists": 5, "steps_used": 2, "replans": 0}
        with self.assertRaises(BudgetExhausted) as ctx:
            assert_budget_allows_step(budget)
        self.assertEqual(ctx.exception.stop_reason, StopReason.BUDGET_EXHAUSTED.value)

        state = {"budget": budget, "run_id": "", "action_signatures": []}
        stop, reason = should_stop(state)
        self.assertTrue(stop)
        self.assertEqual(reason, StopReason.BUDGET_EXHAUSTED.value)
        replan, why = should_replan(state)
        self.assertFalse(replan)
        self.assertEqual(why, StopReason.BUDGET_EXHAUSTED.value)

        plan = [{"agent": "shell", "goal": "a"}, {"agent": "coding", "goal": "b"}]
        clipped, halt = enforce_plan_budgets(state, plan)
        self.assertEqual(halt, StopReason.BUDGET_EXHAUSTED.value)
        self.assertEqual(len(clipped), 2)

        next_budget = consume_step({"max_steps": 2, "steps_used": 1, "replans": 0})
        self.assertEqual(next_budget["steps_used"], 2)
        with self.assertRaises(BudgetExhausted):
            consume_step(next_budget)

    def test_specialist_cap_clips_plan(self) -> None:
        from agents.control_loop import enforce_plan_budgets
        from agents.task_machine import clip_plan_to_specialist_budget

        plan = [
            {"agent": "shell", "goal": "1"},
            {"agent": "coding", "goal": "2"},
            {"agent": "finance", "goal": "3"},
            {"agent": "google", "goal": "4"},
        ]
        clipped = clip_plan_to_specialist_budget(plan, {"max_specialists": 2, "max_steps": 20})
        self.assertEqual(len(clipped), 2)
        state = {"budget": {"max_steps": 20, "max_specialists": 2, "steps_used": 0, "replans": 0}}
        gated, halt = enforce_plan_budgets(state, plan)
        self.assertIsNone(halt)
        self.assertEqual(len(gated), 2)

    def test_replan_depth_is_hard_capped(self) -> None:
        from agents.lifecycles.control import StopReason
        from agents.task_machine import BudgetExhausted, MAX_REPLAN_DEPTH, record_replan

        budget = {"max_steps": 20, "steps_used": 0, "replans": MAX_REPLAN_DEPTH, "max_replans": MAX_REPLAN_DEPTH}
        with self.assertRaises(BudgetExhausted) as ctx:
            record_replan(budget)
        self.assertEqual(ctx.exception.stop_reason, StopReason.REPLAN_LIMIT.value)

    def test_spend_cap_still_halts(self) -> None:
        from agents.control_loop import should_stop
        from agents.lifecycles.control import StopReason
        from agents.run_control import add_tokens, start_run
        from config import get_spend_limits

        rec = start_run(chat_id="budget-chat")
        rid = rec["run_id"]
        cap = int(get_spend_limits()["max_tokens_per_run"])
        add_tokens(rid, cap, 0)
        stop, reason = should_stop({"run_id": rid, "budget": {"max_steps": 20, "steps_used": 0, "replans": 0}})
        self.assertTrue(stop)
        self.assertEqual(reason, StopReason.SPEND_CAP.value)


class ResumeAfterBlockedTests(unittest.TestCase):
    def test_blocked_task_stays_resumable_with_leftover_steps(self) -> None:
        from agents import tasks
        from agents.lifecycles.task import TaskStatus
        from agents.task_machine import resume_plan_after_blocked
        from agents.tasks import create_task, remaining_plan, transition_task

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.task_machine._data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
            ):
                created = create_task(
                    goal="book and confirm",
                    plan=[
                        {
                            "status": "blocked",
                            "agent": "browser",
                            "tool": "browser",
                            "goal": "await approval to submit",
                        },
                        {
                            "status": "pending",
                            "agent": "shell",
                            "tool": "shell",
                            "goal": "log the result",
                        },
                    ],
                )
                blocked = transition_task(created["id"], TaskStatus.BLOCKED.value, reason="awaiting approval")
                self.assertEqual(blocked["status"], TaskStatus.BLOCKED.value)
                self.assertTrue(blocked.get("snapshot_id"))
                leftover = resume_plan_after_blocked(blocked)
                self.assertIsNotNone(leftover)
                assert leftover is not None
                self.assertGreaterEqual(len(leftover), 1)
                goals = {row.get("goal") for row in leftover}
                self.assertIn("await approval to submit", goals)
                # Blocked step must remain in remaining_plan (not silently approved).
                open_steps = remaining_plan(blocked)
                self.assertTrue(any(s.get("goal") == "await approval to submit" for s in open_steps))

    def test_pause_inflight_writes_crash_snapshot(self) -> None:
        from agents import tasks
        from agents.task_machine import latest_snapshot
        from agents.tasks import create_task, get_task, pause_inflight

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.task_machine._data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
            ):
                created = create_task(
                    run_id="run-crash",
                    goal="in flight",
                    plan=[{"status": "active", "agent": "shell", "tool": "shell", "goal": "work"}],
                )
                self.assertEqual(pause_inflight(), 1)
                paused = get_task(created["id"])
                assert paused is not None
                self.assertEqual(paused["status"], "paused")
                snap = latest_snapshot(created["id"])
                self.assertIsNotNone(snap)
                assert snap is not None
                self.assertEqual(snap.get("status"), "paused")


class SnapshotAndOutboxStubTests(unittest.TestCase):
    def test_versioned_snapshot_is_immutable_copy(self) -> None:
        from agents.task_machine import freeze_snapshot, write_snapshot

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("agents.task_machine._data_root", return_value=root):
                task = {
                    "id": "tsk_snap",
                    "status": "active",
                    "version": 3,
                    "sequence": 2,
                    "goal": "keep",
                    "plan": [{"status": "active", "goal": "x"}],
                }
                snap = write_snapshot(task, reason="unit")
                task["goal"] = "mutated"
                self.assertEqual(snap.payload["goal"], "keep")
                self.assertEqual(snap.version, 3)
                frozen = freeze_snapshot(task, reason="again")
                self.assertEqual(frozen.payload["goal"], "mutated")

    def test_json_outbox_stub_idempotent_enqueue(self) -> None:
        from agents.task_machine import JsonFileOutbox, SqliteWalOutbox
        from agents.admission_task_spec import clear_admission_stores_for_tests

        with tempfile.TemporaryDirectory() as td:
            box = JsonFileOutbox(Path(td))
            a = box.enqueue("task.event", {"n": 1}, idempotency_key="k1")
            b = box.enqueue("task.event", {"n": 2}, idempotency_key="k1")
            self.assertEqual(a, b)
            self.assertEqual(len(box.list_pending()), 1)
            self.assertTrue(box.ack(a))
            self.assertEqual(box.list_pending(), [])

            clear_admission_stores_for_tests()
            db = Path(td) / "admission.sqlite"
            wal = SqliteWalOutbox(db)
            try:
                c = wal.enqueue("task.event", {"goal": "x"}, idempotency_key="wal-k1")
                d = wal.enqueue("task.event", {"goal": "y"}, idempotency_key="wal-k1")
                self.assertEqual(c, d)
                self.assertEqual(len(wal.list_pending()), 1)
                self.assertTrue(wal.ack(c))
                self.assertEqual(wal.list_pending(), [])
            finally:
                wal.close()
                clear_admission_stores_for_tests()


if __name__ == "__main__":
    unittest.main()
