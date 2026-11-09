"""Architecture checks for the coding/SWE loop: verification, localize, edits, stalls."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from agents.execution_policy import harness_write_scope
from agents.swe_loop import (
    completion_record,
    lookup_is_grounded,
    run_swe_loop,
    summary_contradicts_tests,
)
from agents.swe_tools import dispatch
from tools.localize import localize
from tools.overlay_workspace import OverlayWorkspace


class TestLocalize(unittest.TestCase):
    def test_named_source_outranks_a_repeated_test_and_docs_drop(self):
        root = Path(tempfile.mkdtemp(prefix="prom-loc-"))
        try:
            (root / "billing.py").write_text("def apply_invoice(amount):\n    return amount\n", encoding="utf-8")
            (root / "notes.md").write_text("apply_invoice is documented\n" * 4, encoding="utf-8")
            (root / "readme.txt").write_text("apply_invoice notes\n", encoding="utf-8")
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_billing.py").write_text(
                "def test_apply_invoice():\n    assert apply_invoice\n" * 3,
                encoding="utf-8",
            )
            out = localize(OverlayWorkspace(root), "fix apply_invoice in billing.py")
            self.assertEqual(out["files"][0], "billing.py")
            self.assertGreater(out["scores"]["billing.py"], out["scores"].get("tests/test_billing.py", 0))
            self.assertFalse(any(path.endswith((".md", ".txt")) for path in out["files"]))
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_a_case_and_slash_mismatch_stays_relative(self):
        root = Path(tempfile.mkdtemp(prefix="prom-loc-case-"))
        try:
            (root / "billing.py").write_text("def apply_invoice():\n    return 1\n", encoding="utf-8")
            resolved = str(root.resolve())
            weird = resolved[:1].swapcase() + resolved[1:]
            weird = weird.replace("\\", "/") + "/billing.py"
            self.assertFalse(weird.startswith(resolved))

            def fake_grep(_root, _pattern, **_k):
                return {"ok": True, "matches": [{"path": weird, "line": 1, "snippet": "def apply_invoice():"}]}

            with patch("tools.localize.grep_files", side_effect=fake_grep):
                out = localize(OverlayWorkspace(root), "fix apply_invoice")
            self.assertEqual(out["files"], ["billing.py"])
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)


class TestPatchRecovery(unittest.TestCase):
    def test_numbered_read_prefixes_apply_once(self):
        root = Path(tempfile.mkdtemp(prefix="prom-prefix-"))
        try:
            (root / "billing.py").write_text("def apply_invoice(amount):\n    return amount\n", encoding="utf-8")
            ws = OverlayWorkspace(root)
            out = ws.apply_patch(
                "billing.py",
                "1|def apply_invoice(amount):",
                "1|def apply_invoice(amount, tax):",
            )
            self.assertTrue(out.get("ok"), out)
            self.assertEqual(out.get("recovered"), "line_prefixes")
            self.assertIn("def apply_invoice(amount, tax):", ws.raw_text("billing.py"))
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_a_miss_returns_a_copyable_block(self):
        root = Path(tempfile.mkdtemp(prefix="prom-miss-"))
        try:
            (root / "billing.py").write_text("def apply_invoice(amount):\n    return amount\n", encoding="utf-8")
            ws = OverlayWorkspace(root)
            out = ws.apply_patch(
                "billing.py",
                "1|def apply_invoice(amount):\n2|    return missing\n",
                "1|def apply_invoice(amount):\n2|    return 0\n",
            )
            self.assertFalse(out.get("ok"))
            self.assertIn("def apply_invoice(amount):", out.get("context") or "")
            self.assertNotIn("1|", out.get("context") or "")
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)


class TestCompletionRecord(unittest.TestCase):
    def test_a_passing_claim_is_not_verification(self):
        record = completion_record(summary="Implemented and finished.", model_turns=2, critic={"passed": True})
        self.assertFalse(record["verified"])
        self.assertEqual(record["verification"], "unverified_claim")
        self.assertEqual(record["completion"], "attempted")

    def test_green_tests_after_a_write_are_verified(self):
        record = completion_record(
            substantive_writes=1,
            changed=["pkg.py"],
            last_tests={"passed": True, "summary": "ok"},
            last_syntax={"ok": True},
            last_lsp={"ok": True},
            critic={"passed": False},
            summary="done",
        )
        self.assertTrue(record["verified"])
        self.assertEqual(record["verification"], "tests_passed")
        self.assertFalse(record["critic_passed"])

    def test_failed_tests_stay_executed(self):
        record = completion_record(
            substantive_writes=1,
            last_tests={"passed": False, "summary": "FAILED test_a - AssertionError"},
            summary="all tests passed",
        )
        self.assertFalse(record["verified"])
        self.assertTrue(record["executed"])
        self.assertEqual(record["verification"], "tests_failed")

    def test_a_skipped_suite_is_not_a_pass(self):
        record = completion_record(
            substantive_writes=1,
            last_tests={"passed": True, "skipped": True, "summary": "No test suite"},
            last_syntax={"ok": True},
            summary="done",
        )
        self.assertFalse(record["verified"])
        self.assertEqual(record["verification"], "no_suite_clean")

    def test_lookup_and_report_claims(self):
        self.assertTrue(lookup_is_grounded("see pkg.py:4", "Defined at pkg.py:4"))
        self.assertFalse(lookup_is_grounded("see other.py:9", "Defined at pkg.py:4"))
        self.assertFalse(lookup_is_grounded("not found", "Defined at pkg.py:4"))
        self.assertTrue(summary_contradicts_tests("all tests passed", {"passed": False, "summary": "FAILED"}))
        self.assertTrue(summary_contradicts_tests("all tests passed", {"passed": True, "skipped": True}))
        self.assertFalse(summary_contradicts_tests("the suite failed in test_a", {"passed": False}))
        report = completion_record(
            report_only=True,
            summary="all tests passed",
            last_tests={"passed": False, "summary": "FAILED test_a"},
            model_turns=1,
        )
        self.assertFalse(report["verified"])
        self.assertEqual(report["verification"], "summary_contradicts")


class TestSweLoopSignals(unittest.TestCase):
    def _enter(self, stack: ExitStack, *extra):
        for item in (
            patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            patch("tools.github_issues.fetch_issue", return_value={"ok": False}),
            patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
            patch("agents.swe_loop.lsp_check_python", return_value={"ok": True, "diagnostics": []}),
            patch("tools.office_check.office_finish_block", return_value=None),
            patch("tools.office_check.office_changed_reports", return_value=[]),
            *extra,
        ):
            stack.enter_context(item)

    def test_consecutive_real_edits_are_not_a_stall(self):
        root = Path(tempfile.mkdtemp(prefix="prom-stall-ok-"))
        try:
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            patches = [
                json.dumps(
                    {"tool": "apply_patch", "args": {"path": "pkg.py", "old": f"value = {i}\n", "new": f"value = {i+1}\n"}}
                )
                for i in range(1, 7)
            ]
            seq = iter(patches)

            def fake_llm(*args, **_k):
                system = args[2] if len(args) > 2 else ""
                if "strict code critic" in str(system):
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                try:
                    return next(seq)
                except StopIteration:
                    return json.dumps({"tool": "finish", "args": {"summary": "done"}})

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.run_python_tests", return_value={"passed": True, "summary": "ok"}),
                )
                reply, tool = run_swe_loop(
                    "update pkg.py", str(root), api_key="test", apply_writes=True, max_steps=12
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 7\n", reply)
            self.assertNotIn("no progress", (reply or "").lower())
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(tool.get("verification"), "tests_passed")
            payload = json.loads(tool["result"])
            self.assertTrue(payload["verified"])
            self.assertEqual(payload["completion"], "verified")
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_blocked_retries_without_a_read_still_stop(self):
        root = Path(tempfile.mkdtemp(prefix="prom-stall-block-"))
        calls = {"n": 0}
        try:
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            seq = iter(
                json.dumps(
                    {
                        "tool": "apply_patch",
                        "args": {"path": "pkg.py", "old": f"missing_{i}\n", "new": "value = 2\n"},
                    }
                )
                for i in range(8)
            )

            def fake_llm(*args, **_k):
                system = args[2] if len(args) > 2 else ""
                if "strict code critic" in str(system):
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                try:
                    return next(seq)
                except StopIteration:
                    return json.dumps({"tool": "finish", "args": {"summary": "done"}})

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(stack, patch("agents.swe_loop._llm_json", side_effect=fake_llm))
                reply, tool = run_swe_loop(
                    "update pkg.py", str(root), api_key="test", apply_writes=True, max_steps=12
                )
            self.assertLess(calls["n"], 8)
            self.assertIn("no progress", (reply or "").lower())
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 1\n")
            self.assertFalse(tool.get("verified"))
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_a_finish_claim_without_a_write_is_not_verified(self):
        root = Path(tempfile.mkdtemp(prefix="prom-claim-"))
        try:
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch(
                        "agents.swe_loop._llm_json",
                        return_value=json.dumps({"tool": "finish", "args": {"summary": "Implemented the feature."}}),
                    ),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "add a helper in pkg.py", str(root), api_key="test", apply_writes=True, max_steps=3
                )
            self.assertFalse(tool.get("verified"))
            self.assertEqual(tool.get("verification"), "unverified_claim")
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 1\n")
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_failed_tests_are_not_a_verified_finish(self):
        root = Path(tempfile.mkdtemp(prefix="prom-red-"))
        try:
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            calls = {"n": 0}

            def fake_llm(*args, **_k):
                system = args[2] if len(args) > 2 else ""
                if "strict code critic" in str(system):
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": "FAILED test_a - AssertionError"},
                    ),
                    patch(
                        "agents.swe_tools.run_python_tests",
                        return_value={"passed": False, "summary": "FAILED test_a - AssertionError"},
                    ),
                )
                reply, tool = run_swe_loop(
                    "update pkg.py", str(root), api_key="test", apply_writes=False, max_steps=4
                )
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(tool.get("verification"), "tests_failed")
            self.assertTrue(tool.get("executed"))
            self.assertEqual(tool.get("completion"), "executed")
            self.assertIn("tests_failed", reply)
            payload = json.loads(tool["result"])
            self.assertEqual(payload["phase"], "failed")
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_a_suite_from_before_the_write_does_not_verify_the_edit(self):
        import shutil

        from benchmarks.harness_goal.coding_case import _forget_run
        from tools.diagnostics import run_python_tests as real_run_python_tests

        root = Path(tempfile.mkdtemp(prefix="prom-stale-suite-"))
        seen: list[dict] = []
        tool: dict = {}
        source = "def add(left, right):\n    return left + right\n"
        broken = "    return left - right\n"
        try:
            (root / "pkg.py").write_text(source, encoding="utf-8")
            tests = root / "tests"
            tests.mkdir()
            (tests / "__init__.py").write_text("", encoding="utf-8")
            (tests / "test_pkg.py").write_text(
                "import unittest\n"
                "from pkg import add\n"
                "\n"
                "class AddTests(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n",
                encoding="utf-8",
            )
            editor = {"n": 0}

            def watch(ws, *args, **kwargs):
                out = real_run_python_tests(ws, *args, **kwargs)
                text = ""
                try:
                    text = ws.raw_text("pkg.py")
                except (OSError, UnicodeError, ValueError, FileNotFoundError):
                    text = ""
                seen.append(
                    {
                        "passed": bool(out.get("passed")) if isinstance(out, dict) else None,
                        "skipped": bool(out.get("skipped")) if isinstance(out, dict) else None,
                        "broken": "left - right" in text,
                    }
                )
                return out

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 0.2, "passed": false}'
                editor["n"] += 1
                if editor["n"] == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                if editor["n"] == 2:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {
                                "path": "pkg.py",
                                "old": "    return left + right\n",
                                "new": broken,
                            },
                        }
                    )
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.run_python_tests", side_effect=watch),
                    patch("agents.swe_tools.run_python_tests", side_effect=watch),
                    patch("agents.swe_tools.syntax_check_python", return_value={"ok": True}),
                    patch(
                        "agents.swe_tools.lsp_check_python",
                        return_value={"ok": True, "diagnostics": []},
                    ),
                )
                reply, tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test",
                    apply_writes=False,
                    max_steps=3,
                )
            payload = json.loads(tool["result"])
            self.assertIn("pkg.py", payload.get("changed") or [])
            self.assertTrue(
                any(row["passed"] and not row["skipped"] and not row["broken"] for row in seen),
                seen,
            )
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(tool.get("verification"), "tests_failed")
            self.assertNotEqual(payload.get("phase"), "finished")
            self.assertEqual(payload.get("phase"), "failed")
            self.assertIn("tests_failed", reply)
            self.assertTrue(
                any(row["broken"] and row["passed"] is False and not row["skipped"] for row in seen),
                seen,
            )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), source)
        finally:
            _forget_run(tool if isinstance(tool, dict) else {})
            shutil.rmtree(root, ignore_errors=True)

    def test_a_red_suite_after_the_budget_gets_one_repair(self):
        from agents.swe_loop import _CRITIC_RETRIES, _MAX_STEPS, fit_swe_messages
        from benchmarks.harness_goal.coding_case import _score_red_suite, red_suite_problems

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)
        seen = {"recovery": 0}
        real = fit_swe_messages

        def spy(messages, **kwargs):
            fitted = real(messages, **kwargs)
            blob = "\n".join(str(item.get("content") or "") for item in messages or [])
            if "The test suite failed" in blob:
                seen["recovery"] += 1
                seen["provider"] = kwargs.get("provider")
                self.assertIs(fitted, messages)
                self.assertNotIn("verified", blob.lower())
                self.assertTrue("AssertionError" in blob or "FAIL" in blob)
            return fitted

        with patch("agents.swe_loop.fit_swe_messages", side_effect=spy):
            detail = _score_red_suite()
        problems = red_suite_problems(detail)
        self.assertFalse(problems, problems)
        self.assertEqual(seen["recovery"], 2)
        self.assertEqual(seen["provider"], "openai")
        self.assertTrue(detail["recovery_verified"])
        self.assertEqual(detail["recovery_verification"], "tests_passed")
        self.assertTrue(detail["recovery_unittest_passed"])
        self.assertTrue(detail["recovery_file_fixed"])
        self.assertEqual(detail["recovery_model_turns"], 3)
        self.assertEqual(detail["recovery_critic_calls"], 0)
        self.assertNotIn("verified", str(detail["recovery_prompt"]).lower())
        self.assertIn("AssertionError", detail["recovery_prompt"])
        self.assertFalse(detail["stall_verified"])
        self.assertEqual(detail["stall_verification"], "tests_failed")
        self.assertTrue(detail["stall_still_wrong"])
        self.assertTrue(detail["stall_unittest_failed"])
        self.assertEqual(detail["stall_model_turns"], 3)

    def test_a_passing_suite_skips_the_critic_follow_up(self):
        import shutil

        from agents.swe_loop import _CRITIC_RETRIES, _MAX_STEPS, _passed_suite, critic_evaluate as real_critic
        from benchmarks.harness_goal.coding_case import (
            _FIXED,
            _FINISH,
            _GOAL,
            _PATCH,
            _forget_run,
            _make_repo,
            _unittest_result,
        )
        from tools.diagnostics import run_python_tests as real_run_python_tests

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)
        self.assertFalse(_passed_suite(None))
        self.assertFalse(_passed_suite({"passed": True, "skipped": True, "summary": "No test suite"}))
        self.assertFalse(_passed_suite({"passed": False, "summary": "ERROR: collection failed"}))
        self.assertFalse(
            _passed_suite({"passed": False, "summary": "FAILED test_add - AssertionError"})
        )

        root = Path(tempfile.mkdtemp(prefix="prom-green-suite-"))
        state = {
            "llm": 0,
            "editor": 0,
            "critic": 0,
            "entries": 0,
            "at_suite": None,
            "editor_at_suite": None,
            "suite": None,
        }
        tool: dict = {}
        try:
            _make_repo(root)
            red = _unittest_result(root)
            red_out = (red.stdout or "") + (red.stderr or "")
            self.assertNotEqual(red.returncode, 0)
            self.assertTrue("AssertionError" in red_out or "FAIL" in red_out)

            def watch_tests(*args, **kwargs):
                out = real_run_python_tests(*args, **kwargs)
                if (
                    isinstance(out, dict)
                    and out.get("passed") is True
                    and not out.get("skipped")
                    and state["at_suite"] is None
                ):
                    state["suite"] = out
                    state["at_suite"] = state["llm"]
                    state["editor_at_suite"] = state["editor"]
                return out

            def fake_llm(*args, **_kwargs):
                state["llm"] += 1
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    state["critic"] += 1
                    return '{"score": 0.2}'
                state["editor"] += 1
                if state["editor"] == 1:
                    return _PATCH
                return _FINISH

            def counting_critic(*args, **kwargs):
                state["entries"] += 1
                return real_critic(*args, **kwargs)

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                stack.enter_context(patch("agents.execution_policy.get_run_mode", return_value="agent"))
                stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.run_python_tests", side_effect=watch_tests),
                    patch("agents.swe_loop.critic_evaluate", side_effect=counting_critic),
                )
                _reply, tool = run_swe_loop(
                    _GOAL,
                    str(root),
                    api_key="offline",
                    provider="openai",
                    apply_writes=True,
                    max_steps=2,
                )
            self.assertIsNotNone(state["at_suite"])
            self.assertGreaterEqual(state["editor_at_suite"], 2)
            self.assertEqual(state["editor"], state["editor_at_suite"])
            self.assertEqual(state["llm"], state["at_suite"])
            self.assertEqual(state["critic"], 0)
            self.assertEqual(state["entries"], 0)
            self.assertTrue(_passed_suite(state["suite"]))
            summary = str((state["suite"] or {}).get("summary") or "")
            self.assertIn("Ran 1", summary)
            self.assertIn("failures=0", summary)
            self.assertNotIn("ERROR", summary)
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(tool.get("verification"), "tests_passed")
            self.assertFalse(tool.get("critic_passed"))
            payload = json.loads(tool["result"])
            self.assertEqual(payload.get("phase"), "finished")
            self.assertEqual(payload.get("verification"), "tests_passed")
            self.assertTrue(payload.get("verified"))
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), _FIXED)
            green = _unittest_result(root)
            self.assertEqual(green.returncode, 0, (green.stdout or "") + (green.stderr or ""))
        finally:
            _forget_run(tool if isinstance(tool, dict) else {})
            shutil.rmtree(root, ignore_errors=True)

    def test_a_green_suite_inside_the_loop_skips_critic_retries(self):
        import shutil

        from agents.swe_loop import _CRITIC_RETRIES, _MAX_STEPS, _passed_suite
        from benchmarks.harness_goal.coding_case import (
            _BUGGY,
            _FIXED,
            _GOAL,
            _PATCH,
            _forget_run,
            _make_repo,
            _unittest_result,
        )
        from tools.diagnostics import run_python_tests as real_run_python_tests

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)
        # Patch, run_tests, finish, then the two retries. The budget can hold them.
        budget = 1 + 1 + 1 + _CRITIC_RETRIES
        self.assertEqual(budget, 5)

        root = Path(tempfile.mkdtemp(prefix="prom-inloop-green-"))
        claim_root = Path(tempfile.mkdtemp(prefix="prom-inloop-claim-"))
        state = {
            "llm": 0,
            "editor": 0,
            "critic": 0,
            "at_suite": None,
            "editor_at_suite": None,
            "suite": None,
        }
        claim_state = {"llm": 0, "editor": 0, "critic": 0}
        tool: dict = {}
        claim: dict = {}
        run_tests = json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
        claim_finish = json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})
        try:
            _make_repo(root)
            _make_repo(claim_root)
            red = _unittest_result(root)
            red_out = (red.stdout or "") + (red.stderr or "")
            self.assertNotEqual(red.returncode, 0)
            self.assertTrue("AssertionError" in red_out or "FAIL" in red_out)
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), _BUGGY)

            def watch_tests(*args, **kwargs):
                out = real_run_python_tests(*args, **kwargs)
                if (
                    isinstance(out, dict)
                    and out.get("passed") is True
                    and not out.get("skipped")
                    and state["at_suite"] is None
                ):
                    state["suite"] = out
                    state["at_suite"] = state["llm"]
                    state["editor_at_suite"] = state["editor"]
                return out

            def fake_llm(*args, **_kwargs):
                state["llm"] += 1
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    state["critic"] += 1
                    return '{"score": 0.2}'
                state["editor"] += 1
                if state["editor"] == 1:
                    return _PATCH
                if state["editor"] == 2:
                    return run_tests
                return claim_finish

            def claim_llm(*args, **_kwargs):
                claim_state["llm"] += 1
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    claim_state["critic"] += 1
                    return '{"score": 0.2}'
                claim_state["editor"] += 1
                return claim_finish

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                stack.enter_context(patch("agents.execution_policy.get_run_mode", return_value="agent"))
                stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                stack.enter_context(
                    patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""})
                )
                stack.enter_context(patch("tools.github_issues.fetch_issue", return_value={"ok": False}))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_tools.run_python_tests", side_effect=watch_tests),
                )
                _reply, tool = run_swe_loop(
                    _GOAL,
                    str(root),
                    api_key="offline",
                    provider="openai",
                    apply_writes=True,
                    max_steps=budget,
                )
            self.assertIsNotNone(state["at_suite"])
            self.assertEqual(state["editor_at_suite"], 2)
            self.assertEqual(state["editor"] - state["editor_at_suite"], 1)
            self.assertLess(state["editor"] - state["editor_at_suite"], _CRITIC_RETRIES)
            # The finish still runs. critic_evaluate does not, so this model call is gone.
            self.assertEqual(state["critic"], 0)
            self.assertEqual(state["llm"], state["at_suite"] + 1 + state["critic"])
            self.assertTrue(_passed_suite(state["suite"]))
            summary = str((state["suite"] or {}).get("summary") or "")
            self.assertIn("Ran 1", summary)
            self.assertIn("failures=0", summary)
            self.assertNotIn("ERROR", summary)
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(tool.get("verification"), "tests_passed")
            self.assertFalse(tool.get("critic_passed"))
            payload = json.loads(tool["result"])
            self.assertEqual(payload.get("phase"), "finished")
            self.assertEqual(payload.get("verification"), "tests_passed")
            self.assertTrue(payload.get("verified"))
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), _FIXED)
            green = _unittest_result(root)
            self.assertEqual(green.returncode, 0, (green.stdout or "") + (green.stderr or ""))

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                stack.enter_context(patch("agents.execution_policy.get_run_mode", return_value="agent"))
                stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                stack.enter_context(
                    patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""})
                )
                stack.enter_context(patch("tools.github_issues.fetch_issue", return_value={"ok": False}))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=claim_llm),
                )
                _claim_reply, claim = run_swe_loop(
                    _GOAL,
                    str(claim_root),
                    api_key="offline",
                    provider="openai",
                    apply_writes=True,
                    max_steps=1 + _CRITIC_RETRIES,
                )
            self.assertEqual(claim_state["editor"], 1 + _CRITIC_RETRIES)
            self.assertFalse(claim.get("verified"), claim)
            self.assertNotEqual(claim.get("verification"), "tests_passed")
            self.assertEqual(claim.get("verification"), "unverified_claim")
            self.assertEqual((claim_root / "pkg.py").read_text(encoding="utf-8"), _BUGGY)
        finally:
            _forget_run(tool if isinstance(tool, dict) else {})
            _forget_run(claim if isinstance(claim, dict) else {})
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(claim_root, ignore_errors=True)

    def test_a_passed_suite_with_a_write_does_not_call_critic_evaluate(self):
        import shutil

        from agents.swe_loop import _CRITIC_RETRIES, _MAX_STEPS, _passed_suite
        from benchmarks.harness_goal.coding_case import (
            _BUGGY,
            _FIXED,
            _GOAL,
            _PATCH,
            _forget_run,
            _make_repo,
            _unittest_result,
        )
        from tools.diagnostics import run_python_tests as real_run_python_tests

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)
        # Patch, run_tests, finish, and room for the two retries. They must not run.
        budget = 1 + 1 + 1 + _CRITIC_RETRIES
        self.assertEqual(budget, 5)

        root = Path(tempfile.mkdtemp(prefix="prom-skip-critic-"))
        claim_root = Path(tempfile.mkdtemp(prefix="prom-skip-critic-claim-"))
        state = {"editor": 0, "critic": 0, "at_suite": None, "editor_at_suite": None, "suite": None}
        claim_state = {"editor": 0, "critic": 0}
        tool: dict = {}
        claim: dict = {}
        run_tests = json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
        finish = json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})
        try:
            _make_repo(root)
            _make_repo(claim_root)
            red = _unittest_result(root)
            red_out = (red.stdout or "") + (red.stderr or "")
            self.assertNotEqual(red.returncode, 0)
            self.assertTrue("AssertionError" in red_out or "FAIL" in red_out)
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), _BUGGY)

            def watch_tests(*args, **kwargs):
                out = real_run_python_tests(*args, **kwargs)
                if (
                    isinstance(out, dict)
                    and out.get("passed") is True
                    and not out.get("skipped")
                    and state["at_suite"] is None
                ):
                    state["suite"] = out
                    state["at_suite"] = state["editor"]
                    state["editor_at_suite"] = state["editor"]
                return out

            def fake_llm(*_args, **_kwargs):
                state["editor"] += 1
                if state["editor"] == 1:
                    return _PATCH
                if state["editor"] == 2:
                    return run_tests
                return finish

            def guard_critic(*_args, **_kwargs):
                state["critic"] += 1
                if state["at_suite"] is not None:
                    raise AssertionError("critic_evaluate called after a passed suite")
                return {
                    "score": 0.2,
                    "passed": False,
                    "issues": ["called before the suite"],
                    "retry_instructions": "",
                }

            def claim_llm(*_args, **_kwargs):
                claim_state["editor"] += 1
                return finish

            def claim_critic(*_args, **_kwargs):
                claim_state["critic"] += 1
                return {
                    "score": 0.2,
                    "passed": False,
                    "issues": ["no suite"],
                    "retry_instructions": "run tests",
                }

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                stack.enter_context(patch("agents.execution_policy.get_run_mode", return_value="agent"))
                stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                stack.enter_context(
                    patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""})
                )
                stack.enter_context(patch("tools.github_issues.fetch_issue", return_value={"ok": False}))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_tools.run_python_tests", side_effect=watch_tests),
                    patch("agents.swe_loop.critic_evaluate", side_effect=guard_critic),
                )
                _reply, tool = run_swe_loop(
                    _GOAL,
                    str(root),
                    api_key="offline",
                    provider="openai",
                    apply_writes=True,
                    max_steps=budget,
                )
            self.assertIsNotNone(state["at_suite"])
            self.assertEqual(state["editor_at_suite"], 2)
            self.assertEqual(state["editor"] - state["editor_at_suite"], 1)
            self.assertLess(state["editor"] - state["editor_at_suite"], _CRITIC_RETRIES)
            self.assertEqual(state["critic"], 0)
            self.assertTrue(_passed_suite(state["suite"]))
            summary = str((state["suite"] or {}).get("summary") or "")
            self.assertIn("Ran 1", summary)
            self.assertIn("failures=0", summary)
            self.assertNotIn("ERROR", summary)
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(tool.get("verification"), "tests_passed")
            self.assertFalse(tool.get("critic_passed"))
            payload = json.loads(tool["result"])
            self.assertEqual(payload.get("phase"), "finished")
            self.assertEqual(payload.get("verification"), "tests_passed")
            self.assertTrue(payload.get("verified"))
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), _FIXED)
            green = _unittest_result(root)
            self.assertEqual(green.returncode, 0, (green.stdout or "") + (green.stderr or ""))

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                stack.enter_context(patch("agents.execution_policy.get_run_mode", return_value="agent"))
                stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                stack.enter_context(
                    patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""})
                )
                stack.enter_context(patch("tools.github_issues.fetch_issue", return_value={"ok": False}))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=claim_llm),
                    patch("agents.swe_loop.critic_evaluate", side_effect=claim_critic),
                )
                _claim_reply, claim = run_swe_loop(
                    _GOAL,
                    str(claim_root),
                    api_key="offline",
                    provider="openai",
                    apply_writes=True,
                    max_steps=1 + _CRITIC_RETRIES,
                )
            self.assertGreaterEqual(claim_state["critic"], 1)
            self.assertEqual(claim_state["editor"], 1 + _CRITIC_RETRIES)
            self.assertFalse(claim.get("verified"), claim)
            self.assertEqual(claim.get("verification"), "unverified_claim")
            self.assertEqual((claim_root / "pkg.py").read_text(encoding="utf-8"), _BUGGY)
        finally:
            _forget_run(tool if isinstance(tool, dict) else {})
            _forget_run(claim if isinstance(claim, dict) else {})
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(claim_root, ignore_errors=True)

    def test_a_report_that_claims_a_pass_is_checked_against_the_run(self):
        root = Path(tempfile.mkdtemp(prefix="prom-report-"))
        try:
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with patch(
                "agents.swe_loop._llm_json",
                return_value=json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}}),
            ), patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}), patch(
                "tools.github_issues.fetch_issue", return_value={"ok": False}
            ):
                reply, tool = run_swe_loop(
                    "run pytest and explain the output",
                    str(root),
                    api_key="test",
                    apply_writes=False,
                    max_steps=3,
                )
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(tool.get("verification"), "summary_contradicts")
            self.assertIn("summary_contradicts", reply)
            self.assertIn("No files were changed", reply)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_a_critic_retry_patch_runs_the_suite_again(self):
        import shutil

        from agents.swe_loop import _CRITIC_RETRIES, _MAX_STEPS
        from benchmarks.harness_goal.coding_case import _forget_run

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)
        skipped = {"passed": True, "skipped": True, "summary": "SUITE-BEFORE"}
        cases = (
            {
                "follow": "patch",
                "after": {"passed": True, "summary": "SUITE-AFTER ok"},
                "verified": True,
                "verification": "tests_passed",
                "phase": "finished",
                "disk": "value = 3\n",
                "again": True,
            },
            {
                "follow": "patch",
                "after": {"passed": False, "summary": "FAILED test_add - AssertionError"},
                "verified": False,
                "verification": "tests_failed",
                "phase": "failed",
                "disk": "value = 3\n",
                "again": True,
            },
            {
                "follow": "patch",
                "after": {"passed": True, "skipped": True, "summary": "SUITE-AFTER skipped"},
                "verified": False,
                "verification": "no_suite_clean",
                "phase": "failed",
                "disk": "value = 3\n",
                "again": True,
            },
            {
                "follow": "none",
                "after": None,
                "verified": False,
                "verification": "no_suite_clean",
                "phase": "failed",
                "disk": "value = 2\n",
                "again": False,
            },
            {
                "follow": "comment",
                "after": None,
                "verified": False,
                "verification": "no_suite_clean",
                "phase": "failed",
                "disk": "value = 2  # note\n",
                "again": False,
            },
        )

        def run_case(case: dict):
            root = Path(tempfile.mkdtemp(prefix="prom-critic-retry-"))
            events: list[tuple[str, str]] = []
            saw = {"editor": 0, "critic": 0, "follow": 0}
            tool: dict = {}

            def text_of(ws) -> str:
                try:
                    return ws.raw_text("pkg.py")
                except (OSError, UnicodeError, ValueError, FileNotFoundError):
                    return ""

            def watch_syntax(ws, *_args, **_kwargs):
                events.append(("syntax", text_of(ws)))
                return {"ok": True}

            def watch_lsp(ws, *_args, **_kwargs):
                events.append(("lsp", text_of(ws)))
                return {"ok": True, "diagnostics": []}

            def watch_tests(ws, *_args, **_kwargs):
                text = text_of(ws)
                events.append(("tests", text))
                if "value = 3" in text and case["after"] is not None:
                    return dict(case["after"])
                return dict(skipped)

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "You are a strict code critic" in system:
                    saw["critic"] += 1
                    return (
                        '{"score": 0.2, "passed": false, "issues": ["not done"], '
                        '"retry_instructions": "patch the file"}'
                    )
                if "The critic rejected the edit" in system:
                    saw["follow"] += 1
                    if case["follow"] == "patch":
                        return json.dumps(
                            {
                                "tool": "apply_patch",
                                "args": {"path": "pkg.py", "old": "value = 2\n", "new": "value = 3\n"},
                            }
                        )
                    if case["follow"] == "comment":
                        return json.dumps(
                            {
                                "tool": "apply_patch",
                                "args": {
                                    "path": "pkg.py",
                                    "old": "value = 2\n",
                                    "new": "value = 2  # note\n",
                                },
                            }
                        )
                    return "no patch"
                saw["editor"] += 1
                if saw["editor"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.execution_policy.get_run_mode", return_value="agent"))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.syntax_check_python", side_effect=watch_syntax),
                        patch("agents.swe_loop.lsp_check_python", side_effect=watch_lsp),
                        patch("agents.swe_loop.run_python_tests", side_effect=watch_tests),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        provider="openai",
                        apply_writes=True,
                        max_steps=2,
                    )
                disk = (root / "pkg.py").read_text(encoding="utf-8")
                return reply, tool, events, saw, disk
            finally:
                _forget_run(tool if isinstance(tool, dict) else {})
                shutil.rmtree(root, ignore_errors=True)

        for case in cases:
            reply, tool, events, saw, disk = run_case(case)
            payload = json.loads(tool["result"])
            test_at = [i for i, (kind, _text) in enumerate(events) if kind == "tests"]
            self.assertEqual(saw["editor"], 2, case)
            self.assertEqual(saw["critic"], 1, case)
            self.assertEqual(saw["follow"], 1, case)
            self.assertIs(tool.get("critic_passed"), False, tool)
            self.assertIs(tool.get("verified"), case["verified"], tool)
            self.assertEqual(tool.get("verification"), case["verification"], tool)
            self.assertEqual(payload.get("phase"), case["phase"], payload)
            self.assertEqual(payload.get("verification"), case["verification"], payload)
            self.assertEqual(disk, case["disk"], case)
            self.assertGreaterEqual(len(test_at), 1, events)
            self.assertIn("value = 2", events[test_at[0]][1])
            self.assertNotIn("value = 3", events[test_at[0]][1])
            if case["again"]:
                self.assertGreaterEqual(len(test_at), 2, events)
                self.assertIn("value = 3", events[test_at[1]][1])
                second = test_at[1]
                self.assertTrue(
                    any(
                        kind == "syntax" and "value = 3" in text and test_at[0] < i < second
                        for i, (kind, text) in enumerate(events)
                    ),
                    events,
                )
                self.assertTrue(
                    any(
                        kind == "lsp" and "value = 3" in text and test_at[0] < i < second
                        for i, (kind, text) in enumerate(events)
                    ),
                    events,
                )
                self.assertIn(case["after"]["summary"], reply)
                self.assertNotIn("SUITE-BEFORE", reply)
            else:
                self.assertEqual(len(test_at), 1, events)
                self.assertFalse(any("value = 3" in text for _kind, text in events), events)
                self.assertIn("SUITE-BEFORE", reply)
                self.assertNotIn("SUITE-AFTER", reply)


class TestGotoOverlay(unittest.TestCase):
    def test_definition_uses_the_overlay_not_disk(self):
        root = Path(tempfile.mkdtemp(prefix="prom-goto-"))
        try:
            (root / "pkg.py").write_text("x = 1\n", encoding="utf-8")
            ws = OverlayWorkspace(root)
            ws.write("pkg.py", "def fresh():\n    return fresh\n")
            found = dispatch(
                ws,
                "goto_definition",
                {"path": "pkg.py", "line": 2, "col": 12},
                run_id="t",
                plan=[],
            )
            self.assertTrue(found.get("ok"), found)
            self.assertEqual(found.get("line"), 1)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)


class TestLspUnavailable(unittest.TestCase):
    def test_a_dead_server_is_not_reported_as_a_clean_file(self):
        from tools.lsp_client import run_lsp_diagnostics

        root = Path(tempfile.mkdtemp(prefix="prom-lsp-"))
        try:
            (root / "pkg.py").write_text("x = 1\n", encoding="utf-8")
            ws = OverlayWorkspace(root)
            ws.write("pkg.py", "x = 2\n")
            with patch("tools.lsp_client.LspClient", side_effect=RuntimeError("server down")):
                out = run_lsp_diagnostics(ws)
            self.assertTrue(out.get("ok"))
            self.assertTrue(out.get("unavailable"))
            self.assertIn("server down", out.get("error") or "")
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)


class TestTestProcess(unittest.TestCase):
    def test_a_stop_during_the_command_returns_without_waiting_out_the_timeout(self):
        from tools import diagnostics

        previous = diagnostics._TEST_RUN_ID
        diagnostics._TEST_RUN_ID = "arch-cancel"
        started = time.perf_counter()
        try:
            with patch("agents.run_control.stop_reason", return_value="Stopped by user."):
                result = diagnostics._run_command(
                    Path("."),
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    20,
                )
            elapsed = time.perf_counter() - started
        finally:
            diagnostics._TEST_RUN_ID = previous
        self.assertLess(elapsed, 5.0, result)
        self.assertTrue(result.get("skipped"), result)
        self.assertIn("Stopped", result.get("error") or "")

    def test_a_timeout_closes_the_child_process_tree(self):
        from tools.diagnostics import _run_command

        root = Path(tempfile.mkdtemp(prefix="prom-job-"))
        pidfile = root / "child.pid"
        script = root / "parent.py"
        script.write_text(
            "import subprocess, sys, time\n"
            "from pathlib import Path\n"
            "proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "Path(sys.argv[1]).write_text(str(proc.pid), encoding='utf-8')\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        child = 0
        try:
            started = time.perf_counter()
            result = _run_command(root, [sys.executable, str(script), str(pidfile)], 1)
            elapsed = time.perf_counter() - started
            self.assertFalse(result.get("ok"), result)
            self.assertLess(elapsed, 12.0, result)
            if pidfile.is_file():
                child = int(pidfile.read_text(encoding="utf-8").strip() or "0")
            if result.get("containment") == "job" and child:
                self.assertFalse(_alive(child), f"child {child} still alive after job close")
        finally:
            if child and _alive(child):
                _kill(child)
            import shutil

            shutil.rmtree(root, ignore_errors=True)


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        import os

        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _kill(pid: int) -> None:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)
        if handle:
            ctypes.windll.kernel32.TerminateProcess(handle, 1)
            ctypes.windll.kernel32.CloseHandle(handle)
        return
    import os

    try:
        os.kill(pid, 9)
    except OSError:
        pass


class SweTaskBriefTests(unittest.TestCase):
    def test_the_user_turn_keeps_a_chat_brief_the_goal_does_not_carry(self):
        root = Path(tempfile.mkdtemp(prefix="prom-brief-"))
        seen: dict[str, str] = {}
        try:
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")

            def fake_llm(*args, **_k):
                messages = args[3] if len(args) > 3 else []
                for message in messages:
                    content = str(message.get("content") or "")
                    if "Coding-benchmark task" in content:
                        seen["user"] = content
                system = args[2] if len(args) > 2 else ""
                if "strict code critic" in str(system):
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                return json.dumps({"tool": "finish", "args": {"summary": "pkg.py:1 defines value"}})

            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                stack.enter_context(patch("agents.run_control.current_chat_id", return_value="chat-brief"))
                stack.enter_context(
                    patch(
                        "memory.task_brief.render_task_brief",
                        return_value="TASK STATE (canonical brief): KEEP-PARSER",
                    )
                )
                stack.enter_context(patch("agents.swe_loop._llm_json", side_effect=fake_llm))
                from agents.swe_loop import run_swe_loop

                run_swe_loop(
                    "where is value defined",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=2,
                )
            self.assertIn("KEEP-PARSER", seen.get("user", ""))
            self.assertLess(seen["user"].find("KEEP-PARSER"), seen["user"].find("Coding-benchmark task"))
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_a_goal_that_already_has_the_brief_is_not_loaded_again(self):
        from agents.swe_loop import _swe_task_brief

        with patch("memory.task_brief.render_task_brief", side_effect=AssertionError("reload")):
            self.assertEqual(
                _swe_task_brief("TASK STATE (canonical brief): already in the goal", "openai"),
                "",
            )

    def test_local_brief_budget_does_not_probe_hardware(self):
        from agents.swe_loop import _swe_brief_chars

        def budget(*, allow_probe=True):
            if allow_probe:
                raise AssertionError("probe")
            return {"reliable": True, "context_tokens": 4096}

        with patch("agents.hardware.inference_budget", side_effect=budget):
            # 4096-token window: a quarter of the window, still under the 2500 cap.
            self.assertEqual(_swe_brief_chars("local"), 1024)
            self.assertEqual(_swe_brief_chars("openai"), 4000)
            self.assertLess(_swe_brief_chars("local"), 2500)


if __name__ == "__main__":
    unittest.main()
