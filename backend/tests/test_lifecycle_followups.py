"""Follow-up lifecycle machines that live outside agents/lifecycles."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.park_lifecycle import (
    ParkDispatch,
    ParkWake,
    classify_park_dispatch,
    park_reason_for_store,
    park_wake_system,
    parse_park_wake,
)


_SYSTEMS = {
    ParkWake.PHONE: "The user sent this from their phone",
    ParkWake.A2A: "Another agent sent this task",
    ParkWake.WEBHOOK: "A webhook woke this session",
    ParkWake.TOKEN_BUDGET: "The token window reset",
    ParkWake.AI: "AI! means edit that spot",
    ParkWake.ISSUE: "the next issue in the queue",
    ParkWake.CI: "Do not push, merge, or delete branches.",
}


class ParkWakeTests(unittest.TestCase):
    def test_known_reasons_are_one_dispatch(self):
        self.assertEqual(classify_park_dispatch("fan"), ParkDispatch.FAN)
        self.assertEqual(classify_park_dispatch("FAN"), ParkDispatch.FAN)
        for wake in ParkWake:
            if wake is ParkWake.FAN:
                self.assertEqual(park_wake_system(wake), "")
                continue
            self.assertEqual(classify_park_dispatch(wake), ParkDispatch.DIRECT)
            system = park_wake_system(wake)
            self.assertIn(_SYSTEMS[wake], system)
            self.assertTrue(system.startswith("You are Prometheus."))

    def test_empty_is_the_token_budget_default_and_unknown_stays_a_checkin(self):
        self.assertIsNone(parse_park_wake(""))
        self.assertIsNone(parse_park_wake("workspace"))
        self.assertEqual(park_reason_for_store(""), ParkWake.TOKEN_BUDGET.value)
        self.assertEqual(park_reason_for_store("  Token Budget "), ParkWake.TOKEN_BUDGET.value)
        self.assertEqual(park_reason_for_store("workspace"), "workspace")
        self.assertEqual(classify_park_dispatch(""), ParkDispatch.LOOP)
        self.assertEqual(classify_park_dispatch("workspace"), ParkDispatch.LOOP)
        self.assertEqual(park_wake_system("workspace"), "")

    def test_park_prompt_writes_the_canonical_reason(self):
        from tools.product_asks import park_prompt

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("tools.product_asks._park_dir", return_value=root):
                omitted = park_prompt("c", "resume", delay_sec=1)
                phone = park_prompt("c", "hi", delay_sec=1, reason="PHONE")
                other = park_prompt("c", "stamp", delay_sec=1, reason="workspace")
            self.assertEqual(omitted["reason"], "token budget")
            self.assertEqual(phone["reason"], "phone")
            self.assertEqual(other["reason"], "workspace")

    def test_loop_checkin_still_skips_in_quiet_hours(self):
        from tools.session_loops import _fire

        item = {"prompt": "check the build", "chat_id": "c", "interval_sec": 30}
        with patch("tools.session_loops.in_quiet_hours", return_value=True):
            with patch("memory.chat_log.append_chat_log"):
                out = _fire(item)
        self.assertEqual(out, "quiet")

    def test_phone_wake_is_not_skipped_for_quiet_hours(self):
        from tools.session_loops import _fire

        item = {"prompt": "check the build", "chat_id": "c", "interval_sec": 0, "reason": "phone"}

        def boom(*_args, **_kwargs):
            raise RuntimeError("past quiet")

        with patch("tools.session_loops.in_quiet_hours", return_value=True):
            with patch("memory.chat_log.append_chat_log"):
                with patch("agents.run_control.start_run", side_effect=boom):
                    out = _fire(item)
        self.assertIsNone(out)
        self.assertIn("past quiet", item.get("last_error") or "")


if __name__ == "__main__":
    unittest.main()
