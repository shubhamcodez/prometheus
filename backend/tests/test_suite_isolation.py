"""Canary: leftover Ask pins / PROMETHEUS env must not bleed across tests."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch


class SuiteIsolationCanaryTests(unittest.TestCase):
    """Ordered canary: numeric prefixes keep default unittest method order stable."""

    def test_01_leave_ask_pin_dirty(self):
        """Simulate the S0 failure mode (Ask pin left current).

        Historically ``start_run`` left ``current_run_id`` set; a later suite that
        patched ``get_run_mode`` to agent still saw Ask via ``mode_label``.
        """
        from agents import run_control

        with (
            patch("config.get_run_mode", return_value="ask"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt-canary"),
            patch("config.get_autonomy_level", return_value="gated"),
        ):
            started = run_control.start_run(chat_id="isolation-canary")
        self.assertEqual((started.get("pin") or {}).get("run_mode"), "ask")
        self.assertTrue(run_control.current_run_id())
        # Deliberately do not clear — isolation hook must scrub after this method.

    def test_02_agent_shell_gate_not_poisoned(self):
        from agents import run_control
        from agents.execution_policy import assert_allowed

        self.assertIsNone(run_control.current_run_id())
        self.assertIsNone(run_control.current_execution_pin())
        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.hitl.get_autonomy_level", return_value="assist"),
        ):
            self.assertIsNone(assert_allowed("shell"))

    def test_03_set_prometheus_env_marker(self):
        marker = "PROMETHEUS_ISOLATION_CANARY"
        self.assertNotIn(marker, os.environ)
        os.environ[marker] = "1"
        self.assertEqual(os.environ.get(marker), "1")

    def test_04_prometheus_env_marker_restored(self):
        self.assertNotIn("PROMETHEUS_ISOLATION_CANARY", os.environ)


class SuiteIsolationUnitTests(unittest.TestCase):
    def test_reset_for_tests_clears_ask_pin_bleed(self):
        from agents import run_control
        from agents.execution_policy import assert_allowed
        from tests._isolation import reset_process_test_state

        with (
            patch("config.get_run_mode", return_value="ask"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt"),
            patch("config.get_autonomy_level", return_value="gated"),
        ):
            run_control.start_run(chat_id="unit-bleed")
        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            self.assertIsNotNone(assert_allowed("shell"))
        reset_process_test_state()
        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            self.assertIsNone(assert_allowed("shell"))


if __name__ == "__main__":
    unittest.main()
