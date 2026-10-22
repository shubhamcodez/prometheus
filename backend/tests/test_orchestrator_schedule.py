"""Orchestrator scheduling: user clocks defer a turn; the model cannot invent one."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


class ParseScheduleTests(unittest.TestCase):
    def _now(self) -> datetime:
        return datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)

    def test_leading_and_trailing_delays(self):
        from agents.orchestrator_schedule import parse_user_schedule

        now = self._now()
        with patch("config.in_quiet_hours", return_value=False):
            lead = parse_user_schedule("in 30 minutes check the build", now=now)
            trail = parse_user_schedule("check the build in 30 minutes", now=now)
        self.assertIsNotNone(lead)
        self.assertIsNotNone(trail)
        self.assertEqual(lead["task"], "check the build")
        self.assertEqual(trail["task"], "check the build")
        self.assertEqual(lead["kind"], "once")
        self.assertEqual(lead["when"], now + timedelta(minutes=30))

    def test_duration_and_calendar_create_stay_live(self):
        from agents.orchestrator_schedule import parse_user_schedule

        now = self._now()
        with patch("config.in_quiet_hours", return_value=False):
            self.assertIsNone(parse_user_schedule("play chess for 30 minutes", now=now))
            self.assertIsNone(parse_user_schedule("fix the bug", now=now))
            self.assertIsNone(parse_user_schedule("add a meeting tomorrow at 3pm", now=now))
            self.assertIsNone(parse_user_schedule("fix it within 30 minutes", now=now))

    def test_remind_and_recurring(self):
        from agents.orchestrator_schedule import parse_user_schedule

        now = self._now()
        with patch("config.in_quiet_hours", return_value=False):
            remind = parse_user_schedule("remind me tomorrow to add a meeting", now=now)
            daily = parse_user_schedule("every weekday at 9am run the tests", now=now)
            weekly = parse_user_schedule("run the tests every monday at 9:30", now=now)
            interval = parse_user_schedule("every 2 hours check the deploy", now=now)
        self.assertEqual(remind["task"], "add a meeting")
        self.assertEqual(remind["kind"], "once")
        self.assertEqual(daily["kind"], "weekdays")
        self.assertEqual(daily["task"], "run the tests")
        self.assertEqual(daily["time"], "09:00")
        self.assertEqual(daily["when"].weekday(), 3)  # Thursday, the 22nd
        self.assertEqual(weekly["kind"], "weekly")
        self.assertEqual(weekly["weekdays"], [0])
        self.assertEqual(weekly["task"], "run the tests")
        self.assertEqual(interval["kind"], "interval")
        self.assertEqual(interval["interval_sec"], 7200)
        self.assertEqual(interval["task"], "check the deploy")


class StoreAndFireTests(unittest.TestCase):
    def test_defer_then_fire_once_through_the_graph(self):
        from agents.orchestrator_schedule import _load, _save, defer_message, run_due

        calls = []

        class _Graph:
            async def ainvoke(self, state):
                calls.append(state)
                return {"reply": "build is green", "route": "run_shell"}

        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("agents.router.create_router_graph", return_value=_Graph()),
                patch("memory.chat_log.append_chat_log") as append,
            ):
                saved = defer_message("in 30 minutes check the build", chat_id="c1", now=now)
                self.assertEqual(saved["task"], "check the build")
                rows = _load()
                rows[0]["next_run_at"] = "2020-01-01T00:00:00+00:00"
                _save(rows)
                fired = asyncio.run(run_due())
                self.assertEqual(fired, 1)
                self.assertEqual(calls[0]["message"], "check the build")
                self.assertTrue(calls[0]["orchestrator_fire"])
                self.assertFalse(_load()[0]["enabled"])
                roles = [call.args[0] for call in append.call_args_list]
                self.assertEqual(roles, ["user", "assistant"])

    def test_quiet_hours_hold_without_firing(self):
        from agents.orchestrator_schedule import _load, _save, defer_message, run_due

        end = datetime(2026, 10, 22, 15, 0, tzinfo=timezone.utc)
        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)

        class _Graph:
            async def ainvoke(self, state):
                raise AssertionError("quiet hours should not run the graph")

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=True),
                patch("custom_agents.schedule.quiet_hours_end", return_value=end),
                patch("agents.router.create_router_graph", return_value=_Graph()),
            ):
                saved = defer_message("in 30 minutes check the build", chat_id="c1", now=now)
                self.assertTrue(saved["held_for_quiet_hours"])
                self.assertTrue(saved["next_run_at"].startswith("2026-10-22T15:00:00"))
                rows = _load()
                rows[0]["next_run_at"] = "2020-01-01T00:00:00+00:00"
                _save(rows)
                fired = asyncio.run(run_due())
                self.assertEqual(fired, 0)
                self.assertTrue(_load()[0]["enabled"])
                self.assertEqual(_load()[0]["last_status"], "quiet_hours")

    def test_interval_advances(self):
        from agents.orchestrator_schedule import _load, _save, defer_message, run_due

        class _Graph:
            async def ainvoke(self, state):
                return {"reply": "ok", "route": "chat"}

        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("agents.router.create_router_graph", return_value=_Graph()),
                patch("memory.chat_log.append_chat_log"),
            ):
                defer_message("every 2 hours check the deploy", chat_id="c1", now=now)
                rows = _load()
                rows[0]["next_run_at"] = "2020-01-01T00:00:00+00:00"
                _save(rows)
                asyncio.run(run_due())
                row = _load()[0]
                self.assertTrue(row["enabled"])
                self.assertEqual(row["fires"], 1)
                nxt = datetime.fromisoformat(row["next_run_at"])
                self.assertGreater(nxt, datetime.now(timezone.utc))


class RouterScheduleTests(unittest.TestCase):
    def test_supervisor_defers_before_a_model_call(self):
        from agents.router import _route_after_supervisor, _supervisor_node

        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        state = {
            "message": "in 30 minutes check the build",
            "api_key": "k",
            "provider": "openai",
            "chat_id": "c1",
        }
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
                patch("agents.orchestrator_schedule._now", return_value=now),
            ):
                out = asyncio.run(_supervisor_node(state))
        self.assertEqual(out["route"], "scheduled")
        self.assertFalse(out["supervisor_decision"]["run_agent"])
        self.assertEqual(_route_after_supervisor(out), "scheduled")
        self.assertIn("check the build", out["reply"])

    def test_fired_turn_is_not_scheduled_again(self):
        from agents.router import _supervisor_node

        state = {
            "message": "in 30 minutes check the build",
            "orchestrator_fire": True,
            "api_key": "k",
            "provider": "openai",
            "chat_id": "c1",
            "supervisor_decision": {
                "run_agent": True,
                "agents": [{"agent": "shell", "goal": "check the build"}],
                "agent": "shell",
                "goal": "check the build",
                "reasoning": "shell",
                "next_steps": "",
            },
        }
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
                patch("observability.spans.span", return_value=nullcontext()),
                patch("memory.chat_log.read_chat_log", return_value=[]),
                patch("agents.agent_state.load_state", return_value={"chat_id": "c1"}),
                patch("agents.agent_state.begin_run", return_value={"run_id": "r", "task_id": "t", "chat_id": "c1"}),
                patch("agents.agent_state.save_state", return_value=None),
                patch("agents.run_control.get_run", return_value=None),
                patch("agents.run_control.start_run", return_value={"run_id": "r"}),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                out = asyncio.run(_supervisor_node(state))
        self.assertNotEqual(out.get("route"), "scheduled")
        self.assertTrue(out["supervisor_decision"]["run_agent"])
        self.assertFalse(Path(td, "memory", "orchestrator_schedules.json").exists())


class ScheduleOfferTests(unittest.TestCase):
    def test_standing_check_is_offered_and_yes_schedules_it(self):
        from agents.orchestrator_schedule import (
            attach_schedule_offer,
            get_offer,
            looks_like_standing_check,
            schedule_from_turn,
        )

        self.assertTrue(looks_like_standing_check("check the build"))
        self.assertTrue(looks_like_standing_check("keep an eye on the deploy"))
        self.assertFalse(looks_like_standing_check("fix the bug"))
        self.assertFalse(looks_like_standing_check("what is a pipeline"))

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
            ):
                reply = attach_schedule_offer("check the build", "The build is green.", chat_id="c1")
                self.assertIn("regular updates", reply)
                self.assertIn("Would you like me to schedule it?", reply)
                self.assertEqual(get_offer("c1")["task"], "check the build")
                saved = schedule_from_turn({"message": "yes", "chat_id": "c1"})
                self.assertEqual(saved["task"], "check the build")
                self.assertEqual(saved["kind"], "weekdays")
                self.assertEqual(saved["time"], "09:00")
                self.assertIsNone(get_offer("c1"))

    def test_yes_can_name_a_cadence_and_no_drops_the_offer(self):
        from agents.orchestrator_schedule import attach_schedule_offer, get_offer, schedule_from_turn

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
            ):
                attach_schedule_offer("how's the deploy", "It is up.", chat_id="c1")
                named = schedule_from_turn({"message": "yes, every morning", "chat_id": "c1"})
                self.assertEqual(named["task"], "how's the deploy")
                self.assertEqual(named["kind"], "daily")
                self.assertEqual(named["time"], "08:00")

                attach_schedule_offer("check the inbox", "Three unread.", chat_id="c2")
                declined = schedule_from_turn({"message": "no thanks", "chat_id": "c2"})
                self.assertTrue(declined["declined"])
                self.assertIsNone(get_offer("c2"))
                self.assertIsNone(schedule_from_turn({"message": "yes", "chat_id": "c2"}))

    def test_a_later_request_drops_the_offer(self):
        from agents.orchestrator_schedule import attach_schedule_offer, get_offer, schedule_from_turn

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
            ):
                attach_schedule_offer("check the build", "Green.", chat_id="c1")
                self.assertIsNone(schedule_from_turn({"message": "fix the login form", "chat_id": "c1"}))
                self.assertIsNone(get_offer("c1"))
                self.assertIsNone(schedule_from_turn({"message": "yes", "chat_id": "c1"}))


class SlashScheduleTests(unittest.TestCase):
    def test_schedule_list_and_stop(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
            ):
                saved = run_slash("schedule", "30m check the build", chat_id="c1")
                self.assertTrue(saved["ok"])
                self.assertIn("check the build", saved["markdown"])
                listed = run_slash("schedule", "", chat_id="c1")
                self.assertIn("sch_", listed["markdown"])
                stopped = run_slash("schedule", "stop", chat_id="c1")
                self.assertIn("Stopped 1", stopped["markdown"])
                empty = run_slash("schedule", "", chat_id="c1")
                self.assertIn("No scheduled runs", empty["markdown"])


if __name__ == "__main__":
    unittest.main()
