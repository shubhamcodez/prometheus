"""F21 / PR-21: eval graders and exit codes fail closed."""
from __future__ import annotations

import unittest

from benchmarks.catalog import GENERAL_CASES
from benchmarks.grading import (
    grade_expect_contains,
    grade_general_case,
    grade_gsm8k,
    gold_run_ok,
    suite_passed,
)


class GradingNegativeControls(unittest.TestCase):
    def test_empty_reply_fails(self):
        item = {"expect_contains": ["3628800"]}
        self.assertFalse(grade_general_case(item, ""))
        self.assertFalse(grade_general_case(item, "   "))

    def test_gold_phrase_in_wrong_reply_fails_exact(self):
        item = {"expect_exact": "12", "expect_contains": ["12"]}
        self.assertFalse(grade_general_case(item, "The tip is 12 dollars maybe 120"))
        self.assertFalse(grade_general_case(item, "120"))
        self.assertTrue(grade_general_case(item, "12"))

    def test_numeric_substring_is_not_a_pass(self):
        self.assertFalse(grade_expect_contains("answer 120", ["12"]))
        self.assertTrue(grade_expect_contains("answer 12", ["12"]))

    def test_nonempty_wrong_reply_fails(self):
        item = next(c for c in GENERAL_CASES if c["id"] == "general_factorial")
        self.assertFalse(grade_general_case(item, "done"))
        self.assertFalse(grade_general_case(item, "362880"))
        self.assertTrue(grade_general_case(item, "3628800"))

    def test_gsm8k_rejects_buried_gold(self):
        gold = "42"
        self.assertFalse(grade_gsm8k("", gold))
        self.assertFalse(grade_gsm8k("I considered 42 then printed 7", gold))
        self.assertTrue(grade_gsm8k("working...\n42", gold))
        self.assertTrue(grade_gsm8k("42", gold))


class SuiteExitOracle(unittest.TestCase):
    def test_empty_suite_fails(self):
        self.assertFalse(suite_passed([], "gold"))
        self.assertFalse(suite_passed([], "swe"))

    def test_gold_requires_buggy_red_and_patch_green(self):
        good = {"id": "mean_bias", "kind": "swe-gold", "passed": True, "before_passed": False}
        soft = {"id": "mean_bias", "kind": "swe-gold", "passed": True, "before_passed": True}
        red = {"id": "mean_bias", "kind": "swe-gold", "passed": False, "before_passed": False}
        self.assertTrue(gold_run_ok(good))
        self.assertFalse(gold_run_ok(soft))
        self.assertFalse(gold_run_ok(red))
        self.assertTrue(suite_passed([good], "gold"))
        self.assertFalse(suite_passed([soft], "gold"))
        self.assertFalse(suite_passed([good, red], "gold"))

    def test_half_pass_rate_is_not_enough(self):
        runs = [
            {"id": "a", "kind": "swe", "passed": True},
            {"id": "b", "kind": "swe", "passed": False},
        ]
        self.assertFalse(suite_passed(runs, "swe"))
        self.assertFalse(suite_passed(runs, "all"))


class PytestDiscoverySmoke(unittest.TestCase):
    def test_pytest_only_modules_export_bare_test_functions(self):
        """Bare test_* functions are invisible to unittest discover; CI must use pytest."""
        import ast
        import pathlib

        backend = pathlib.Path(__file__).resolve().parents[1]
        samples = [
            backend / "tests" / "test_browser_url_qa46.py",
            backend / "tests" / "test_ask_coding_qa49.py",
            backend / "tests" / "test_report_intent_qa42.py",
        ]
        for path in samples:
            self.assertTrue(path.is_file(), path)
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            bare = [
                node.name
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_")
            ]
            classes = [
                node.name
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name.startswith("Test")
            ]
            self.assertTrue(bare, f"{path.name} should define bare test_* functions")
            self.assertFalse(classes, f"{path.name} should stay pytest-style (no Test* class)")


if __name__ == "__main__":
    unittest.main()
