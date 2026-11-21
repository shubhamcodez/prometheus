"""P0 F11 (SWE critic / forced-edit) and F12 (browser independent graders)."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch


class F11CriticHoldTests(unittest.TestCase):
    def test_decide_hold_when_critic_rejects_even_if_syntax_ok(self):
        from agents.swe_loop import decide_overlay_apply_after_critic

        apply, soft = decide_overlay_apply_after_critic(
            apply_writes=True,
            critic={"passed": False, "score": 0.1, "issues": ["no"]},
            follow_up_edit=False,
            last_tests={"passed": True},
            last_syntax={"ok": True},
            soft_apply=False,
        )
        self.assertFalse(apply)
        self.assertFalse(soft)

    def test_reviewed_override_soft_applies(self):
        from agents.swe_loop import decide_overlay_apply_after_critic

        apply, soft = decide_overlay_apply_after_critic(
            apply_writes=True,
            critic={"passed": False, "score": 0.1, "issues": ["no"]},
            follow_up_edit=False,
            last_tests={"passed": True},
            last_syntax={"ok": True},
            soft_apply=True,
        )
        self.assertTrue(apply)
        self.assertTrue(soft)

    def test_syntax_bad_never_soft_applies(self):
        from agents.swe_loop import decide_overlay_apply_after_critic

        apply, soft = decide_overlay_apply_after_critic(
            apply_writes=True,
            critic={"passed": False, "score": 0.1, "issues": ["no"]},
            follow_up_edit=False,
            last_tests={"passed": True},
            last_syntax={"ok": False},
            soft_apply=True,
        )
        self.assertFalse(apply)
        self.assertFalse(soft)

    def test_default_env_disallows_silent_soft_apply(self):
        from agents.swe_loop import critic_soft_apply_allowed

        with patch.dict("os.environ", {"PROMETHEUS_CRITIC_SOFT_APPLY": "", "PROMETHEUS_CRITIC_HOLD": ""}, clear=False):
            self.assertFalse(critic_soft_apply_allowed())

    def test_force_edit_constants_are_budget_only(self):
        import agents.swe_loop as swe

        src = Path(swe.__file__).read_text(encoding="utf-8")
        self.assertNotIn("Discovery is closed:", src)
        self.assertLess(swe._FORCE_EDIT_LEFT, swe._MAX_STEPS // 2)
        self.assertNotIn("toy repository", src)


class F12IndependentGraderTests(unittest.TestCase):
    def test_synthetic_trace_without_booking_state_fails(self):
        from agents.browser_use.grading import grade_from_state
        from agents.browser_use.sandbox import SandboxSession

        session = SandboxSession()
        state = session.get_independent_state()
        gold = (
            "Browser task.\n\nStep 1: done. Confirmation PB-1001 for Ada Lovelace\n\n"
            "Final page:\nConfirmation PB-1001"
        )
        verdict = grade_from_state(
            state,
            goal="Book a flight from SFO to JFK for Ada Lovelace ada@example.com",
            success="booked",
            trace=gold,
        )
        self.assertFalse(verdict["ok"])
        self.assertTrue(verdict["trace_only_false_positive"])
        self.assertEqual(verdict["grader"], "independent_state")

    def test_real_booking_state_passes_without_needing_trace(self):
        from agents.browser_use.grading import grade_browser_session
        from agents.browser_use.sandbox import SandboxSession, _practice_day, scripted_planner
        from agents.browser_use.loop import run_browser_loop

        day = _practice_day()
        goal = f"Book a flight from SFO to JFK on {day} for Ada Lovelace ada@example.com"
        session = SandboxSession()
        run_browser_loop(goal, session, planner=scripted_planner, max_steps=12)
        verdict = grade_browser_session(session, goal=goal, success="booked", trace="")
        self.assertTrue(verdict["ok"], verdict)
        self.assertEqual(session.page, "done")
        self.assertTrue(session.confirmation)

    def test_core_loop_has_no_flight_workflow_hardcodes(self):
        """Flight corrections belong in scripted_planner, not the general loop (F12)."""
        loop_src = Path(__file__).resolve().parents[1].joinpath(
            "agents", "browser_use", "loop.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("_unchecked_fare", loop_src)
        self.assertNotIn("_passenger_actions", loop_src)
        self.assertNotIn("_book_ref", loop_src)
        self.assertNotIn("Choosing the flight.", loop_src)
        self.assertNotIn("Typing the passenger and confirming.", loop_src)
        self.assertIn("Independent state", loop_src)

    def test_done_without_state_is_refused_for_booking(self):
        from agents.browser_use.loop import run_browser_loop
        from agents.browser_use.sandbox import SandboxSession

        session = SandboxSession()
        calls = {"n": 0}

        def fake_planner(goal, snapshot_text, memory=""):
            calls["n"] += 1
            return {
                "actions": [{"action": "done"}],
                "memory": "Confirmation PB-1001 for Ada",
                "done": True,
            }

        text = run_browser_loop(
            "Book a flight from SFO to JFK for Ada ada@example.com",
            session,
            planner=fake_planner,
            max_steps=3,
        )
        self.assertIn("done refused", text)
        self.assertFalse(session.confirmation)
        self.assertGreaterEqual(calls["n"], 2)

    def test_computer_use_env_scores_state_not_trace(self):
        import sys

        root = Path(__file__).resolve().parents[2]
        rl = root / "rl-envs"
        if str(rl) not in sys.path:
            sys.path.insert(0, str(rl))
        from envs.computer_use_sandbox import ComputerUseSandbox

        env = ComputerUseSandbox("book-sfo-jfk")
        env.reset()
        # Inject a fake "success" into nothing — score must stay 0 without booking DB.
        self.assertFalse(env.succeeded())
        self.assertEqual(env.score(), 0.0)


if __name__ == "__main__":
    unittest.main()
