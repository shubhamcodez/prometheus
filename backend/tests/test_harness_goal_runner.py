"""The harness-goal hardware row copies fields the budget dict already has."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from benchmarks.harness_goal.runner import _score_inference

_COPIED = ("ram_mb", "headroom_mb", "reference_gb", "runtime", "notes")


class InferenceScoreRowTests(unittest.TestCase):
    def test_passed_row_copies_budget_fields_and_omits_missing_keys(self):
        pressured_notes = (
            "Profile cpu_only. Designed size: a 3B-4B Q4 model. "
            "Free RAM is under the 3072 MB pressure line, so the plan stays "
            "on a small model, one sequence, and at most 4096 tokens."
        )
        pressured = {
            "reliable": True,
            "max_concurrent_local_slots": 1,
            "context_tokens": 4096,
            "device": "cpu",
            "ram_mb": 32328,
            "headroom_mb": 8082,
            "reference_gb": 2.0,
            "runtime": "llama.cpp-cpu",
            "notes": pressured_notes,
        }
        fixture = {
            "reliable": True,
            "max_concurrent_local_slots": 1,
            "context_tokens": 4096,
            "device": "cpu",
            "ram_mb": 16384,
            "headroom_mb": 4096,
            "reference_gb": 2.0,
            "runtime": "llama.cpp-cpu",
            "notes": "16 GB CPU fixture notes",
        }
        with patch("agents.hardware.inference_budget", return_value=pressured) as called:
            wide = _score_inference()
        called.assert_called_once_with(allow_probe=False)
        self.assertEqual(wide["status"], "passed")
        self.assertEqual(wide["symbol"], "inference_budget")
        self.assertEqual(wide["slots"], 1)
        self.assertEqual(wide["context_tokens"], 4096)
        self.assertEqual(wide["device"], "cpu")
        self.assertEqual(wide["ram_mb"], 32328)
        self.assertEqual(wide["headroom_mb"], 8082)
        self.assertEqual(wide["reference_gb"], 2.0)
        self.assertEqual(wide["runtime"], "llama.cpp-cpu")
        self.assertEqual(wide["notes"], pressured_notes)
        self.assertNotIn("free_mb", wide)
        self.assertNotIn("free_ram_gb", wide)

        with patch("agents.hardware.inference_budget", return_value=fixture) as called:
            small = _score_inference()
        called.assert_called_once_with(allow_probe=False)
        self.assertEqual(small["ram_mb"], 16384)
        self.assertEqual(small["headroom_mb"], 4096)
        self.assertEqual(small["reference_gb"], 2.0)
        self.assertEqual(small["context_tokens"], wide["context_tokens"])
        self.assertNotEqual(small["ram_mb"], wide["ram_mb"])
        self.assertNotEqual(small["headroom_mb"], wide["headroom_mb"])

        thin = {
            "reliable": True,
            "max_concurrent_local_slots": 1,
            "context_tokens": 4096,
            "device": "cpu",
        }
        with patch("agents.hardware.inference_budget", return_value=thin) as called:
            missing = _score_inference()
        called.assert_called_once_with(allow_probe=False)
        self.assertEqual(missing["status"], "passed")
        self.assertEqual(missing["context_tokens"], 4096)
        for key in _COPIED:
            self.assertNotIn(key, missing)


if __name__ == "__main__":
    unittest.main()
