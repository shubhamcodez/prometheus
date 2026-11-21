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
    def tearDown(self) -> None:
        try:
            from runtime.admission_store import close_all_for_tests

            close_all_for_tests()
        except Exception:
            pass

    def test_defer_then_fire_once_through_the_graph(self):
        from agents.orchestrator_schedule import _load, _save, defer_message, run_due

        calls = []
        configs = []

        class _Graph:
            async def ainvoke(self, state, config=None):
                calls.append(state)
                configs.append(config)
                return {"reply": "build is green", "route": "run_shell"}

        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("agents.router.create_router_graph", return_value=_Graph()),
                patch("memory.chat_log.commit_turn_pair") as commit_pair,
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
                self.assertTrue(str(calls[0].get("thread_id") or "").startswith("orch-fire:"))
                self.assertEqual(
                    (configs[0] or {}).get("configurable", {}).get("thread_id"),
                    calls[0].get("thread_id"),
                )
                self.assertFalse(_load()[0]["enabled"])
                commit_pair.assert_called_once()
                commit_kwargs = commit_pair.call_args.kwargs
                self.assertEqual(commit_pair.call_args.args[0], "c1")
                self.assertEqual(commit_kwargs["user_content"], "(scheduled) check the build")
                self.assertEqual(commit_kwargs["assistant_content"], "build is green")
                self.assertTrue(str(commit_kwargs.get("run_id") or "").startswith("orch-fire:"))
                append.assert_not_called()
            from runtime.admission_store import close_all_for_tests

            close_all_for_tests()

    def test_a_new_chat_does_not_drop_another_chats_schedule(self):
        from agents.orchestrator_schedule import _load, defer_message

        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
            ):
                for index in range(40):
                    defer_message(f"in 30 minutes check job {index}", chat_id="older", now=now)
                defer_message("in 30 minutes check the new chat", chat_id="newer", now=now)
                rows = _load()
        older = [row["task"] for row in rows if row["chat_id"] == "older"]
        newer = [row["task"] for row in rows if row["chat_id"] == "newer"]
        self.assertEqual(len(older), 40)
        self.assertEqual(older[0], "check job 0")
        self.assertEqual(newer, ["check the new chat"])

    def test_one_chat_keeps_its_newest_forty_schedules(self):
        from agents.orchestrator_schedule import _load, defer_message

        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", return_value=False),
            ):
                for index in range(41):
                    defer_message(f"in 30 minutes check job {index}", chat_id="solo", now=now)
                rows = _load()
        tasks = [row["task"] for row in rows]
        self.assertEqual(len(tasks), 40)
        self.assertNotIn("check job 0", tasks)
        self.assertEqual(tasks[-1], "check job 40")

    def test_many_chats_cannot_grow_the_schedule_file_without_a_bound(self):
        from agents.orchestrator_schedule import _cap_rows

        rows = []
        for chat in range(12):
            for index in range(40):
                rows.append(
                    {
                        "chat_id": f"c{chat}",
                        "task": f"job {chat}-{index}",
                        "created_at": f"2026-10-21T15:{chat:02d}:{index:02d}+00:00",
                    }
                )
        kept = _cap_rows(rows, "c11")
        counts: dict[str, int] = {}
        for row in kept:
            counts[row["chat_id"]] = counts.get(row["chat_id"], 0) + 1
        self.assertLessEqual(len(kept), 400)
        self.assertTrue(all(count <= 40 for count in counts.values()))
        self.assertIn("job 11-39", [row["task"] for row in kept])

    def test_quiet_hours_hold_without_firing(self):
        from agents.orchestrator_schedule import _load, _save, defer_message, run_due

        end = datetime(2026, 10, 22, 15, 0, tzinfo=timezone.utc)
        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)

        class _Graph:
            async def ainvoke(self, state, config=None):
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

    def test_a_broken_quiet_hours_check_does_not_fire(self):
        from agents.orchestrator_schedule import _load, _save, defer_message, run_due

        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)

        class _Graph:
            async def ainvoke(self, state, config=None):
                raise AssertionError("a failed quiet-hours check should not run the graph")

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("config.data_root", return_value=Path(td)),
                patch("config.in_quiet_hours", side_effect=RuntimeError("quiet")),
                patch("agents.router.create_router_graph", return_value=_Graph()),
            ):
                defer_message("in 30 minutes check the build", chat_id="c1", now=now)
                rows = _load()
                rows[0]["next_run_at"] = "2020-01-01T00:00:00+00:00"
                _save(rows)
                fired = asyncio.run(run_due())
                held = _load()[0]
            self.assertEqual(fired, 0)
            self.assertEqual(held["next_run_at"], "2020-01-01T00:00:00+00:00")
            self.assertTrue(held["enabled"])

    def test_interval_advances(self):
        from agents.orchestrator_schedule import _load, _save, defer_message, run_due

        class _Graph:
            async def ainvoke(self, state, config=None):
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
            from runtime.admission_store import close_all_for_tests

            close_all_for_tests()

    def test_schedule_file_is_read_once_until_it_changes(self):
        import json

        from agents import orchestrator_schedule as sched

        sched._SCHEDULE_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory" / "orchestrator_schedules.json"
            with patch("config.data_root", return_value=Path(td)):
                sched._save([{"id": "s1", "task": "check the build", "enabled": True}])
                sched._SCHEDULE_CACHE = None
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "orchestrator_schedules.json" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    first = sched._load()
                    after_first = reads["n"]
                    first[0]["task"] = "mutated in memory"
                    second = sched._load()
                    after_second = reads["n"]
                    path.write_text(
                        json.dumps(
                            [{"id": "s1", "task": "check the deploy later", "enabled": True}],
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                    third = sched._load()
        sched._SCHEDULE_CACHE = None
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(second[0]["task"], "check the build")
        self.assertEqual(third[0]["task"], "check the deploy later")
        self.assertEqual(reads["n"], 2)

    def test_a_huge_schedule_file_is_not_loaded(self):
        from agents import orchestrator_schedule as sched

        sched._SCHEDULE_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "orchestrator_schedules.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "orchestrator_schedules.json"
            path.write_text(
                '[{"id":"s1","task":"KEEP' + ("A" * 80) + 'SECRET-TAIL","enabled":true}]',
                encoding="utf-8",
            )
            with (
                patch("config.data_root", return_value=root),
                patch("agents.orchestrator_schedule._SCHEDULE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                rows = sched._load()
        sched._SCHEDULE_CACHE = None
        self.assertEqual(rows, [])
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(rows))

    def test_a_new_schedule_does_not_replace_an_oversized_file(self):
        from agents import orchestrator_schedule as sched

        sched._SCHEDULE_CACHE = None
        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "orchestrator_schedules.json"
            path.write_text(
                '[{"id":"s1","task":"KEEP' + ("A" * 80) + 'SECRET-TAIL","enabled":true}]',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("config.data_root", return_value=root),
                patch("config.in_quiet_hours", return_value=False),
                patch("agents.orchestrator_schedule._SCHEDULE_MAX", 40),
            ):
                saved = sched.defer_message("in 30 minutes check the build", chat_id="c1", now=now)
            self.assertIsNone(saved)
            self.assertEqual(path.read_bytes(), before)
        sched._SCHEDULE_CACHE = None

    def test_a_corrupt_schedule_file_is_not_replaced(self):
        from agents import orchestrator_schedule as sched

        sched._SCHEDULE_CACHE = None
        now = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "orchestrator_schedules.json"
            original = b'[{"id":"sch_keep","task":"keep me","chat_id":"older"}]TRAILING'
            path.write_bytes(original)
            with (
                patch("config.data_root", return_value=root),
                patch("config.in_quiet_hours", return_value=False),
            ):
                saved = sched.defer_message("in 30 minutes check the build", chat_id="newer", now=now)
            self.assertIsNone(saved)
            self.assertEqual(path.read_bytes(), original)
        sched._SCHEDULE_CACHE = None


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

    def test_offer_file_is_read_once_until_it_changes(self):
        import json

        from agents import orchestrator_schedule as sched

        sched._OFFER_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory" / "schedule_offers.json"
            with patch("config.data_root", return_value=Path(td)):
                sched.remember_offer("check the build", chat_id="c1")
                sched._OFFER_CACHE = None
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "schedule_offers.json" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    first = sched.get_offer("c1")
                    after_first = reads["n"]
                    first["task"] = "mutated"
                    second = sched.get_offer("c1")
                    after_second = reads["n"]
                    path.write_text(
                        json.dumps({"c1": {"chat_id": "c1", "task": "check the deploy", "offered_at": first["offered_at"]}}),
                        encoding="utf-8",
                    )
                    third = sched.get_offer("c1")
        sched._OFFER_CACHE = None
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(second["task"], "check the build")
        self.assertEqual(third["task"], "check the deploy")
        self.assertEqual(reads["n"], 2)

    def test_a_huge_offer_file_is_not_loaded(self):
        from agents import orchestrator_schedule as sched

        sched._OFFER_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "schedule_offers.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "schedule_offers.json"
            path.write_text(
                '{"c1":{"chat_id":"c1","task":"KEEP' + ("A" * 80) + 'SECRET-TAIL","offered_at":1}}',
                encoding="utf-8",
            )
            with (
                patch("config.data_root", return_value=root),
                patch("agents.orchestrator_schedule._OFFER_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                offer = sched.get_offer("c1")
        sched._OFFER_CACHE = None
        self.assertIsNone(offer)
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(offer))

    def test_a_new_offer_does_not_replace_an_oversized_file(self):
        from agents import orchestrator_schedule as sched

        sched._OFFER_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "schedule_offers.json"
            path.write_text(
                '{"c9":{"chat_id":"c9","task":"KEEP' + ("A" * 80) + 'SECRET-TAIL","offered_at":1}}',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.orchestrator_schedule._OFFER_MAX", 40),
            ):
                sched.remember_offer("check the build", chat_id="c1")
            self.assertEqual(path.read_bytes(), before)
        sched._OFFER_CACHE = None

    def test_a_corrupt_offer_file_is_not_replaced(self):
        from agents import orchestrator_schedule as sched

        sched._OFFER_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "schedule_offers.json"
            original = b'{"c9":{"chat_id":"c9","task":"keep me"}}TRAILING'
            path.write_bytes(original)
            with patch("config.data_root", return_value=root):
                sched.remember_offer("check the build", chat_id="c1")
            self.assertEqual(path.read_bytes(), original)
        sched._OFFER_CACHE = None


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


class SessionLoopCacheTests(unittest.TestCase):
    def test_a_full_loop_file_drops_the_oldest_other_chat(self):
        from tools.session_loops import _LOOP_ROW_CAP, _cap_loops

        others = [
            {"chat_id": f"c{index}", "created_at": index, "prompt": f"p{index}"}
            for index in range(_LOOP_ROW_CAP)
        ]
        own = [{"chat_id": "new", "created_at": 10_000, "prompt": "keep"}]
        kept = _cap_loops(others + own, "new")
        self.assertEqual(len(kept), _LOOP_ROW_CAP)
        self.assertEqual(kept[-1]["prompt"], "keep")
        self.assertNotIn(0, [row["created_at"] for row in kept])

    def test_a_corrupt_loop_file_is_not_replaced(self):
        from tools import session_loops as loops

        loops._LOOP_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "session_loops.json"
            original = b'[{"id":"lp_keep","chat_id":"older","prompt":"keep me"}]TRAILING'
            path.write_bytes(original)
            with (
                patch("tools.session_loops.data_root", return_value=root),
                patch("tools.session_loops.chats_dir", return_value=root / "chats"),
            ):
                saved = loops.start_loop("newer", 60, "check the build")
            self.assertFalse(saved.get("ok"))
            self.assertEqual(path.read_bytes(), original)
        loops._LOOP_CACHE = None

    def test_loops_are_read_once_until_the_file_changes(self):
        import json

        from tools import session_loops as loops

        loops._LOOP_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("tools.session_loops.data_root", return_value=root),
                patch("tools.session_loops.chats_dir", return_value=root / "chats"),
            ):
                saved = loops.start_loop("c1", 60, "check deploy")
                loops._LOOP_CACHE = None
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "session_loops.json" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    first = loops.list_loops("c1")
                    after_first = reads["n"]
                    first[0]["prompt"] = "mutated"
                    second = loops.list_loops("c1")
                    after_second = reads["n"]
                    (root / "memory" / "session_loops.json").write_text(
                        json.dumps(
                            [
                                {
                                    "id": "lp_new",
                                    "chat_id": "c1",
                                    "prompt": "check the deploy later",
                                    "interval_sec": 60,
                                }
                            ]
                        ),
                        encoding="utf-8",
                    )
                    third = loops.list_loops("c1")
        loops._LOOP_CACHE = None
        self.assertTrue(saved["ok"])
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(second[0]["prompt"], "check deploy")
        self.assertEqual(third[0]["prompt"], "check the deploy later")
        self.assertEqual(reads["n"], 2)

    def test_a_new_chat_does_not_drop_another_chats_loop(self):
        from tools import session_loops as loops

        loops._LOOP_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("tools.session_loops.data_root", return_value=root),
                patch("tools.session_loops.chats_dir", return_value=root / "chats"),
            ):
                for index in range(20):
                    loops.start_loop("older", 60, f"job {index}")
                loops.start_loop("newer", 60, "new chat")
                rows = loops._load()
        loops._LOOP_CACHE = None
        older = [row["prompt"] for row in rows if row["chat_id"] == "older"]
        newer = [row["prompt"] for row in rows if row["chat_id"] == "newer"]
        self.assertEqual(len(older), 20)
        self.assertEqual(older[0], "job 0")
        self.assertEqual(newer, ["new chat"])

    def test_many_chats_cannot_grow_the_loop_file_without_a_bound(self):
        from tools.session_loops import _cap_loops

        rows = []
        for chat in range(11):
            for index in range(20):
                rows.append(
                    {
                        "chat_id": f"c{chat}",
                        "prompt": f"job {chat}-{index}",
                        "created_at": chat * 100 + index,
                    }
                )
        kept = _cap_loops(rows, "c10")
        self.assertLessEqual(len(kept), 200)
        self.assertIn("job 10-19", [row["prompt"] for row in kept])

    def test_a_huge_loop_file_is_not_loaded(self):
        from tools import session_loops as loops

        loops._LOOP_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "session_loops.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "session_loops.json"
            path.write_text(
                '[{"id":"lp","chat_id":"c1","prompt":"KEEP' + ("A" * 80) + 'SECRET-TAIL","interval_sec":60}]',
                encoding="utf-8",
            )
            with (
                patch("tools.session_loops.data_root", return_value=root),
                patch("tools.session_loops.chats_dir", return_value=root / "chats"),
                patch("tools.session_loops._LOOP_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                listed = loops.list_loops("c1")
        loops._LOOP_CACHE = None
        self.assertEqual(listed, [])
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(listed))

    def test_a_new_loop_does_not_replace_an_oversized_file(self):
        from tools import session_loops as loops

        loops._LOOP_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "session_loops.json"
            path.write_text(
                '[{"id":"lp","chat_id":"c1","prompt":"KEEP' + ("A" * 80) + 'SECRET-TAIL","interval_sec":60}]',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("tools.session_loops.data_root", return_value=root),
                patch("tools.session_loops.chats_dir", return_value=root / "chats"),
                patch("tools.session_loops._LOOP_MAX", 40),
            ):
                saved = loops.start_loop("c1", 60, "check the build")
            self.assertFalse(saved.get("ok"))
            self.assertEqual(path.read_bytes(), before)
        loops._LOOP_CACHE = None


if __name__ == "__main__":
    unittest.main()
