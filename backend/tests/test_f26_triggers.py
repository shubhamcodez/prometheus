"""F26: unified trigger registry, occurrence idempotency, misfire, manual timer."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


def _now() -> datetime:
    return datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)


def _routine(**extra) -> dict:
    routine = {
        "id": "r1",
        "name": "Morning",
        "prompt": "Check the build",
        "enabled": True,
        "respect_quiet_hours": True,
        "schedule": {
            "kind": "interval",
            "interval_minutes": 60,
            "timezone": "UTC",
            "time": "09:00",
            "weekdays": list(range(7)),
            "at": "",
        },
        "next_run_at": "2020-01-01T00:00:00+00:00",
        "runs": [],
    }
    routine.update(extra)
    return routine


def _agent(**extra) -> dict:
    agent = {
        "id": "a1",
        "name": "Inbox",
        "chat_id": "c1",
        "approval_boundary": "Never send mail.",
        "brief": "Check the build.",
        "tools": ["coding"],
        "memory": "",
        "memory_enabled": True,
        "skills": [],
        "routines": [_routine()],
    }
    agent.update(extra)
    return agent


class RegistryTests(unittest.TestCase):
    def test_every_wake_has_coverage_and_filled_policies(self):
        from triggers import coverage_gaps, list_triggers, validate_registry

        report = validate_registry()
        self.assertTrue(report["ok"], report["errors"])
        self.assertGreaterEqual(report["count"], 17)
        self.assertEqual(coverage_gaps(), [])
        for row in list_triggers():
            self.assertNotEqual(row.misfire_policy.upper(), "DEFINE")
            self.assertNotEqual(row.idempotency_key.upper(), "DEFINE")
            self.assertTrue(row.coverage)


class MisfireTests(unittest.TestCase):
    def test_skip_drops_all_missed_slots(self):
        from triggers import apply_misfire

        decision = apply_misfire("skip", missed_slots=5)
        self.assertEqual(decision.fire_count, 0)
        self.assertEqual(decision.skipped_slots, 5)
        self.assertTrue(decision.notify)

    def test_coalesce_fires_once(self):
        from triggers import apply_misfire

        decision = apply_misfire("coalesce", missed_slots=7)
        self.assertEqual(decision.fire_count, 1)
        self.assertEqual(decision.skipped_slots, 6)

    def test_catch_up_is_bounded_and_high_impact_caps_harder(self):
        from triggers import apply_misfire

        normal = apply_misfire("catch_up", missed_slots=10, max_catch_up=3)
        self.assertEqual(normal.fire_count, 3)
        self.assertEqual(normal.skipped_slots, 7)
        hot = apply_misfire("catch_up", missed_slots=10, max_catch_up=3, high_impact=True)
        self.assertEqual(hot.fire_count, 1)


class OccurrenceTests(unittest.TestCase):
    def test_duplicate_wake_is_rejected(self):
        from triggers import admit_occurrence, occurrence_key

        store: dict = {}
        key = occurrence_key("custom_agent_routine", owner="a1", due_at="2026-01-01T09:00:00+00:00")
        first = admit_occurrence(store, key, has_work=True)
        second = admit_occurrence(store, key, has_work=True)
        self.assertTrue(first.admitted)
        self.assertEqual(first.status, "admitted")
        self.assertFalse(second.admitted)
        self.assertEqual(second.status, "duplicate")

    def test_empty_work_is_explicit_no_work(self):
        from triggers import admit_occurrence, occurrence_key

        key = occurrence_key("orchestrator_schedule", owner="c1", due_at="t0")
        result = admit_occurrence({}, key, has_work=False)
        self.assertFalse(result.admitted)
        self.assertEqual(result.status, "no_work")


class ManualTimerTests(unittest.TestCase):
    def test_manual_accept_does_not_shift_production_timer(self):
        from custom_agents.cycle import accept_manual, accept_schedule

        agent = _agent()
        routine = agent["routines"][0]
        stamp = "2026-11-20T09:00:00+00:00"
        routine["next_run_at"] = stamp
        now = _now()
        self.assertEqual(accept_manual(agent, routine, chat_id="c1", now=now), "queued")
        self.assertEqual(routine["next_run_at"], stamp)
        self.assertEqual(agent["inbox"][0]["kind"], "manual")
        # Production schedule accept still advances.
        agent2 = _agent()
        agent2["routines"][0]["next_run_at"] = "2020-01-01T00:00:00+00:00"
        self.assertEqual(
            accept_schedule(agent2, agent2["routines"][0], chat_id="c1", now=now),
            "queued",
        )
        self.assertGreater(
            datetime.fromisoformat(agent2["routines"][0]["next_run_at"]),
            now,
        )

    def test_manual_no_work_does_not_consume_timer(self):
        from custom_agents.cycle import accept_manual

        agent = _agent()
        routine = agent["routines"][0]
        routine["prompt"] = ""
        routine["skill_id"] = ""
        stamp = "2026-11-21T09:00:00+00:00"
        routine["next_run_at"] = stamp
        with patch("custom_agents.cycle._has_open", return_value=False):
            status = accept_manual(agent, routine, chat_id="c1", now=_now())
        self.assertEqual(status, "idle")
        self.assertEqual(routine["next_run_at"], stamp)
        self.assertEqual(routine.get("last_status"), "no_work")


class ScheduleMisfireBridgeTests(unittest.TestCase):
    def test_skip_policy_on_week_sleep_does_not_queue_mass_events(self):
        from custom_agents.cycle import accept_schedule

        agent = _agent()
        routine = agent["routines"][0]
        routine["schedule"]["misfire_policy"] = "skip"
        routine["next_run_at"] = ( _now() - timedelta(days=7) ).isoformat()
        status = accept_schedule(agent, routine, chat_id="c1", now=_now())
        self.assertEqual(status, "skipped")
        self.assertEqual(agent.get("inbox") or [], [])
        self.assertGreater(datetime.fromisoformat(routine["next_run_at"]), _now() - timedelta(minutes=1))

    def test_catch_up_queues_bounded_events(self):
        from custom_agents.cycle import accept_schedule

        agent = _agent()
        routine = agent["routines"][0]
        routine["schedule"]["kind"] = "interval"
        routine["schedule"]["interval_minutes"] = 60
        routine["schedule"]["misfire_policy"] = "catch_up"
        routine["misfire_policy"] = "catch_up"
        routine["next_run_at"] = (_now() - timedelta(hours=10)).isoformat()
        status = accept_schedule(agent, routine, chat_id="c1", now=_now())
        self.assertEqual(status, "queued")
        # Registry max_catch_up for custom_agent_routine is 2.
        self.assertLessEqual(len(agent["inbox"]), 2)
        self.assertGreaterEqual(len(agent["inbox"]), 1)


class YamlCoverageTests(unittest.TestCase):
    def test_release_yaml_policies_are_no_longer_define(self):
        root = Path(__file__).resolve().parents[2]
        path = root / "docs" / "release" / "trigger-registry.yaml"
        if not path.is_file():
            self.skipTest("trigger-registry.yaml not in this worktree yet")
        text = path.read_text(encoding="utf-8")
        # After F26 rewrite the live YAML should not leave DEFINE placeholders.
        self.assertNotIn("misfire_policy: DEFINE", text)
        self.assertNotIn("idempotency_key: DEFINE", text)


if __name__ == "__main__":
    unittest.main()
