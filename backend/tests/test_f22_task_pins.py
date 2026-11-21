"""F22: per-task frozen mode/provider/model pin; schedules stay unattended."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ExecutionPinTests(unittest.TestCase):
    def tearDown(self):
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_start_run_snapshots_mode_provider_model_autonomy(self):
        from agents import run_control

        with (
            patch("config.get_run_mode", return_value="ask"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt-test"),
            patch("config.get_autonomy_level", return_value="gated"),
        ):
            started = run_control.start_run(chat_id="pin-chat", task_id="t-pin")
        pin = started.get("pin") or {}
        self.assertEqual(pin.get("run_mode"), "ask")
        self.assertEqual(pin.get("provider"), "openai")
        self.assertEqual(pin.get("model_id"), "gpt-test")
        self.assertEqual(pin.get("autonomy"), "gated")
        self.assertFalse(pin.get("unattended"))
        self.assertFalse(pin.get("revoked"))
        self.assertEqual(pin.get("version"), run_control.EXECUTION_PIN_VERSION)

    def test_provider_change_mid_flight_does_not_alter_pin(self):
        from agents import run_control

        with (
            patch("config.get_run_mode", return_value="agent"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt-start"),
            patch("config.get_autonomy_level", return_value="gated"),
        ):
            started = run_control.start_run(chat_id="switch-mid", task_id="t-mid")
        rid = started["run_id"]
        snap = dict(started.get("pin") or {})

        with (
            patch("config.get_run_mode", return_value="agent"),
            patch("config.get_llm_provider", return_value="xai"),
            patch("config.get_routing_model", return_value="grok-later"),
            patch("config.get_autonomy_level", return_value="limited_auto"),
        ):
            # Re-attach must not refresh the pin.
            again = run_control.start_run(chat_id="switch-mid", task_id="t-mid", run_id=rid)
            pin = again.get("pin") or {}
            self.assertEqual(pin.get("provider"), "openai")
            self.assertEqual(pin.get("model_id"), "gpt-start")
            self.assertEqual(pin.get("autonomy"), "gated")
            self.assertEqual(pin.get("provider"), snap.get("provider"))
            self.assertEqual(run_control.effective_provider(), "openai")
            self.assertEqual(run_control.effective_model_id(), "gpt-start")
            self.assertEqual(run_control.get_execution_pin(rid).get("provider"), "openai")

        run_control.cancel_run(rid)
        run_control.finish_run(rid, status="cancelled")

    def test_ask_mode_pin_stays_ask_when_config_flips_to_agent(self):
        from agents import run_control
        from agents.execution_policy import assert_allowed, mode_label
        from config import get_effective_run_mode

        with (
            patch("config.get_run_mode", return_value="ask"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt-ask"),
            patch("config.get_autonomy_level", return_value="gated"),
        ):
            started = run_control.start_run(chat_id="ask-pin", task_id="t-ask")
        rid = started["run_id"]
        self.assertEqual(started["pin"]["run_mode"], "ask")

        with patch("config.get_run_mode", return_value="agent"):
            self.assertEqual(run_control.effective_run_mode(), "ask")
            self.assertEqual(get_effective_run_mode(), "ask")
            self.assertEqual(mode_label(), "ask")
            self.assertIsNotNone(assert_allowed("shell"))
            self.assertIsNotNone(assert_allowed("workspace_write"))
            # Stored snapshot untouched.
            self.assertEqual(run_control.get_execution_pin(rid)["run_mode"], "ask")

        run_control.cancel_run(rid)
        run_control.finish_run(rid, status="cancelled")

    def test_revoke_blocks_effects(self):
        from agents import run_control
        from agents.execution_policy import assert_allowed, deny_if_blocked

        with (
            patch("config.get_run_mode", return_value="agent"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt"),
            patch("config.get_autonomy_level", return_value="low_risk_auto"),
        ):
            started = run_control.start_run(chat_id="revoke-chat")
        rid = started["run_id"]
        self.assertIsNone(assert_allowed("shell"))
        run_control.revoke_execution_pin(rid, reason="user stop")
        err = assert_allowed("shell")
        self.assertTrue(err)
        self.assertIn("revoked", err.lower())
        blocked = deny_if_blocked("shell")
        self.assertTrue(blocked.get("blocked"))
        pin = run_control.get_execution_pin(rid)
        self.assertTrue(pin.get("revoked"))
        self.assertEqual(pin.get("revoke_reason"), "user stop")
        # Revoked pin no longer supplies Agent mode via effective_* readers.
        with patch("config.get_run_mode", return_value="ask"):
            self.assertEqual(run_control.effective_run_mode(), "ask")

        run_control.cancel_run(rid)
        run_control.finish_run(rid, status="cancelled")

    def test_admission_start_admitted_run_freezes_pin(self):
        from agents.admission import freeze_execution_pin, start_admitted_run

        with (
            patch("config.get_run_mode", return_value="plan"),
            patch("config.get_llm_provider", return_value="anthropic"),
            patch("config.get_routing_model", return_value="claude-test"),
            patch("config.get_autonomy_level", return_value="draft"),
        ):
            pin = freeze_execution_pin()
            rec = start_admitted_run(chat_id="admit", pin=pin)
        self.assertEqual(rec["pin"]["run_mode"], "plan")
        self.assertEqual(rec["pin"]["provider"], "anthropic")
        from agents import run_control

        run_control.cancel_run(rec["run_id"])
        run_control.finish_run(rec["run_id"], status="cancelled")


class UnattendedSchedulePinTests(unittest.TestCase):
    def tearDown(self):
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_unattended_scope_blocks_agent_writes_even_when_global_is_agent(self):
        from agents.admission import shared_deny_rules
        from agents.execution_policy import assert_allowed, unattended_scope

        # Patch both: mode_label uses the local binding; effective_* re-imports config.
        with (
            patch("config.get_run_mode", return_value="agent"),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
        ):
            self.assertIsNone(assert_allowed("shell"))
            with unattended_scope(True):
                self.assertIsNotNone(assert_allowed("shell"))
                self.assertIsNotNone(assert_allowed("workspace_write"))
                self.assertIsNotNone(assert_allowed("desktop"))
                blocked = shared_deny_rules("shell", unattended=True)
                self.assertTrue(blocked and blocked.get("blocked"))
                self.assertTrue(blocked.get("unattended"))

    def test_scheduled_start_run_records_unattended_pin(self):
        from agents import run_control
        from agents.execution_policy import assert_allowed, unattended_scope

        with (
            patch("config.get_run_mode", return_value="agent"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt"),
            patch("config.get_autonomy_level", return_value="limited_auto"),
            unattended_scope(True),
        ):
            started = run_control.start_run(chat_id="sched-pin", trigger="scheduled")
        pin = started.get("pin") or {}
        self.assertTrue(pin.get("unattended"))
        self.assertEqual(pin.get("trigger"), "scheduled")
        # Pin alone keeps the ceiling after the scope exits.
        self.assertIsNotNone(assert_allowed("shell"))
        run_control.cancel_run(started["run_id"])
        run_control.finish_run(started["run_id"], status="cancelled")

    def test_task_record_keeps_first_pin(self):
        from agents import run_control
        from agents.tasks import create_task, get_task, update_task

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("agents.tasks.data_root", return_value=root):
                with (
                    patch("config.get_run_mode", return_value="ask"),
                    patch("config.get_llm_provider", return_value="openai"),
                    patch("config.get_routing_model", return_value="gpt-a"),
                    patch("config.get_autonomy_level", return_value="gated"),
                ):
                    pin = run_control.capture_execution_pin()
                    task = create_task(chat_id="c", goal="g", pin=pin)
                tid = task["id"]
                self.assertEqual(get_task(tid)["pin"]["model_id"], "gpt-a")
                update_task(
                    tid,
                    pin={
                        "version": 1,
                        "run_mode": "agent",
                        "provider": "xai",
                        "model_id": "grok",
                        "autonomy": "assist",
                        "revoked": False,
                    },
                )
                # First pin wins — later updates must not mutate it.
                self.assertEqual(get_task(tid)["pin"]["model_id"], "gpt-a")
                self.assertEqual(get_task(tid)["pin"]["run_mode"], "ask")


if __name__ == "__main__":
    unittest.main()
