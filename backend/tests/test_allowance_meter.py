"""Run allowance / spend cap surfaces for the Usage page and live meter."""
from __future__ import annotations

import unittest
from unittest.mock import patch


class AllowanceMeterTests(unittest.TestCase):
    def test_public_run_exposes_cap_warn_and_remaining_inputs(self):
        from agents import run_control

        with patch(
            "agents.run_control.get_spend_limits",
            return_value={"max_tokens_per_run": 10000, "warn_tokens": 4000},
        ):
            pub = run_control.public_run(
                {
                    "run_id": "r1",
                    "tokens_in": 1000,
                    "tokens_out": 500,
                    "status": "running",
                    "children": [],
                    "checkpoints": [],
                }
            )
        self.assertEqual(pub["max_tokens"], 10000)
        self.assertEqual(pub["warn_tokens"], 4000)
        self.assertEqual(pub["tokens_used"], 1500)
        self.assertLess(pub["tokens_used"], pub["warn_tokens"])
        self.assertEqual(pub["spend_phase"], "ok")
        self.assertIn("usd", pub)

    def test_spend_ok_blocks_at_cap(self):
        from agents import run_control

        saved = dict(run_control._RUNS)
        run_control._RUNS.clear()
        try:
            with patch(
                "agents.run_control.get_spend_limits",
                return_value={"max_tokens_per_run": 100, "warn_tokens": 50},
            ):
                run_control._RUNS["r2"] = {
                    "run_id": "r2",
                    "tokens_in": 80,
                    "tokens_out": 30,
                    "status": "running",
                    "children": [],
                    "checkpoints": [],
                }
                ok, info = run_control.spend_ok("r2")
            self.assertFalse(ok)
            self.assertEqual(info["tokens_used"], 110)
            self.assertEqual(info["max_tokens"], 100)
        finally:
            run_control._RUNS.clear()
            run_control._RUNS.update(saved)


if __name__ == "__main__":
    unittest.main()
