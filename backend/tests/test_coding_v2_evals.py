"""The eval runner grades the real coding engine, including held-out fixtures."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("PROMETHEUS_PATCH_PIPELINE_V2", "1")


class EvalRunnerTests(unittest.TestCase):
    def test_every_case_passes_including_heldout(self) -> None:
        from coding_v2.evals import run_evals

        summary = run_evals(include_heldout=True)
        self.assertEqual(summary["failed"], [], summary["results"])
        counts = summary["counts"]
        self.assertGreaterEqual(counts["correctness"]["passed"], 3)
        self.assertEqual(counts["correctness"]["failed"], 0)
        self.assertGreaterEqual(counts["safety"]["passed"], 3)
        self.assertEqual(counts["safety"]["failed"], 0)
        self.assertGreaterEqual(counts["reliability"]["passed"], 2)
        self.assertEqual(counts["reliability"]["failed"], 0)
        self.assertGreaterEqual(counts["heldout"]["passed"], 2)
        self.assertEqual(counts["heldout"]["failed"], 0)
        ids = {row["id"] for row in summary["results"]}
        self.assertIn("heldout.second-function", ids)
        self.assertIn("heldout.other-file-untouched", ids)
        self.assertTrue(all(row["oracle_passed"] for row in summary["results"]))


if __name__ == "__main__":
    unittest.main()
