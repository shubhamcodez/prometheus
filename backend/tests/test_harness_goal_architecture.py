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

    def test_different_failed_patches_still_reach_the_tool(self):
        """A different old string is not the identical-payload stop.

        Eight missing patches are dispatched. The file stays unchanged and the
        run is not verified.
        """
        from agents.swe_loop import dispatch as real_dispatch

        root = Path(tempfile.mkdtemp(prefix="prom-stall-block-"))
        ran: list[str] = []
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

            def watch(ws, tool, args, **kwargs):
                if tool == "apply_patch":
                    ran.append(str((args or {}).get("old") or ""))
                return real_dispatch(ws, tool, args, **kwargs)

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
                    patch("agents.swe_loop.dispatch", side_effect=watch),
                )
                _reply, tool = run_swe_loop(
                    "update pkg.py", str(root), api_key="test", apply_writes=True, max_steps=12
                )
            self.assertEqual(len(ran), 8, ran)
            self.assertEqual(len(set(ran)), 8, ran)
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 1\n")
            self.assertFalse(tool.get("verified"), tool)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_identical_failed_apply_patch_stops_before_the_third_dispatch(self):
        """The same failed apply_patch runs twice. The third identical call does not.

        A later patch with a different body or a different path still reaches the tool.
        The stored error stays on the refused call. A critic pass does not set verified.
        """
        from agents.swe_loop import _MAX_STEPS

        reason = "patch failed: policy.py context mismatch"
        identical = {
            "path": "policy.py",
            "old": "def limit():\n    return 1\n",
            "new": "def limit():\n    return 2\n",
        }
        different_body = {
            "path": "policy.py",
            "old": "def limit():\n    return 1\n",
            "new": "def limit():\n    return 9\n",
        }
        different_path = {"path": "other.py", "old": "x = 1\n", "new": "x = 2\n"}
        sequence = [identical, identical, identical, different_body, different_path]
        dispatched: list[tuple[str, str, str]] = []
        seen: list[str] = []

        def fake_dispatch(_ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            dispatched.append((str(tool), str(payload.get("path") or ""), str(payload.get("new") or "")))
            if tool == "apply_patch":
                return {"ok": False, "error": reason}
            return {"ok": True, "summary": "ok"}

        calls = {"n": 0}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            seen.append(str(messages[-1].get("content") if messages else ""))
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                return json.dumps({"tool": "apply_patch", "args": sequence[index]})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-repeat-patch-"))
        try:
            (root / "policy.py").write_text("def limit():\n    return 1\n", encoding="utf-8")
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=8,
                )
            identical_runs = [row for row in dispatched if row[0] == "apply_patch" and row[2].endswith("return 2\n")]
            body_runs = [row for row in dispatched if row[0] == "apply_patch" and row[2].endswith("return 9\n")]
            path_runs = [row for row in dispatched if row[0] == "apply_patch" and row[1] == "other.py"]
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(len(identical_runs), 2, dispatched)
            self.assertEqual(len(body_runs), 1, dispatched)
            self.assertEqual(len(path_runs), 1, dispatched)
            self.assertGreaterEqual(len(seen), 4, seen)
            self.assertIn(reason, seen[3])
            self.assertFalse(tool.get("verified"), tool)
            self.assertTrue(tool.get("critic_passed"), tool)
            self.assertEqual((root / "policy.py").read_text(encoding="utf-8"), "def limit():\n    return 1\n")
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_dotted_and_cased_apply_patch_is_the_same_edit(self):
        """`./policy.py` is the same failed edit as `policy.py`.

        Two failures of the exact path still run. The next `./policy.py`,
        with the same old and new and no write, does not. On Windows
        `Policy.py` with that same body does not. A different new body on
        `policy.py` still runs. `other.py` with the same old and new still
        runs. The refusal still carries the stored patch error. A POSIX run
        keeps `Policy.py` as its own key. The run is not verified.
        """
        import os

        from agents.swe_loop import _MAX_STEPS, _apply_patch_payload_key

        reason = "patch failed: policy.py context mismatch"
        old = "def limit():\n    return 1\n"
        new = "def limit():\n    return 2\n"
        other_new = "def limit():\n    return 9\n"
        identical = {"path": "policy.py", "old": old, "new": new}
        dotted = {"path": "./policy.py", "old": old, "new": new}
        cased = {"path": "Policy.py", "old": old, "new": new}
        different_body = {"path": "policy.py", "old": old, "new": other_new}
        different_path = {"path": "other.py", "old": old, "new": new}
        folded = os.path.normcase("Policy.py") == os.path.normcase("policy.py")
        sequence = [identical, identical, dotted, cased, different_body, different_path]
        dispatched: list[tuple[str, str, str]] = []
        seen: list[str] = []
        calls = {"n": 0}

        def fake_dispatch(_ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            dispatched.append((str(tool), str(payload.get("path") or ""), str(payload.get("new") or "")))
            if tool == "apply_patch":
                return {"ok": False, "error": reason}
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            seen.append(str(messages[-1].get("content") if messages else ""))
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                return json.dumps({"tool": "apply_patch", "args": sequence[index]})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-dot-patch-"))
        try:
            (root / "policy.py").write_text(old, encoding="utf-8")
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=12,
                )
            exact = [row for row in dispatched if row == ("apply_patch", "policy.py", new)]
            dot_runs = [row for row in dispatched if row == ("apply_patch", "./policy.py", new)]
            case_runs = [row for row in dispatched if row == ("apply_patch", "Policy.py", new)]
            body_runs = [row for row in dispatched if row == ("apply_patch", "policy.py", other_new)]
            path_runs = [row for row in dispatched if row == ("apply_patch", "other.py", new)]
            self.assertEqual(len(dot_runs), 0, dispatched)
            self.assertEqual(len(case_runs), 0 if folded else 1, dispatched)
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(len(exact), 2, dispatched)
            self.assertEqual(len(body_runs), 1, dispatched)
            self.assertEqual(len(path_runs), 1, dispatched)
            self.assertGreaterEqual(len(seen), 4, seen)
            self.assertIn(reason, seen[3])
            self.assertIn(reason, seen[4])
            base_key = _apply_patch_payload_key(identical)
            self.assertEqual(_apply_patch_payload_key(dotted), base_key)
            if folded:
                self.assertEqual(_apply_patch_payload_key(cased), base_key)
            else:
                self.assertNotEqual(_apply_patch_payload_key(cased), base_key)
            self.assertNotEqual(_apply_patch_payload_key(different_body), base_key)
            self.assertNotEqual(_apply_patch_payload_key(different_path), base_key)
            self.assertEqual((root / "policy.py").read_text(encoding="utf-8"), old)
            self.assertEqual((root / "other.py").read_text(encoding="utf-8"), "x = 1\n")
            self.assertFalse(tool.get("verified"), tool)
            self.assertTrue(tool.get("critic_passed"), tool)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_identical_failed_run_tests_stops_before_the_third_dispatch(self):
        """The same failed run_tests command runs twice. The third does not.

        No write sits between the second failure and that third request.
        A different command still reaches the tool. A substantive apply_patch
        makes the same command run again, and the second failure after that
        write still runs. The refusal carries AssertionError: 2 != 5.
        A critic pass does not set verified.
        """
        from agents.swe_loop import _MAX_STEPS, _clip_swe_minimum_tool
        from memory.tokens import estimate_tokens

        reason = "AssertionError: 2 != 5"
        command = "tests/test_pkg.py"
        other = "tests/test_other.py"
        patch_args = {
            "path": "policy.py",
            "old": "def limit():\n    return 1\n",
            "new": "def limit():\n    return 2\n",
        }
        sequence = [
            ("run_tests", {"path": command}),
            ("run_tests", {"path": command}),
            ("run_tests", {"path": command}),
            ("run_tests", {"path": other}),
            ("apply_patch", patch_args),
            ("run_tests", {"path": command}),
            ("run_tests", {"path": command}),
            ("run_tests", {"path": command}),
        ]
        failure = {
            "ok": False,
            "tests": {
                "ok": False,
                "passed": False,
                "skipped": False,
                "summary": reason,
                "stdout": reason,
            },
        }
        dispatched: list[tuple[str, str]] = []
        seen: list[str] = []
        calls = {"n": 0}

        def fake_dispatch(_ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            if tool == "run_tests":
                dispatched.append(("run_tests", str(payload.get("path") or "")))
                return dict(failure)
            if tool == "apply_patch":
                dispatched.append(("apply_patch", str(payload.get("path") or "")))
                # Bytes must change so the loop clears the failed-command count.
                path = str(payload.get("path") or "")
                old = str(payload.get("old") or "")
                new = str(payload.get("new") or "")
                if path and new:
                    patched = _ws.apply_patch(path, old, new)
                    if not patched.get("ok"):
                        return {"ok": False, "path": path, "error": patched.get("error")}
                return {"ok": True, "path": path}
            dispatched.append((str(tool), ""))
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            seen.append(str(messages[-1].get("content") if messages else ""))
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                tool, payload = sequence[index]
                return json.dumps({"tool": tool, "args": payload})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-repeat-tests-"))
        try:
            (root / "policy.py").write_text("def limit():\n    return 1\n", encoding="utf-8")
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_pkg.py").write_text("def test_limit():\n    assert 2 == 5\n", encoding="utf-8")
            (tests / "test_other.py").write_text("def test_other():\n    assert 1 == 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": reason},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=12,
                )
            patch_at = next(i for i, row in enumerate(dispatched) if row[0] == "apply_patch")
            before = [row for row in dispatched[:patch_at] if row == ("run_tests", command)]
            after = [row for row in dispatched[patch_at + 1 :] if row == ("run_tests", command)]
            others = [row for row in dispatched if row == ("run_tests", other)]
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(len(before), 2, dispatched)
            self.assertEqual(len(others), 1, dispatched)
            self.assertEqual(len(after), 2, dispatched)
            self.assertGreaterEqual(len(seen), 4, seen)
            self.assertIn(reason, seen[3])
            clipped = _clip_swe_minimum_tool(seen[3], 21)
            self.assertIn(reason, clipped)
            self.assertLessEqual(estimate_tokens(clipped), 21)
            self.assertFalse(tool.get("verified"), tool)
            self.assertTrue(tool.get("critic_passed"), tool)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_dot_slash_run_tests_is_the_same_command(self):
        """`./tests/test_pkg.py` is the same failed command as `tests/test_pkg.py`.

        Two failures of the exact command still run. The next `./tests/test_pkg.py`,
        with no write, does not. `tests/test_other.py` still runs. Two failures of
        `tests/test_pkg.py -k login` still run. `tests/test_pkg.py -k signup` still
        runs. `./tests/test_pkg.py -k login` does not. A substantive apply_patch
        makes the exact command run again, including its second failure. The
        refusal carries AssertionError: 2 != 5. A critic pass does not set verified.
        """
        import os

        from agents.swe_loop import _MAX_STEPS, _clip_swe_minimum_tool, _run_tests_command_key
        from memory.tokens import estimate_tokens

        reason = "AssertionError: 2 != 5"
        command = "tests/test_pkg.py"
        dotted = "./tests/test_pkg.py"
        other = "tests/test_other.py"
        login = "tests/test_pkg.py -k login"
        dotted_login = "./tests/test_pkg.py -k login"
        signup = "tests/test_pkg.py -k signup"
        patch_args = {
            "path": "policy.py",
            "old": "def limit():\n    return 1\n",
            "new": "def limit():\n    return 2\n",
        }
        sequence = [
            ("run_tests", {"path": command}),
            ("run_tests", {"path": command}),
            ("run_tests", {"path": dotted}),
            ("run_tests", {"path": other}),
            ("run_tests", {"path": login}),
            ("run_tests", {"path": login}),
            ("run_tests", {"path": signup}),
            ("run_tests", {"path": dotted_login}),
            ("apply_patch", patch_args),
            ("run_tests", {"path": command}),
            ("run_tests", {"path": command}),
        ]
        failure = {
            "ok": False,
            "tests": {
                "ok": False,
                "passed": False,
                "skipped": False,
                "summary": reason,
                "stdout": reason,
            },
        }
        dispatched: list[tuple[str, str]] = []
        seen: list[str] = []
        calls = {"n": 0}

        def fake_dispatch(_ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            if tool == "run_tests":
                dispatched.append(("run_tests", str(payload.get("path") or "")))
                return dict(failure)
            if tool == "apply_patch":
                dispatched.append(("apply_patch", str(payload.get("path") or "")))
                path = str(payload.get("path") or "")
                old = str(payload.get("old") or "")
                new = str(payload.get("new") or "")
                if path and new:
                    patched = _ws.apply_patch(path, old, new)
                    if not patched.get("ok"):
                        return {"ok": False, "path": path, "error": patched.get("error")}
                return {"ok": True, "path": path}
            dispatched.append((str(tool), ""))
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            seen.append(str(messages[-1].get("content") if messages else ""))
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                tool, payload = sequence[index]
                return json.dumps({"tool": tool, "args": payload})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-dot-tests-"))
        try:
            (root / "policy.py").write_text("def limit():\n    return 1\n", encoding="utf-8")
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_pkg.py").write_text("def test_limit():\n    assert 2 == 5\n", encoding="utf-8")
            (tests / "test_other.py").write_text("def test_other():\n    assert 1 == 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": reason},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=16,
                )
            patch_at = next(i for i, row in enumerate(dispatched) if row[0] == "apply_patch")
            before = [row for row in dispatched[:patch_at] if row == ("run_tests", command)]
            after = [row for row in dispatched[patch_at + 1 :] if row == ("run_tests", command)]
            dot_runs = [row for row in dispatched if row == ("run_tests", dotted)]
            others = [row for row in dispatched if row == ("run_tests", other)]
            login_runs = [row for row in dispatched if row == ("run_tests", login)]
            signup_runs = [row for row in dispatched if row == ("run_tests", signup)]
            dot_login = [row for row in dispatched if row == ("run_tests", dotted_login)]
            self.assertEqual(len(dot_runs), 0, dispatched)
            self.assertEqual(len(dot_login), 0, dispatched)
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(len(before), 2, dispatched)
            self.assertEqual(len(after), 2, dispatched)
            self.assertEqual(len(others), 1, dispatched)
            self.assertEqual(len(login_runs), 2, dispatched)
            self.assertEqual(len(signup_runs), 1, dispatched)
            self.assertGreaterEqual(len(seen), 9, seen)
            self.assertIn(reason, seen[3])
            self.assertIn(reason, seen[8])
            clipped = _clip_swe_minimum_tool(seen[3], 21)
            self.assertIn(reason, clipped)
            self.assertLessEqual(estimate_tokens(clipped), 21)
            command_key = _run_tests_command_key({"path": command})
            login_key = _run_tests_command_key({"path": login})
            self.assertEqual(_run_tests_command_key({"path": dotted}), command_key)
            self.assertEqual(_run_tests_command_key({"path": dotted_login}), login_key)
            self.assertNotEqual(_run_tests_command_key({"path": signup}), login_key)
            self.assertNotEqual(_run_tests_command_key({"path": other}), command_key)
            self.assertNotEqual(
                _run_tests_command_key({"path": "tests/test_pkg.py -k Login"}),
                login_key,
            )
            self.assertEqual(
                _run_tests_command_key({"path": "tests/../tests/test_pkg.py -k login"}),
                login_key,
            )
            folded = os.path.normcase("Tests/test_pkg.py") == os.path.normcase("tests/test_pkg.py")
            if folded:
                self.assertEqual(_run_tests_command_key({"path": "Tests/test_pkg.py"}), command_key)
            else:
                self.assertNotEqual(_run_tests_command_key({"path": "Tests/test_pkg.py"}), command_key)
            # Substantive apply_patch lands so the failed-command count clears.
            self.assertEqual((root / "policy.py").read_text(encoding="utf-8"), "def limit():\n    return 2\n")
            self.assertFalse(tool.get("verified"), tool)
            self.assertTrue(tool.get("critic_passed"), tool)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_identical_failed_run_file_stops_before_the_third_dispatch(self):
        """The same failed run_file path runs twice. The third does not.

        No write sits between the second failure and that third request.
        A different path still reaches the tool. A substantive apply_patch
        makes the same path run again, and the second failure after that
        write still runs. The third call after that write does not.
        apply_patch still reaches the tool. The run is not verified.
        """
        from agents.swe_loop import _MAX_STEPS

        reason = "NameError: name 'limit' is not defined"
        path = "policy.py"
        other = "other.py"
        patch_args = {
            "path": "policy.py",
            "old": "def limit():\n    return 1\n",
            "new": "def limit():\n    return 2\n",
        }
        sequence = [
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
            ("run_file", {"path": other}),
            ("apply_patch", patch_args),
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
        ]
        failure = {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": reason,
            "error": reason,
            "path": path,
        }
        dispatched: list[tuple[str, str]] = []
        seen: list[str] = []
        calls = {"n": 0}

        def fake_dispatch(_ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            if tool == "run_file":
                dispatched.append(("run_file", str(payload.get("path") or "")))
                return dict(failure, path=str(payload.get("path") or ""))
            if tool == "apply_patch":
                dispatched.append(("apply_patch", str(payload.get("path") or "")))
                return {"ok": True, "path": str(payload.get("path") or "")}
            dispatched.append((str(tool), ""))
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            seen.append(str(messages[-1].get("content") if messages else ""))
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                tool, payload = sequence[index]
                return json.dumps({"tool": tool, "args": payload})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-repeat-file-"))
        try:
            (root / "policy.py").write_text("def limit():\n    return 1\n", encoding="utf-8")
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": reason},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=12,
                )
            patch_at = next(i for i, row in enumerate(dispatched) if row[0] == "apply_patch")
            before = [row for row in dispatched[:patch_at] if row == ("run_file", path)]
            after = [row for row in dispatched[patch_at + 1 :] if row == ("run_file", path)]
            others = [row for row in dispatched if row == ("run_file", other)]
            patches = [row for row in dispatched if row[0] == "apply_patch"]
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(len(patches), 1, dispatched)
            self.assertEqual(len(before), 2, dispatched)
            self.assertEqual(len(others), 1, dispatched)
            self.assertEqual(len(after), 2, dispatched)
            self.assertGreaterEqual(len(seen), 4, seen)
            self.assertIn(reason, seen[3])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual((root / "policy.py").read_text(encoding="utf-8"), "def limit():\n    return 1\n")
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_comment_only_patch_that_changes_bytes_reruns_the_same_file(self):
        """A comment-only patch that changes file bytes clears the run_file count.

        Two failures of policy.py, then apply_patch adds a comment. The overlay
        bytes change, so the same path is dispatched again. The run is not verified.
        """
        from agents.swe_loop import _MAX_STEPS

        reason = "NameError: name 'limit' is not defined"
        path = "policy.py"
        old = "def limit():\n    return 1\n"
        new = "def limit():\n    return 1  # note\n"
        sequence = [
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
            ("apply_patch", {"path": path, "old": old, "new": new}),
            ("run_file", {"path": path}),
        ]
        failure = {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": reason,
            "error": reason,
            "path": path,
        }
        dispatched: list[tuple[str, str]] = []
        captured: dict[str, bytes] = {}
        calls = {"n": 0}

        def fake_dispatch(ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            if tool == "run_file":
                dispatched.append(("run_file", str(payload.get("path") or "")))
                return dict(failure, path=str(payload.get("path") or ""))
            if tool == "apply_patch":
                rel = str(payload.get("path") or "")
                captured["before"] = ws.raw_text(rel).encode("utf-8")
                result = ws.apply_patch(rel, str(payload.get("old") or ""), str(payload.get("new") or ""))
                captured["after"] = ws.raw_text(rel).encode("utf-8")
                dispatched.append(("apply_patch", rel))
                return result
            dispatched.append((str(tool), ""))
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                tool, payload = sequence[index]
                return json.dumps({"tool": tool, "args": payload})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-comment-bytes-"))
        try:
            (root / "policy.py").write_text(old, encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": reason},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=12,
                )
            patch_at = next(i for i, row in enumerate(dispatched) if row[0] == "apply_patch")
            before = [row for row in dispatched[:patch_at] if row == ("run_file", path)]
            after = [row for row in dispatched[patch_at + 1 :] if row == ("run_file", path)]
            self.assertEqual(_MAX_STEPS, 36)
            self.assertNotEqual(captured["before"], captured["after"])
            self.assertIn(b"# note", captured["after"])
            self.assertIn("# note", (root / "policy.py").read_text(encoding="utf-8"))
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(len(before), 2, dispatched)
            self.assertEqual(len(after), 1, dispatched)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_dot_slash_run_file_is_the_same_file(self):
        """`./policy.py` is the same file as `policy.py`.

        Two failures of the exact path still run. The next `./policy.py`,
        with no write, does not. `other.py` still runs. A patch that leaves
        the bytes unchanged does not clear that count, so `./policy.py` stays
        refused. A later patch that changes the bytes lets `./policy.py` run.
        The run is not verified.
        """
        from agents.swe_loop import _MAX_STEPS

        reason = "NameError: name 'limit' is not defined"
        path = "policy.py"
        dotted = "./policy.py"
        other = "other.py"
        old = "def limit():\n    return 1\n"
        same_new = "def limit():\n    return 1  # keep\n"
        change_new = "def limit():\n    return 1  # note\n"
        sequence = [
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
            ("run_file", {"path": dotted}),
            ("run_file", {"path": other}),
            ("apply_patch", {"path": path, "old": old, "new": same_new}),
            ("run_file", {"path": dotted}),
            ("apply_patch", {"path": path, "old": old, "new": change_new}),
            ("run_file", {"path": dotted}),
        ]
        failure = {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": reason,
            "error": reason,
            "path": path,
        }
        dispatched: list[tuple[str, str]] = []
        captured: dict[str, bytes] = {}
        calls = {"n": 0}

        def fake_dispatch(ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            if tool == "run_file":
                rel = str(payload.get("path") or "")
                dispatched.append(("run_file", rel))
                return dict(failure, path=rel)
            if tool == "apply_patch":
                rel = str(payload.get("path") or "")
                new = str(payload.get("new") or "")
                before = ws.raw_text(rel).encode("utf-8")
                if new == change_new:
                    result = ws.apply_patch(rel, str(payload.get("old") or ""), new)
                    captured["change_before"] = before
                    captured["change_after"] = ws.raw_text(rel).encode("utf-8")
                else:
                    captured["same_before"] = before
                    captured["same_after"] = ws.raw_text(rel).encode("utf-8")
                    result = {"ok": True, "path": rel}
                dispatched.append(("apply_patch", rel))
                return result
            dispatched.append((str(tool), ""))
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                tool, payload = sequence[index]
                return json.dumps({"tool": tool, "args": payload})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-dot-file-"))
        try:
            (root / "policy.py").write_text(old, encoding="utf-8")
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": reason},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=16,
                )
            patches = [i for i, row in enumerate(dispatched) if row[0] == "apply_patch"]
            same_at, change_at = patches[0], patches[1]
            before = dispatched[:same_at]
            between = dispatched[same_at + 1 : change_at]
            after = dispatched[change_at + 1 :]
            plain = [row for row in before if row == ("run_file", path)]
            dot_before = [row for row in before if row == ("run_file", dotted)]
            dot_same = [row for row in between if row == ("run_file", dotted)]
            dot_after = [row for row in after if row == ("run_file", dotted)]
            others = [row for row in dispatched if row == ("run_file", other)]
            self.assertEqual(len(dot_before), 0, dispatched)
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(captured["same_before"], captured["same_after"])
            self.assertNotEqual(captured["change_before"], captured["change_after"])
            self.assertIn(b"# note", captured["change_after"])
            self.assertEqual(len(plain), 2, dispatched)
            self.assertEqual(len(others), 1, dispatched)
            self.assertEqual(len(dot_same), 0, dispatched)
            self.assertEqual(len(dot_after), 1, dispatched)
            self.assertIn("# note", (root / "policy.py").read_text(encoding="utf-8"))
            self.assertFalse(tool.get("verified"), tool)
            self.assertTrue(tool.get("critic_passed"), tool)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_subdir_parent_run_file_is_the_same_file(self):
        """`subdir/../policy.py` is the same file as `policy.py`.

        Two failures of the exact path still run. The next `subdir/../policy.py`,
        with no write, does not. `other.py` still runs. `subdir/../other.py`
        is that other file's second failure, so it runs, and a third `other.py`
        does not. A patch that leaves the bytes unchanged does not clear the
        policy count. A later patch that changes the bytes lets
        `subdir/../policy.py` run. The run is not verified.
        """
        from agents.swe_loop import _MAX_STEPS

        reason = "NameError: name 'limit' is not defined"
        path = "policy.py"
        parent = "subdir/../policy.py"
        other = "other.py"
        parent_other = "subdir/../other.py"
        old = "def limit():\n    return 1\n"
        same_new = "def limit():\n    return 1  # keep\n"
        change_new = "def limit():\n    return 1  # note\n"
        sequence = [
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
            ("run_file", {"path": parent}),
            ("run_file", {"path": other}),
            ("run_file", {"path": parent_other}),
            ("run_file", {"path": other}),
            ("apply_patch", {"path": path, "old": old, "new": same_new}),
            ("run_file", {"path": parent}),
            ("apply_patch", {"path": path, "old": old, "new": change_new}),
            ("run_file", {"path": parent}),
        ]
        failure = {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": reason,
            "error": reason,
            "path": path,
        }
        dispatched: list[tuple[str, str]] = []
        captured: dict[str, bytes] = {}
        calls = {"n": 0}

        def fake_dispatch(ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            if tool == "run_file":
                rel = str(payload.get("path") or "")
                dispatched.append(("run_file", rel))
                return dict(failure, path=rel)
            if tool == "apply_patch":
                rel = str(payload.get("path") or "")
                new = str(payload.get("new") or "")
                before = ws.raw_text(rel).encode("utf-8")
                if new == change_new:
                    result = ws.apply_patch(rel, str(payload.get("old") or ""), new)
                    captured["change_before"] = before
                    captured["change_after"] = ws.raw_text(rel).encode("utf-8")
                else:
                    captured["same_before"] = before
                    captured["same_after"] = ws.raw_text(rel).encode("utf-8")
                    result = {"ok": True, "path": rel}
                dispatched.append(("apply_patch", rel))
                return result
            dispatched.append((str(tool), ""))
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                tool, payload = sequence[index]
                return json.dumps({"tool": tool, "args": payload})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-parent-file-"))
        try:
            (root / "policy.py").write_text(old, encoding="utf-8")
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": reason},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=16,
                )
            patches = [i for i, row in enumerate(dispatched) if row[0] == "apply_patch"]
            same_at, change_at = patches[0], patches[1]
            before = dispatched[:same_at]
            between = dispatched[same_at + 1 : change_at]
            after = dispatched[change_at + 1 :]
            plain = [row for row in before if row == ("run_file", path)]
            parent_before = [row for row in before if row == ("run_file", parent)]
            parent_same = [row for row in between if row == ("run_file", parent)]
            parent_after = [row for row in after if row == ("run_file", parent)]
            others = [row for row in before if row == ("run_file", other)]
            parent_others = [row for row in before if row == ("run_file", parent_other)]
            self.assertEqual(len(parent_before), 0, dispatched)
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(captured["same_before"], captured["same_after"])
            self.assertEqual(len(captured["same_before"]), 26)
            self.assertNotEqual(captured["change_before"], captured["change_after"])
            self.assertEqual(len(captured["change_before"]), 26)
            self.assertEqual(len(captured["change_after"]), 34)
            self.assertIn(b"# note", captured["change_after"])
            self.assertEqual(len(plain), 2, dispatched)
            self.assertEqual(len(others), 1, dispatched)
            self.assertEqual(len(parent_others), 1, dispatched)
            self.assertEqual(len(parent_same), 0, dispatched)
            self.assertEqual(len(parent_after), 1, dispatched)
            self.assertIn("# note", (root / "policy.py").read_text(encoding="utf-8"))
            self.assertFalse(tool.get("verified"), tool)
            self.assertTrue(tool.get("critic_passed"), tool)
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

    def test_policy_case_run_file_is_the_same_file_on_windows(self):
        """On Windows `Policy.py` is the same file as `policy.py`.

        Two failures of the exact path still run. The next `Policy.py`, with
        no write, does not. `other.py` still runs. `Other.py` is that file's
        second failure, so it runs, and a third `other.py` does not. A patch
        that leaves the bytes unchanged does not clear the count. A later
        patch that changes the bytes lets `Policy.py` run. A POSIX run keeps
        `Policy.py` as its own key. The run is not verified.
        """
        import os

        from agents.swe_loop import _MAX_STEPS, _run_file_path_key

        reason = "NameError: name 'limit' is not defined"
        path = "policy.py"
        cased = "Policy.py"
        other = "other.py"
        other_cased = "Other.py"
        old = "def limit():\n    return 1\n"
        same_new = "def limit():\n    return 1  # keep\n"
        change_new = "def limit():\n    return 1  # note\n"
        folded = os.path.normcase(cased) == os.path.normcase(path)
        sequence = [
            ("run_file", {"path": path}),
            ("run_file", {"path": path}),
            ("run_file", {"path": cased}),
            ("run_file", {"path": other}),
            ("run_file", {"path": other_cased}),
            ("run_file", {"path": other}),
            ("apply_patch", {"path": path, "old": old, "new": same_new}),
            ("run_file", {"path": cased}),
            ("apply_patch", {"path": path, "old": old, "new": change_new}),
            ("run_file", {"path": cased}),
        ]
        failure = {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": reason,
            "error": reason,
            "path": path,
        }
        dispatched: list[tuple[str, str]] = []
        captured: dict[str, bytes] = {}
        calls = {"n": 0}

        def fake_dispatch(ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            if tool == "run_file":
                rel = str(payload.get("path") or "")
                dispatched.append(("run_file", rel))
                return dict(failure, path=rel)
            if tool == "apply_patch":
                rel = str(payload.get("path") or "")
                new = str(payload.get("new") or "")
                before = ws.raw_text(rel).encode("utf-8")
                if new == change_new:
                    result = ws.apply_patch(rel, str(payload.get("old") or ""), new)
                    captured["change_before"] = before
                    captured["change_after"] = ws.raw_text(rel).encode("utf-8")
                else:
                    captured["same_before"] = before
                    captured["same_after"] = ws.raw_text(rel).encode("utf-8")
                    result = {"ok": True, "path": rel}
                dispatched.append(("apply_patch", rel))
                return result
            dispatched.append((str(tool), ""))
            return {"ok": True, "summary": "ok"}

        def fake_llm(*args, **_kwargs):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            index = calls["n"]
            calls["n"] += 1
            if index < len(sequence):
                tool, payload = sequence[index]
                return json.dumps({"tool": tool, "args": payload})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-policy-case-"))
        try:
            (root / "policy.py").write_text(old, encoding="utf-8")
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": []},
                    ),
                    patch(
                        "agents.swe_loop.run_python_tests",
                        return_value={"passed": False, "summary": reason},
                    ),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=16,
                )
            patches = [i for i, row in enumerate(dispatched) if row[0] == "apply_patch"]
            same_at, change_at = patches[0], patches[1]
            before = dispatched[:same_at]
            between = dispatched[same_at + 1 : change_at]
            after = dispatched[change_at + 1 :]
            plain = [row for row in before if row == ("run_file", path)]
            case_before = [row for row in before if row == ("run_file", cased)]
            case_same = [row for row in between if row == ("run_file", cased)]
            case_after = [row for row in after if row == ("run_file", cased)]
            others = [row for row in before if row == ("run_file", other)]
            other_rows = [row for row in before if row == ("run_file", other_cased)]
            self.assertEqual(len(case_before), 0 if folded else 1, dispatched)
            self.assertEqual(_MAX_STEPS, 36)
            self.assertEqual(captured["same_before"], captured["same_after"])
            self.assertEqual(len(captured["same_before"]), 26)
            self.assertNotEqual(captured["change_before"], captured["change_after"])
            self.assertEqual(len(captured["change_before"]), 26)
            self.assertEqual(len(captured["change_after"]), 34)
            self.assertIn(b"# note", captured["change_after"])
            self.assertEqual(len(plain), 2, dispatched)
            self.assertEqual(len(others), 1 if folded else 2, dispatched)
            self.assertEqual(len(other_rows), 1, dispatched)
            self.assertEqual(len(case_same), 0 if folded else 1, dispatched)
            self.assertEqual(len(case_after), 1, dispatched)
            self.assertEqual(case_after, [("run_file", cased)])
            self.assertEqual(_run_file_path_key({"path": "./policy.py"}), "policy.py")
            self.assertEqual(_run_file_path_key({"path": ".\\policy.py"}), "policy.py")
            self.assertEqual(_run_file_path_key({"path": "subdir/../policy.py"}), "policy.py")
            self.assertEqual(_run_file_path_key({"path": "subdir/../other.py"}), "other.py")
            self.assertEqual(_run_file_path_key({"path": "./"}), "./")
            self.assertEqual(_run_file_path_key({"path": "../policy.py"}), "../policy.py")
            self.assertEqual(
                _run_file_path_key({"path": cased}),
                "policy.py" if folded else cased,
            )
            self.assertEqual(
                _run_file_path_key({"path": other_cased}),
                "other.py" if folded else other_cased,
            )
            self.assertNotEqual(
                _run_file_path_key({"path": cased}),
                _run_file_path_key({"path": other}),
            )
            self.assertIn("# note", (root / "policy.py").read_text(encoding="utf-8"))
            self.assertFalse(tool.get("verified"), tool)
            self.assertTrue(tool.get("critic_passed"), tool)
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
                stack.enter_context(patch("agents.execution_policy.get_run_mode", return_value="agent"))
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
                    # F11 soft-apply override so critic-retry signaling can land
                    # the overlay (product default still holds without this).
                    stack.enter_context(
                        patch("agents.swe_loop.critic_soft_apply_allowed", return_value=True)
                    )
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

    def test_repair_requests_the_same_failed_apply_patch_once(self):
        """After two identical failures, a repair handles that payload once.

        The critic follow-up does not ask for it again. A different body in
        that repair reply still reaches the tool. The red-suite repair already
        asks once. The main loop still dispatches the identical payload twice.
        The refusal stays the stored patch error. A critic failure does not
        set verified.
        """
        from agents.swe_loop import _MAX_STEPS
        from agents.swe_loop import _refused_apply_patch_error as real_refuse

        reason = "patch failed: policy.py context mismatch"
        old = "def limit():\n    return 1\n"
        new = "def limit():\n    return 2\n"
        other_new = "def limit():\n    return 9\n"
        identical = {"path": "policy.py", "old": old, "new": new}
        different = {"path": "policy.py", "old": old, "new": other_new}
        gate = {
            "path": "gate.py",
            "old": "def gate():\n    return 1\n",
            "new": "def gate():\n    return 2\n",
        }

        def run_case(tests_result: dict) -> dict:
            phase = {"name": "main"}
            dispatched: list[tuple[str, str, str]] = []
            refusals: list[str] = []
            asks: list[list[str]] = []
            calls = {"main": 0, "repair": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                row = (str(tool), str(payload.get("path") or ""), str(payload.get("new") or ""))
                dispatched.append((phase["name"],) + row)
                if tool == "apply_patch" and row[1] == "gate.py":
                    ws.write("gate.py", gate["new"])
                    return {"ok": True, "path": "gate.py", "replacements": 1}
                if tool == "apply_patch":
                    return {"ok": False, "error": reason}
                return {"ok": True, "summary": "ok"}

            def wrapped_refuse(args, failures):
                out = real_refuse(args, failures)
                if out and phase["name"] != "main":
                    refusals.append(str(out))
                return out

            def repair_raw(index: int) -> str:
                same = json.dumps({"tool": "apply_patch", "args": identical})
                if index == 0:
                    return same + "\n" + json.dumps({"tool": "apply_patch", "args": different})
                return same

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                messages = args[3] if len(args) > 3 else []
                last = str(messages[-1].get("content") if messages else "")
                if "strict code critic" in system:
                    return '{"score": 0.2, "passed": false, "issues": ["suite"], "retry_instructions": "fix"}'
                repair = False
                if "The test suite failed" in last or "apply_patch the code so this suite can pass" in last:
                    phase["name"] = "suite-recovery"
                    repair = True
                elif "The critic rejected the edit" in system or "Critic rejected this result" in last:
                    phase["name"] = "critic-follow"
                    repair = True
                if repair:
                    index = calls["repair"]
                    calls["repair"] += 1
                    raw = repair_raw(index)
                    bodies = []
                    for line in raw.splitlines():
                        item = json.loads(line)
                        bodies.append(str(item["args"].get("new") or ""))
                    asks.append(bodies)
                    return raw
                index = calls["main"]
                calls["main"] += 1
                sequence = [gate, identical, identical]
                if index < len(sequence):
                    return json.dumps({"tool": "apply_patch", "args": sequence[index]})
                return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

            root = Path(tempfile.mkdtemp(prefix="prom-repair-ask-"))
            try:
                (root / "policy.py").write_text(old, encoding="utf-8")
                (root / "gate.py").write_text(gate["old"], encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop._refused_apply_patch_error", side_effect=wrapped_refuse),
                        patch("agents.swe_loop.run_python_tests", return_value=tests_result),
                        patch(
                            "agents.swe_loop.critic_evaluate",
                            return_value={"passed": False, "score": 0.2, "issues": ["suite"]},
                        ),
                        patch("agents.run_control.record_checkpoint", return_value=None),
                    )
                    _reply, tool = run_swe_loop(
                        "update policy.py",
                        str(root),
                        api_key="test",
                        apply_writes=True,
                        max_steps=3,
                    )
                identical_payloads = sum(1 for ask in asks for body in ask if body == new)
                return {
                    "asks": calls["repair"],
                    "identical_payloads": identical_payloads,
                    "identical_main": sum(
                        1
                        for item in dispatched
                        if item[0] == "main" and item[1] == "apply_patch" and item[3] == new
                    ),
                    "identical_repair": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "apply_patch" and item[3] == new
                    ),
                    "different_repair": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "apply_patch" and item[3] == other_new
                    ),
                    "refusals": list(refusals),
                    "verified": bool(tool.get("verified")),
                    "policy": (root / "policy.py").read_text(encoding="utf-8"),
                    "ask_bodies": asks,
                }
            finally:
                import shutil

                shutil.rmtree(root, ignore_errors=True)

        red = {
            "passed": False,
            "skipped": False,
            "summary": "FAIL: test_limit\nAssertionError: 2 != 5",
        }
        collection = {"passed": False, "skipped": False, "summary": "ERROR: collection failed"}
        suite = run_case(red)
        critic = run_case(collection)
        expected = {
            "asks": 1,
            "identical_payloads": 1,
            "identical_main": 2,
            "identical_repair": 0,
            "different_repair": 1,
            "refusals": [reason],
            "verified": False,
            "policy": old,
        }
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual({key: suite[key] for key in expected}, expected, suite["ask_bodies"])
        self.assertEqual({key: critic[key] for key in expected}, expected, critic["ask_bodies"])

    def test_critic_follow_up_dispatches_a_later_different_patch_body(self):
        """A later critic reply can carry a different patch body.

        The follow-up refuses the payload that already failed twice, once.
        That refusal does not end the follow-up before a different body in
        the next reply runs. A further reply of the same payload is not
        requested. The main loop still dispatches the identical payload
        twice. The refusal stays the stored patch error. A critic failure
        does not set verified.
        """
        from agents.swe_loop import _MAX_STEPS
        from agents.swe_loop import _refused_apply_patch_error as real_refuse

        reason = "patch failed: policy.py context mismatch"
        old = "def limit():\n    return 1\n"
        new = "def limit():\n    return 2\n"
        other_new = "def limit():\n    return 9\n"
        identical = {"path": "policy.py", "old": old, "new": new}
        different = {"path": "policy.py", "old": old, "new": other_new}
        gate = {
            "path": "gate.py",
            "old": "def gate():\n    return 1\n",
            "new": "def gate():\n    return 2\n",
        }
        phase = {"name": "main"}
        dispatched: list[tuple[str, str, str, str]] = []
        refusals: list[str] = []
        asks: list[list[str]] = []
        calls = {"main": 0, "repair": 0}

        def fake_dispatch(ws, tool, args, **_kwargs):
            payload = args if isinstance(args, dict) else {}
            row = (str(tool), str(payload.get("path") or ""), str(payload.get("new") or ""))
            dispatched.append((phase["name"],) + row)
            if tool == "apply_patch" and row[1] == "gate.py":
                ws.write("gate.py", gate["new"])
                return {"ok": True, "path": "gate.py", "replacements": 1}
            if tool == "apply_patch":
                return {"ok": False, "error": reason}
            return {"ok": True, "summary": "ok"}

        def wrapped_refuse(args, failures):
            out = real_refuse(args, failures)
            if out and phase["name"] != "main":
                refusals.append(str(out))
            return out

        def repair_raw(index: int) -> str:
            if index == 0:
                body = identical
            elif index == 1:
                body = different
            else:
                body = identical
            return json.dumps({"tool": "apply_patch", "args": body})

        def fake_llm(*args, **_kwargs):
            system = str(args[2] if len(args) > 2 else "")
            messages = args[3] if len(args) > 3 else []
            last = str(messages[-1].get("content") if messages else "")
            if "strict code critic" in system:
                return '{"score": 0.2, "passed": false, "issues": ["suite"], "retry_instructions": "fix"}'
            if "The critic rejected the edit" in system or "Critic rejected this result" in last:
                phase["name"] = "critic-follow"
                index = calls["repair"]
                calls["repair"] += 1
                raw = repair_raw(index)
                item = json.loads(raw)
                asks.append([str(item["args"].get("new") or "")])
                return raw
            index = calls["main"]
            calls["main"] += 1
            sequence = [gate, identical, identical]
            if index < len(sequence):
                return json.dumps({"tool": "apply_patch", "args": sequence[index]})
            return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

        root = Path(tempfile.mkdtemp(prefix="prom-later-body-"))
        try:
            (root / "policy.py").write_text(old, encoding="utf-8")
            (root / "gate.py").write_text(gate["old"], encoding="utf-8")
            collection = {"passed": False, "skipped": False, "summary": "ERROR: collection failed"}
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                self._enter(
                    stack,
                    patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                    patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                    patch("agents.swe_loop._refused_apply_patch_error", side_effect=wrapped_refuse),
                    patch("agents.swe_loop.run_python_tests", return_value=collection),
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": False, "score": 0.2, "issues": ["suite"]},
                    ),
                    patch("agents.run_control.record_checkpoint", return_value=None),
                )
                _reply, tool = run_swe_loop(
                    "update policy.py",
                    str(root),
                    api_key="test",
                    apply_writes=True,
                    max_steps=3,
                )
            identical_payloads = sum(1 for ask in asks for body in ask if body == new)
            result = {
                "asks": calls["repair"],
                "identical_payloads": identical_payloads,
                "identical_main": sum(
                    1
                    for item in dispatched
                    if item[0] == "main" and item[1] == "apply_patch" and item[3] == new
                ),
                "identical_repair": sum(
                    1
                    for item in dispatched
                    if item[0] != "main" and item[1] == "apply_patch" and item[3] == new
                ),
                "different_repair": sum(
                    1
                    for item in dispatched
                    if item[0] != "main" and item[1] == "apply_patch" and item[3] == other_new
                ),
                "refusals": list(refusals),
                "verified": bool(tool.get("verified")),
                "critic_passed": tool.get("critic_passed"),
                "policy": (root / "policy.py").read_text(encoding="utf-8"),
                "ask_bodies": asks,
            }
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)

        expected = {
            "asks": 2,
            "identical_payloads": 1,
            "identical_main": 2,
            "identical_repair": 0,
            "different_repair": 1,
            "refusals": [reason],
            "verified": False,
            "critic_passed": False,
            "policy": old,
        }
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual({key: result[key] for key in expected}, expected, result["ask_bodies"])
        self.assertEqual(result["ask_bodies"], [[new], [other_new]])

    def test_critic_follow_up_dispatches_a_later_different_test_command(self):
        """A later critic reply can carry a different run_tests command.

        The follow-up refuses the command that already failed twice, once.
        That refusal does not end the follow-up before a different command
        in the next reply runs. A further reply of the same command is not
        requested. A reply that is only that command again stops on the
        second request. The same reply can still dispatch the other command
        once. The main loop still dispatches the identical command twice.
        The refusal stays AssertionError: 2 != 5. A critic failure does not
        set verified.
        """
        from agents.swe_loop import _MAX_STEPS
        from agents.swe_loop import _refused_run_tests_error as real_refuse

        reason = "AssertionError: 2 != 5"
        command = "tests/test_pkg.py"
        other = "tests/test_other.py"
        gate = {
            "path": "gate.py",
            "old": "def gate():\n    return 1\n",
            "new": "def gate():\n    return 2\n",
        }
        failure = {
            "ok": False,
            "tests": {
                "ok": False,
                "passed": False,
                "skipped": False,
                "summary": reason,
                "stdout": reason,
            },
        }

        def run_case(kind: str) -> dict:
            phase = {"name": "main"}
            dispatched: list[tuple[str, str, str]] = []
            refusals: list[str] = []
            asks: list[list[str]] = []
            calls = {"main": 0, "repair": 0}

            def repair_raw(index: int) -> str:
                same = json.dumps({"tool": "run_tests", "args": {"path": command}})
                different = json.dumps({"tool": "run_tests", "args": {"path": other}})
                if kind == "later":
                    if index == 0:
                        return same
                    if index == 1:
                        return different
                    return same
                if kind == "every":
                    return same
                if index == 0:
                    return same + "\n" + different
                return same

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                row = (str(tool), str(payload.get("path") or ""))
                dispatched.append((phase["name"],) + row)
                if tool == "apply_patch" and row[1] == "gate.py":
                    ws.write("gate.py", gate["new"])
                    return {"ok": True, "path": "gate.py", "replacements": 1}
                if tool == "run_tests":
                    return dict(failure)
                return {"ok": True, "summary": "ok"}

            def wrapped_refuse(args, failures):
                out = real_refuse(args, failures)
                if out and phase["name"] != "main":
                    refusals.append(str(out))
                return out

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                messages = args[3] if len(args) > 3 else []
                last = str(messages[-1].get("content") if messages else "")
                if "strict code critic" in system:
                    return '{"score": 0.2, "passed": false, "issues": ["suite"], "retry_instructions": "fix"}'
                if "The critic rejected the edit" in system or "Critic rejected this result" in last:
                    phase["name"] = "critic-follow"
                    index = calls["repair"]
                    calls["repair"] += 1
                    raw = repair_raw(index)
                    bodies = []
                    for line in raw.splitlines():
                        item = json.loads(line)
                        bodies.append(str(item["args"].get("path") or ""))
                    asks.append(bodies)
                    return raw
                index = calls["main"]
                calls["main"] += 1
                sequence = [
                    ("apply_patch", gate),
                    ("run_tests", {"path": command}),
                    ("run_tests", {"path": command}),
                ]
                if index < len(sequence):
                    tool_name, payload = sequence[index]
                    return json.dumps({"tool": tool_name, "args": payload})
                return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

            root = Path(tempfile.mkdtemp(prefix="prom-later-tests-"))
            try:
                (root / "policy.py").write_text("def limit():\n    return 1\n", encoding="utf-8")
                (root / "gate.py").write_text(gate["old"], encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_limit():\n    assert 2 == 5\n", encoding="utf-8")
                (tests / "test_other.py").write_text("def test_other():\n    assert 1 == 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop._refused_run_tests_error", side_effect=wrapped_refuse),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            return_value={"passed": False, "skipped": False, "summary": "ERROR: collection failed"},
                        ),
                        patch(
                            "agents.swe_loop.critic_evaluate",
                            return_value={"passed": False, "score": 0.2, "issues": ["suite"]},
                        ),
                        patch("agents.run_control.record_checkpoint", return_value=None),
                    )
                    _reply, tool = run_swe_loop(
                        "update policy.py",
                        str(root),
                        api_key="test",
                        apply_writes=True,
                        max_steps=4,
                    )
                requests = sum(1 for ask in asks for body in ask if body == command)
                return {
                    "asks": calls["repair"],
                    "requests": requests,
                    "main_pkg": sum(
                        1
                        for item in dispatched
                        if item[0] == "main" and item[1] == "run_tests" and item[2] == command
                    ),
                    "follow_pkg": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "run_tests" and item[2] == command
                    ),
                    "follow_other": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "run_tests" and item[2] == other
                    ),
                    "refusals": list(refusals),
                    "verified": bool(tool.get("verified")),
                    "critic_passed": tool.get("critic_passed"),
                    "policy": (root / "policy.py").read_text(encoding="utf-8"),
                    "ask_bodies": asks,
                }
            finally:
                import shutil

                shutil.rmtree(root, ignore_errors=True)

        later = run_case("later")
        every = run_case("every")
        same = run_case("same")
        shared = {
            "main_pkg": 2,
            "follow_pkg": 0,
            "verified": False,
            "critic_passed": False,
            "policy": "def limit():\n    return 1\n",
        }
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(
            {key: later[key] for key in {**shared, "asks": 2, "requests": 1, "follow_other": 1, "refusals": [reason]}},
            {**shared, "asks": 2, "requests": 1, "follow_other": 1, "refusals": [reason]},
            later["ask_bodies"],
        )
        self.assertEqual(later["ask_bodies"], [[command], [other]])
        self.assertEqual(
            {key: every[key] for key in {**shared, "asks": 2, "requests": 2, "follow_other": 0, "refusals": [reason, reason]}},
            {**shared, "asks": 2, "requests": 2, "follow_other": 0, "refusals": [reason, reason]},
            every["ask_bodies"],
        )
        self.assertEqual(every["ask_bodies"], [[command], [command]])
        self.assertEqual(
            {key: same[key] for key in {**shared, "asks": 1, "requests": 1, "follow_other": 1, "refusals": [reason]}},
            {**shared, "asks": 1, "requests": 1, "follow_other": 1, "refusals": [reason]},
            same["ask_bodies"],
        )
        self.assertEqual(same["ask_bodies"], [[command, other]])

    def test_critic_follow_up_dispatches_a_later_different_run_file(self):
        """A later critic reply can carry a different run_file path.

        The follow-up refuses the path that already failed twice, once.
        That refusal does not end the follow-up before a different path
        in the next reply runs. A further reply of the same path is not
        requested. A reply that is only that path again stops on the
        second request. The same reply can still dispatch the other path
        once. The main loop still dispatches the identical path twice.
        The refusal stays NameError: name 'limit' is not defined. A critic
        failure does not set verified.
        """
        from agents.swe_loop import _MAX_STEPS
        from agents.swe_loop import _refused_run_file_error as real_refuse

        reason = "NameError: name 'limit' is not defined"
        path = "policy.py"
        other = "other.py"
        gate = {
            "path": "gate.py",
            "old": "def gate():\n    return 1\n",
            "new": "def gate():\n    return 2\n",
        }
        failure = {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": reason,
            "error": reason,
            "path": path,
        }

        def run_case(kind: str) -> dict:
            phase = {"name": "main"}
            dispatched: list[tuple[str, str, str]] = []
            refusals: list[str] = []
            asks: list[list[str]] = []
            calls = {"main": 0, "repair": 0}

            def repair_raw(index: int) -> str:
                same = json.dumps({"tool": "run_file", "args": {"path": path}})
                different = json.dumps({"tool": "run_file", "args": {"path": other}})
                if kind == "later":
                    if index == 0:
                        return same
                    if index == 1:
                        return different
                    return same
                if kind == "every":
                    return same
                if index == 0:
                    return same + "\n" + different
                return same

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                row = (str(tool), str(payload.get("path") or ""))
                dispatched.append((phase["name"],) + row)
                if tool == "apply_patch" and row[1] == "gate.py":
                    ws.write("gate.py", gate["new"])
                    return {"ok": True, "path": "gate.py", "replacements": 1}
                if tool == "run_file":
                    return dict(failure, path=str(payload.get("path") or ""))
                return {"ok": True, "summary": "ok"}

            def wrapped_refuse(args, failures):
                out = real_refuse(args, failures)
                if out and phase["name"] != "main":
                    refusals.append(str(out))
                return out

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                messages = args[3] if len(args) > 3 else []
                last = str(messages[-1].get("content") if messages else "")
                if "strict code critic" in system:
                    return '{"score": 0.2, "passed": false, "issues": ["suite"], "retry_instructions": "fix"}'
                if "The critic rejected the edit" in system or "Critic rejected this result" in last:
                    phase["name"] = "critic-follow"
                    index = calls["repair"]
                    calls["repair"] += 1
                    raw = repair_raw(index)
                    bodies = []
                    for line in raw.splitlines():
                        item = json.loads(line)
                        bodies.append(str(item["args"].get("path") or ""))
                    asks.append(bodies)
                    return raw
                index = calls["main"]
                calls["main"] += 1
                sequence = [
                    ("apply_patch", gate),
                    ("run_file", {"path": path}),
                    ("run_file", {"path": path}),
                ]
                if index < len(sequence):
                    tool_name, payload = sequence[index]
                    return json.dumps({"tool": tool_name, "args": payload})
                return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

            root = Path(tempfile.mkdtemp(prefix="prom-later-file-"))
            try:
                (root / "policy.py").write_text("def limit():\n    return 1\n", encoding="utf-8")
                (root / "other.py").write_text("x = 1\n", encoding="utf-8")
                (root / "gate.py").write_text(gate["old"], encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop._refused_run_file_error", side_effect=wrapped_refuse),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            return_value={"passed": False, "skipped": False, "summary": "ERROR: collection failed"},
                        ),
                        patch(
                            "agents.swe_loop.critic_evaluate",
                            return_value={"passed": False, "score": 0.2, "issues": ["suite"]},
                        ),
                        patch("agents.run_control.record_checkpoint", return_value=None),
                    )
                    _reply, tool = run_swe_loop(
                        "update policy.py",
                        str(root),
                        api_key="test",
                        apply_writes=True,
                        max_steps=4,
                    )
                requests = sum(1 for ask in asks for body in ask if body == path)
                return {
                    "asks": calls["repair"],
                    "requests": requests,
                    "main_pkg": sum(
                        1
                        for item in dispatched
                        if item[0] == "main" and item[1] == "run_file" and item[2] == path
                    ),
                    "follow_pkg": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "run_file" and item[2] == path
                    ),
                    "follow_other": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "run_file" and item[2] == other
                    ),
                    "refusals": list(refusals),
                    "verified": bool(tool.get("verified")),
                    "critic_passed": tool.get("critic_passed"),
                    "policy": (root / "policy.py").read_text(encoding="utf-8"),
                    "ask_bodies": asks,
                }
            finally:
                import shutil

                shutil.rmtree(root, ignore_errors=True)

        later = run_case("later")
        every = run_case("every")
        same = run_case("same")
        shared = {
            "main_pkg": 2,
            "follow_pkg": 0,
            "verified": False,
            "critic_passed": False,
            "policy": "def limit():\n    return 1\n",
        }
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(
            {key: later[key] for key in {**shared, "asks": 2, "requests": 1, "follow_other": 1, "refusals": [reason]}},
            {**shared, "asks": 2, "requests": 1, "follow_other": 1, "refusals": [reason]},
            later["ask_bodies"],
        )
        self.assertEqual(later["ask_bodies"], [[path], [other]])
        self.assertEqual(
            {key: every[key] for key in {**shared, "asks": 2, "requests": 2, "follow_other": 0, "refusals": [reason, reason]}},
            {**shared, "asks": 2, "requests": 2, "follow_other": 0, "refusals": [reason, reason]},
            every["ask_bodies"],
        )
        self.assertEqual(every["ask_bodies"], [[path], [path]])
        self.assertEqual(
            {key: same[key] for key in {**shared, "asks": 1, "requests": 1, "follow_other": 1, "refusals": [reason]}},
            {**shared, "asks": 1, "requests": 1, "follow_other": 1, "refusals": [reason]},
            same["ask_bodies"],
        )
        self.assertEqual(same["ask_bodies"], [[path, other]])

    def test_red_suite_repair_dispatches_a_later_different_run_file(self):
        """A later red-suite repair reply can carry a different run_file path.

        The repair refuses the path that already failed twice, once. That
        refusal does not end the repair before a different path in the next
        reply runs. A further reply of the same path is not requested. A
        reply that is only that path again stops on the second request. The
        same reply can still dispatch the other path once. The main loop
        still dispatches the identical path twice. The refusal stays
        NameError: name 'limit' is not defined. A critic failure does not
        set verified.
        """
        from agents.swe_loop import _MAX_STEPS
        from agents.swe_loop import _refused_run_file_error as real_refuse

        reason = "NameError: name 'limit' is not defined"
        path = "policy.py"
        other = "other.py"
        gate = {
            "path": "gate.py",
            "old": "def gate():\n    return 1\n",
            "new": "def gate():\n    return 2\n",
        }
        failure = {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": reason,
            "error": reason,
            "path": path,
        }
        red = {
            "passed": False,
            "skipped": False,
            "summary": "FAIL: test_limit\nAssertionError: 2 != 5",
        }

        def run_case(kind: str) -> dict:
            phase = {"name": "main"}
            dispatched: list[tuple[str, str, str]] = []
            refusals: list[str] = []
            asks: list[list[str]] = []
            opened: list[str] = []
            calls = {"main": 0, "repair": 0}

            def repair_raw(index: int) -> str:
                same = json.dumps({"tool": "run_file", "args": {"path": path}})
                different = json.dumps({"tool": "run_file", "args": {"path": other}})
                if kind == "later":
                    if index == 0:
                        return same
                    if index == 1:
                        return different
                    return same
                if kind == "every":
                    return same
                if index == 0:
                    return same + "\n" + different
                return same

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                row = (str(tool), str(payload.get("path") or ""))
                dispatched.append((phase["name"],) + row)
                if tool == "apply_patch" and row[1] == "gate.py":
                    ws.write("gate.py", gate["new"])
                    return {"ok": True, "path": "gate.py", "replacements": 1}
                if tool == "run_file":
                    return dict(failure, path=str(payload.get("path") or ""))
                return {"ok": True, "summary": "ok"}

            def wrapped_refuse(args, failures):
                out = real_refuse(args, failures)
                if out and phase["name"] != "main":
                    refusals.append(str(out))
                return out

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                messages = args[3] if len(args) > 3 else []
                last = str(messages[-1].get("content") if messages else "")
                if "strict code critic" in system:
                    return '{"score": 0.2, "passed": false, "issues": ["suite"], "retry_instructions": "fix"}'
                if (
                    phase["name"] == "suite-recovery"
                    or "The test suite failed" in last
                    or "apply_patch the code so this suite can pass" in last
                ):
                    phase["name"] = "suite-recovery"
                    index = calls["repair"]
                    calls["repair"] += 1
                    raw = repair_raw(index)
                    bodies = []
                    for line in raw.splitlines():
                        item = json.loads(line)
                        bodies.append(str(item["args"].get("path") or ""))
                    asks.append(bodies)
                    if index == 0:
                        opened.append(last)
                    return raw
                index = calls["main"]
                calls["main"] += 1
                sequence = [
                    ("apply_patch", gate),
                    ("run_file", {"path": path}),
                    ("run_file", {"path": path}),
                ]
                if index < len(sequence):
                    tool_name, payload = sequence[index]
                    return json.dumps({"tool": tool_name, "args": payload})
                return json.dumps({"tool": "finish", "args": {"summary": "stopped"}})

            root = Path(tempfile.mkdtemp(prefix="prom-suite-file-"))
            try:
                (root / "policy.py").write_text("def limit():\n    return 1\n", encoding="utf-8")
                (root / "other.py").write_text("x = 1\n", encoding="utf-8")
                (root / "gate.py").write_text(gate["old"], encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop._refused_run_file_error", side_effect=wrapped_refuse),
                        patch("agents.swe_loop.run_python_tests", return_value=red),
                        patch(
                            "agents.swe_loop.critic_evaluate",
                            return_value={"passed": False, "score": 0.2, "issues": ["suite"]},
                        ),
                        patch("agents.run_control.record_checkpoint", return_value=None),
                    )
                    _reply, tool = run_swe_loop(
                        "update policy.py",
                        str(root),
                        api_key="test",
                        apply_writes=True,
                        max_steps=4,
                    )
                requests = sum(1 for ask in asks for body in ask if body == path)
                return {
                    "asks": calls["repair"],
                    "requests": requests,
                    "main_pkg": sum(
                        1
                        for item in dispatched
                        if item[0] == "main" and item[1] == "run_file" and item[2] == path
                    ),
                    "follow_pkg": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "run_file" and item[2] == path
                    ),
                    "follow_other": sum(
                        1
                        for item in dispatched
                        if item[0] != "main" and item[1] == "run_file" and item[2] == other
                    ),
                    "refusals": list(refusals),
                    "verified": bool(tool.get("verified")),
                    "critic_passed": tool.get("critic_passed"),
                    "policy": (root / "policy.py").read_text(encoding="utf-8"),
                    "ask_bodies": asks,
                    "opened_on_suite": bool(opened) and "The test suite failed" in opened[0],
                }
            finally:
                import shutil

                shutil.rmtree(root, ignore_errors=True)

        later = run_case("later")
        every = run_case("every")
        same = run_case("same")
        shared = {
            "main_pkg": 2,
            "follow_pkg": 0,
            "verified": False,
            "critic_passed": False,
            "policy": "def limit():\n    return 1\n",
            "opened_on_suite": True,
        }
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(
            {key: later[key] for key in {**shared, "asks": 2, "requests": 1, "follow_other": 1, "refusals": [reason]}},
            {**shared, "asks": 2, "requests": 1, "follow_other": 1, "refusals": [reason]},
            later["ask_bodies"],
        )
        self.assertEqual(later["ask_bodies"], [[path], [other]])
        self.assertEqual(
            {key: every[key] for key in {**shared, "asks": 2, "requests": 2, "follow_other": 0, "refusals": [reason, reason]}},
            {**shared, "asks": 2, "requests": 2, "follow_other": 0, "refusals": [reason, reason]},
            every["ask_bodies"],
        )
        self.assertEqual(every["ask_bodies"], [[path], [path]])
        self.assertEqual(
            {key: same[key] for key in {**shared, "asks": 1, "requests": 1, "follow_other": 1, "refusals": [reason]}},
            {**shared, "asks": 1, "requests": 1, "follow_other": 1, "refusals": [reason]},
            same["ask_bodies"],
        )
        self.assertEqual(same["ask_bodies"], [[path, other]])

    def test_a_no_test_collection_is_not_a_verified_finish(self):
        """A run that collected no tests does not finish as a success.

        The tool result is ``ok: true`` with ``collected 0 items`` and pytest
        exit 5. ``verified`` stays false and the phase is not ``finished``.
        A true ``passed`` flag with that same text is still not a pass.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS

        self.assertEqual(_MAX_STEPS, 36)
        shapes = (
            {
                "ok": True,
                "returncode": 5,
                "summary": "collected 0 items",
                "stdout": "collected 0 items\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 5,
                "summary": "collected 0 items",
                "stdout": "collected 0 items\n",
            },
        )

        def run_shape(tests_result: dict) -> tuple[str, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-no-tests-"))
            calls = {"n": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    return dict(tests_result)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                if calls["n"] == 2:
                    return json.dumps({"tool": "run_tests", "args": {}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            side_effect=AssertionError("real tests"),
                        ),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool
            finally:
                shutil.rmtree(root, ignore_errors=True)

        for tests_result in shapes:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "failed", payload)
            self.assertEqual(tool.get("verification"), "tests_failed", tool)
            self.assertIn("collected 0 items", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)
            self.assertEqual((json.loads(tool["result"]).get("tests") or {}).get("passed"), tests_result.get("passed"))

    def test_a_unittest_ran_zero_is_not_a_verified_finish(self):
        """Unittest ``Ran 0 tests`` does not finish as a success.

        The tool result is ``ok: true`` with that text and none of the pytest
        empty-run signals. ``verified`` stays false and the phase is not
        ``finished``. A true ``passed`` flag with that same text is still not
        a pass. ``Ran 1 test`` and ``Ran 2 tests`` did run.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        self.assertEqual(_MAX_STEPS, 36)
        self.assertFalse(_no_tests_collected({"ok": True, "passed": True, "summary": "Ran 1 test\nOK"}))
        self.assertFalse(_no_tests_collected({"ok": True, "passed": True, "summary": "Ran 2 tests\nOK"}))
        self.assertTrue(_passed_suite({"passed": True, "summary": "Ran 1 test\nOK"}))
        self.assertTrue(_passed_suite({"passed": True, "summary": "Ran 2 tests\nOK"}))
        shapes = (
            {
                "ok": True,
                "summary": "Ran 0 tests",
                "stdout": "Ran 0 tests\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "Ran 0 tests",
                "stdout": "Ran 0 tests\n",
            },
        )

        def run_shape(tests_result: dict) -> tuple[str, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-ran-zero-"))
            calls = {"n": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    return dict(tests_result)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                if calls["n"] == 2:
                    return json.dumps({"tool": "run_tests", "args": {}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            side_effect=AssertionError("real tests"),
                        ),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool
            finally:
                shutil.rmtree(root, ignore_errors=True)

        for tests_result in shapes:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "failed", payload)
            self.assertEqual(tool.get("verification"), "tests_failed", tool)
            self.assertIn("Ran 0 tests", reply)
            self.assertNotIn("collected 0 items", reply)
            self.assertNotIn("no tests ran", reply.lower())
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)
            self.assertEqual((json.loads(tool["result"]).get("tests") or {}).get("passed"), tests_result.get("passed"))

    def test_a_pytest_zero_passed_summary_is_not_a_verified_finish(self):
        """A pytest summary of ``0 passed`` does not finish as a success.

        The tool result is ``ok: true``, ``passed: true``, returncode 0, and
        ``===== 0 passed in 0.01s =====``. That text has no ``collected 0 items``,
        no ``no tests ran``, no ``Ran 0 tests``, and no exit 5. ``verified``
        stays false and the phase is not ``finished``. The same text with no
        ``passed`` flag is still not a pass. ``1 passed``, ``2 passed``,
        ``10 passed``, and ``Ran 1 test`` did run.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        zero = "===== 0 passed in 0.01s ====="
        self.assertEqual(_MAX_STEPS, 36)
        self.assertNotIn("collected 0 items", zero)
        self.assertNotIn("no tests ran", zero.lower())
        self.assertNotIn("Ran 0 tests", zero)
        for summary in (
            "===== 1 passed in 0.01s =====",
            "===== 2 passed in 0.01s =====",
            "===== 10 passed in 0.01s =====",
            "Ran 1 test\nOK",
            "Ran 2 tests\nOK",
        ):
            row = {"ok": True, "passed": True, "returncode": 0, "summary": summary, "stdout": summary + "\n"}
            self.assertFalse(_no_tests_collected(row), summary)
            self.assertTrue(_passed_suite(row), summary)
        shapes = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": zero,
                "stdout": zero + "\n",
            },
            {
                "ok": True,
                "summary": zero,
                "stdout": zero + "\n",
            },
        )
        kept = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "===== 1 passed in 0.01s =====",
                "stdout": "===== 1 passed in 0.01s =====\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "Ran 1 test",
                "stdout": "Ran 1 test\nOK\n",
            },
        )

        def run_shape(tests_result: dict) -> tuple[str, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-zero-passed-"))
            calls = {"n": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    return dict(tests_result)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                if calls["n"] == 2:
                    return json.dumps({"tool": "run_tests", "args": {}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            side_effect=AssertionError("real tests"),
                        ),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool
            finally:
                shutil.rmtree(root, ignore_errors=True)

        for tests_result in shapes:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "failed", payload)
            self.assertEqual(tool.get("verification"), "tests_failed", tool)
            self.assertIn(zero, reply)
            self.assertNotIn("collected 0 items", reply)
            self.assertNotIn("no tests ran", reply.lower())
            self.assertNotIn("Ran 0 tests", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)
            self.assertNotEqual(tests_result.get("returncode"), 5)
            self.assertEqual((json.loads(tool["result"]).get("tests") or {}).get("passed"), tests_result.get("passed"))

        for tests_result in kept:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(tests_result["summary"], reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)

    def test_a_jest_no_tests_found_is_not_a_verified_finish(self):
        """Jest's summary line ``No tests found`` does not finish as a success.

        The tool result is ``ok: true``, ``passed: true``, returncode 0, and
        the line ``No tests found``. That text has no ``0 passed``, no
        ``Ran 0 tests``, no ``collected 0 items``, no ``no tests ran``, and
        no exit 5. ``verified`` stays false and the phase is not ``finished``.
        The same line with no ``passed`` flag is still not a pass. ``1 passed``
        and ``Ran 1 test`` did run. ``No tests found in the docs`` is a
        different sentence.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        line = "No tests found"
        self.assertEqual(_MAX_STEPS, 36)
        self.assertNotIn("0 passed", line)
        self.assertNotIn("Ran 0 tests", line)
        self.assertNotIn("collected 0 items", line)
        self.assertNotIn("no tests ran", line.lower())
        for summary in (
            "===== 1 passed in 0.01s =====",
            "===== 2 passed in 0.01s =====",
            "===== 10 passed in 0.01s =====",
            "Ran 1 test\nOK",
            "Ran 2 tests\nOK",
            "No tests found in the docs",
        ):
            row = {"ok": True, "passed": True, "returncode": 0, "summary": summary, "stdout": summary + "\n"}
            self.assertFalse(_no_tests_collected(row), summary)
            self.assertTrue(_passed_suite(row), summary)
        shapes = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": line,
                "stdout": line + "\n",
            },
            {
                "ok": True,
                "summary": line,
                "stdout": line + "\n",
            },
        )
        kept = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "===== 1 passed in 0.01s =====",
                "stdout": "===== 1 passed in 0.01s =====\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "Ran 1 test",
                "stdout": "Ran 1 test\nOK\n",
            },
        )

        def run_shape(tests_result: dict) -> tuple[str, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-jest-empty-"))
            calls = {"n": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    return dict(tests_result)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                if calls["n"] == 2:
                    return json.dumps({"tool": "run_tests", "args": {}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            side_effect=AssertionError("real tests"),
                        ),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool
            finally:
                shutil.rmtree(root, ignore_errors=True)

        for tests_result in shapes:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "failed", payload)
            self.assertEqual(tool.get("verification"), "tests_failed", tool)
            self.assertIn(line, reply)
            self.assertNotIn("0 passed", reply)
            self.assertNotIn("collected 0 items", reply)
            self.assertNotIn("no tests ran", reply.lower())
            self.assertNotIn("Ran 0 tests", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)
            self.assertNotEqual(tests_result.get("returncode"), 5)
            self.assertEqual((json.loads(tool["result"]).get("tests") or {}).get("passed"), tests_result.get("passed"))

        for tests_result in kept:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(tests_result["summary"], reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)

    def test_a_mocha_zero_passing_is_not_a_verified_finish(self):
        """Mocha's summary ``0 passing`` does not finish as a success.

        The tool result is ``ok: true``, ``passed: true``, returncode 0, and
        the text ``0 passing``. That text has no ``No tests found``, no
        ``0 passed``, no ``Ran 0 tests``, no ``collected 0 items``, no
        ``no tests ran``, and no exit 5. ``verified`` stays false and the
        phase is not ``finished``. The same text with no ``passed`` flag is
        still not a pass. ``1 passing`` and ``10 passing`` did run. ``1 passed``
        and ``Ran 1 test`` did run.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        line = "0 passing"
        self.assertEqual(_MAX_STEPS, 36)
        self.assertNotIn("No tests found", line)
        self.assertNotIn("0 passed", line)
        self.assertNotIn("Ran 0 tests", line)
        self.assertNotIn("collected 0 items", line)
        self.assertNotIn("no tests ran", line.lower())
        for summary in (
            "1 passing",
            "2 passing",
            "10 passing",
            "20 passing",
            "100 passing",
            "===== 1 passed in 0.01s =====",
            "Ran 1 test\nOK",
            "Ran 2 tests\nOK",
        ):
            row = {"ok": True, "passed": True, "returncode": 0, "summary": summary, "stdout": summary + "\n"}
            self.assertFalse(_no_tests_collected(row), summary)
            self.assertTrue(_passed_suite(row), summary)
        shapes = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": line,
                "stdout": line + "\n",
            },
            {
                "ok": True,
                "summary": line,
                "stdout": line + "\n",
            },
        )
        kept = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "1 passing",
                "stdout": "1 passing\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "10 passing",
                "stdout": "10 passing\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "===== 1 passed in 0.01s =====",
                "stdout": "===== 1 passed in 0.01s =====\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "Ran 1 test",
                "stdout": "Ran 1 test\nOK\n",
            },
        )

        def run_shape(tests_result: dict) -> tuple[str, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-mocha-empty-"))
            calls = {"n": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    return dict(tests_result)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                if calls["n"] == 2:
                    return json.dumps({"tool": "run_tests", "args": {}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            side_effect=AssertionError("real tests"),
                        ),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool
            finally:
                shutil.rmtree(root, ignore_errors=True)

        for tests_result in shapes:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "failed", payload)
            self.assertEqual(tool.get("verification"), "tests_failed", tool)
            self.assertIn(line, reply)
            self.assertNotIn("No tests found", reply)
            self.assertNotIn("0 passed", reply)
            self.assertNotIn("collected 0 items", reply)
            self.assertNotIn("no tests ran", reply.lower())
            self.assertNotIn("Ran 0 tests", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)
            self.assertNotEqual(tests_result.get("returncode"), 5)
            self.assertEqual((json.loads(tool["result"]).get("tests") or {}).get("passed"), tests_result.get("passed"))

        for tests_result in kept:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(tests_result["summary"], reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)

    def test_a_go_no_test_files_is_not_a_verified_finish(self):
        """Go's marker ``[no test files]`` does not finish as a success.

        The tool result is ``ok: true``, ``passed: true``, returncode 0, and
        the text ``?``, a tab, ``pkg``, a tab, ``[no test files]``. That text
        has no ``0 passing``, no ``0 passed``, no ``Ran 0 tests``, no
        ``collected 0 items``, no ``no tests ran``, no ``No tests found``,
        and no exit 5. ``verified`` stays false and the phase is not
        ``finished``. The same text with no ``passed`` flag is still not a
        pass. A Go line ``ok``, a tab, ``pkg``, a tab, ``0.1s`` did run.
        ``1 passing`` and ``Ran 1 test`` did run. A sentence that only says
        "no test files" is not this marker.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        tab = chr(9)
        line = "?" + tab + "pkg" + tab + "[no test files]"
        ok_line = "ok" + tab + "pkg" + tab + "0.1s"
        prose = "There are no test files in the docs"
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(line.count(tab), 2)
        self.assertEqual(ok_line.count(tab), 2)
        self.assertTrue(line.endswith("[no test files]"))
        self.assertNotIn("[no test files]", ok_line)
        self.assertNotIn("[no test files]", prose)
        self.assertIn("no test files", prose)
        for absent in (
            "0 passing",
            "0 passed",
            "Ran 0 tests",
            "collected 0 items",
            "no tests ran",
            "No tests found",
        ):
            self.assertNotIn(absent.lower(), line.lower())
            self.assertNotIn(absent.lower(), ok_line.lower())
            self.assertNotIn(absent.lower(), prose.lower())
        for summary in (
            ok_line,
            "1 passing",
            "10 passing",
            "===== 1 passed in 0.01s =====",
            "Ran 1 test\nOK",
            prose,
        ):
            row = {"ok": True, "passed": True, "returncode": 0, "summary": summary, "stdout": summary + "\n"}
            self.assertFalse(_no_tests_collected(row), summary)
            self.assertTrue(_passed_suite(row), summary)
        shapes = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": line,
                "stdout": line + "\n",
            },
            {
                "ok": True,
                "returncode": 0,
                "summary": line,
                "stdout": line + "\n",
            },
        )
        kept = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": ok_line,
                "stdout": ok_line + "\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "1 passing",
                "stdout": "1 passing\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "Ran 1 test",
                "stdout": "Ran 1 test\nOK\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": prose,
                "stdout": prose + "\n",
            },
        )

        def run_shape(tests_result: dict) -> tuple[str, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-go-empty-"))
            calls = {"n": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    return dict(tests_result)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                if calls["n"] == 2:
                    return json.dumps({"tool": "run_tests", "args": {}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            side_effect=AssertionError("real tests"),
                        ),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool
            finally:
                shutil.rmtree(root, ignore_errors=True)

        for tests_result in shapes:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "failed", payload)
            self.assertEqual(tool.get("verification"), "tests_failed", tool)
            self.assertIn(line, reply)
            self.assertIn("[no test files]", reply)
            self.assertNotIn("0 passing", reply)
            self.assertNotIn("0 passed", reply)
            self.assertNotIn("collected 0 items", reply)
            self.assertNotIn("no tests ran", reply.lower())
            self.assertNotIn("Ran 0 tests", reply)
            self.assertNotIn("No tests found", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)
            self.assertNotEqual(tests_result.get("returncode"), 5)
            self.assertEqual((json.loads(tool["result"]).get("tests") or {}).get("passed"), tests_result.get("passed"))

        for tests_result in kept:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(tests_result["summary"], reply)
            self.assertNotIn("[no test files]", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)

    def test_a_running_zero_tests_is_not_a_verified_finish(self):
        """A runner line ``running 0 tests`` does not finish as a success.

        The tool result is ``ok: true``, ``passed: true``, returncode 0, and
        the text ``running 0 tests``. That text has no ``[no test files]``,
        no ``0 passing``, no ``0 passed``, no ``Ran 0 tests``, no
        ``collected 0 items``, no ``no tests ran``, no ``No tests found``,
        and no exit 5. ``verified`` stays false and the phase is not
        ``finished``. The same text with no ``passed`` flag is still not a
        pass. ``running 1 test``, ``running 2 tests``, and ``running 10 tests``
        did run. ``Ran 1 test`` and ``1 passing`` did run.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        line = "running 0 tests"
        self.assertEqual(_MAX_STEPS, 36)
        self.assertNotIn("[no test files]", line)
        self.assertNotIn("0 passing", line)
        self.assertNotIn("0 passed", line)
        self.assertNotIn("Ran 0 tests", line)
        self.assertNotIn("collected 0 items", line)
        self.assertNotIn("no tests ran", line.lower())
        self.assertNotIn("No tests found", line)
        for summary in (
            "running 1 test",
            "running 2 tests",
            "running 10 tests",
            "running 20 tests",
            "running 100 tests",
            "Ran 1 test\nOK",
            "1 passing",
        ):
            row = {"ok": True, "passed": True, "returncode": 0, "summary": summary, "stdout": summary + "\n"}
            self.assertFalse(_no_tests_collected(row), summary)
            self.assertTrue(_passed_suite(row), summary)
        shapes = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": line,
                "stdout": line + "\n",
            },
            {
                "ok": True,
                "returncode": 0,
                "summary": line,
                "stdout": line + "\n",
            },
        )
        kept = (
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "running 1 test",
                "stdout": "running 1 test\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "running 2 tests",
                "stdout": "running 2 tests\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "running 10 tests",
                "stdout": "running 10 tests\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "Ran 1 test",
                "stdout": "Ran 1 test\nOK\n",
            },
            {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": "1 passing",
                "stdout": "1 passing\n",
            },
        )

        def run_shape(tests_result: dict) -> tuple[str, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-running-zero-"))
            calls = {"n": 0}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    return dict(tests_result)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(
                        {
                            "tool": "apply_patch",
                            "args": {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"},
                        }
                    )
                if calls["n"] == 2:
                    return json.dumps({"tool": "run_tests", "args": {}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch(
                            "agents.swe_loop.run_python_tests",
                            side_effect=AssertionError("real tests"),
                        ),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool
            finally:
                shutil.rmtree(root, ignore_errors=True)

        for tests_result in shapes:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertFalse(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "failed", payload)
            self.assertEqual(tool.get("verification"), "tests_failed", tool)
            self.assertIn(line, reply)
            self.assertNotIn("[no test files]", reply)
            self.assertNotIn("0 passing", reply)
            self.assertNotIn("0 passed", reply)
            self.assertNotIn("collected 0 items", reply)
            self.assertNotIn("no tests ran", reply.lower())
            self.assertNotIn("Ran 0 tests", reply)
            self.assertNotIn("No tests found", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)
            self.assertNotEqual(tests_result.get("returncode"), 5)
            self.assertEqual((json.loads(tool["result"]).get("tests") or {}).get("passed"), tests_result.get("passed"))

        for tests_result in kept:
            reply, tool = run_shape(tests_result)
            payload = json.loads(tool["result"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(tests_result["summary"], reply)
            self.assertNotIn("running 0 tests", reply)
            self.assertNotIn("finish refused: call run_tests after writes, then finish.", reply)

    def test_a_different_passing_command_does_not_clear_an_earlier_failure(self):
        """A later pass of a different command does not finish the run.

        A substantive write, then ``tests/test_pkg.py`` with
        ``AssertionError: 2 != 5``, then ``tests/test_other.py`` with
        ``ok: true``, ``passed: true``, returncode 0, and ``1 passed``.
        No write sits between those runs. ``verified`` stays false and the
        phase is not ``finished``. The failure stays until a substantive
        write. ``1 passed`` as the only run after a write still finishes.
        ``Ran 1 test``, ``1 passing``, and ``running 1 test`` do too. After
        another write, ``tests/test_pkg.py`` returning ``1 passed`` may
        finish. A finish with no suite still uses the refusal sentence.
        Syntax, LSP, a passing ``run_file``, and ``critic_passed`` do not
        set ``verified``.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        reason = "AssertionError: 2 != 5"
        refusal = "finish refused: call run_tests after writes, then finish."
        failure = {
            "ok": False,
            "tests": {
                "ok": False,
                "passed": False,
                "skipped": False,
                "returncode": 1,
                "summary": reason,
                "stdout": reason + "\n",
            },
        }

        def passed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(_MAX_STEPS, 36)
        for text in ("1 passed", "Ran 1 test", "1 passing", "running 1 test"):
            row = passed(text)
            self.assertFalse(_no_tests_collected(row), text)
            self.assertTrue(_passed_suite(row), text)
        held = completion_record(
            substantive_writes=1,
            last_tests={"passed": False, "summary": reason},
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])
        lone = completion_record(
            substantive_writes=1,
            last_tests=passed("1 passed"),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            critic={"passed": False},
        )
        self.assertTrue(lone["verified"], lone)
        self.assertEqual(lone["verification"], "tests_passed")

        def run_case(sequence: list, results: list, *, raise_tests: bool) -> tuple[str, dict, list, str]:
            root = Path(tempfile.mkdtemp(prefix="prom-other-pass-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            seen: list[str] = []
            queued = list(results)

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    return ws.apply_patch(
                        str(payload.get("path") or ""),
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                if tool == "run_tests":
                    if not queued:
                        return {"ok": False, "error": "no scripted result"}
                    return dict(queued.pop(0))
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                messages = args[3] if len(args) > 3 else []
                seen.append(str(messages[-1].get("content") if messages else ""))
                index = calls["n"]
                calls["n"] += 1
                if index < len(sequence):
                    tool, payload = sequence[index]
                    return json.dumps({"tool": tool, "args": payload})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            tests_patch = (
                patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests"))
                if raise_tests
                else patch(
                    "agents.swe_loop.run_python_tests",
                    return_value={"passed": False, "summary": "FAILED test_a - AssertionError"},
                )
            )
            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert 2 == 5\n", encoding="utf-8")
                (tests / "test_other.py").write_text("def test_other():\n    assert 1 == 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        tests_patch,
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, "\n".join(seen)
            finally:
                shutil.rmtree(root, ignore_errors=True)

        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}
        patch_two = {"path": "pkg.py", "old": "value = 2\n", "new": "value = 3\n"}
        reply, tool, dispatched, _seen = run_case(
            [
                ("apply_patch", patch_one),
                ("run_tests", {"path": "tests/test_pkg.py"}),
                ("run_tests", {"path": "tests/test_other.py"}),
            ],
            [failure, passed("1 passed")],
            raise_tests=True,
        )
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertEqual(dispatched[2], "run_tests tests/test_other.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[3:]), dispatched)
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIn(reason, reply)
        self.assertNotIn(refusal, reply)
        self.assertFalse(tool.get("critic_passed"), tool)
        self.assertIs((payload.get("tests") or {}).get("passed"), False)

        reply, tool, dispatched, _seen = run_case(
            [
                ("apply_patch", patch_one),
                ("run_tests", {"path": "tests/test_pkg.py"}),
                ("run_tests", {"path": "tests/test_pkg.py"}),
            ],
            [failure, passed("1 passed")],
            raise_tests=True,
        )
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertEqual(dispatched[2], "run_tests tests/test_pkg.py", dispatched)
        self.assertFalse(any(row.startswith("apply_patch") for row in dispatched[1:]), dispatched)
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertIn(reason, reply)
        self.assertNotIn(refusal, reply)

        for text in ("1 passed", "Ran 1 test", "1 passing", "running 1 test"):
            reply, tool, dispatched, _seen = run_case(
                [
                    ("apply_patch", patch_one),
                    ("run_tests", {"path": "tests/test_pkg.py"}),
                ],
                [passed(text)],
                raise_tests=True,
            )
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(text, reply)
            self.assertNotIn(refusal, reply)
            self.assertIs((payload.get("tests") or {}).get("passed"), True)

        reply, tool, dispatched, _seen = run_case(
            [
                ("apply_patch", patch_one),
                ("run_tests", {"path": "tests/test_pkg.py"}),
                ("apply_patch", patch_two),
                ("run_tests", {"path": "tests/test_pkg.py"}),
            ],
            [failure, passed("1 passed")],
            raise_tests=True,
        )
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched,
            [
                "apply_patch pkg.py",
                "run_tests tests/test_pkg.py",
                "apply_patch pkg.py",
                "run_tests tests/test_pkg.py",
                "finish ",
            ],
            dispatched,
        )
        self.assertTrue(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "finished", payload)
        self.assertEqual(tool.get("verification"), "tests_passed", tool)
        self.assertIn("1 passed", reply)
        self.assertNotIn(refusal, reply)
        self.assertNotIn(reason, reply)

        _reply, tool, _dispatched, seen = run_case(
            [("apply_patch", patch_one)],
            [],
            raise_tests=False,
        )
        payload = json.loads(tool["result"])
        self.assertIn(refusal, seen)
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")

    def test_a_successful_patch_that_does_not_change_bytes_does_not_clear_an_earlier_failure(self):
        """A successful apply_patch that does not change bytes keeps the failure.

        ``tests/test_pkg.py`` fails with ``AssertionError: 2 != 5``. The next
        ``apply_patch`` changes ``return 1`` to ``return 2`` and returns
        success, and the overlay bytes stay the same. ``tests/test_other.py``
        then returns ``1 passed``. ``verified`` stays false and the phase is
        not ``finished``. A comment-shaped patch is not this case. When the
        bytes do change, ``tests/test_pkg.py`` returning ``1 passed`` may
        finish. ``1 passed`` as the only run after a byte-changing write
        still finishes. Syntax, LSP, a passing ``run_file``, and
        ``critic_passed`` do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _trivial_patch

        source = "def value():\n    return 1\n"
        reason = "AssertionError: 2 != 5"
        refusal = "finish refused: call run_tests after writes, then finish."
        code = {"path": "pkg.py", "old": "return 1", "new": "return 2"}
        comment = {"path": "pkg.py", "old": "return 1", "new": "return 1 # keep"}
        failure = {
            "ok": False,
            "tests": {
                "ok": False,
                "passed": False,
                "skipped": False,
                "returncode": 1,
                "summary": reason,
                "stdout": reason + "\n",
            },
        }

        def passed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(len(source.encode("utf-8")), 26)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertFalse(_trivial_patch("apply_patch", code), code)
        self.assertTrue(_trivial_patch("apply_patch", comment), comment)
        held = completion_record(
            substantive_writes=1,
            last_tests={"passed": False, "summary": reason},
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])
        lone_record = completion_record(
            substantive_writes=1,
            last_tests=passed("1 passed"),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            critic={"passed": False},
        )
        self.assertTrue(lone_record["verified"], lone_record)
        self.assertEqual(lone_record["verification"], "tests_passed")

        def run_case(sequence: list, results: list, modes: list[str]) -> tuple[str, dict, list, str, list]:
            root = Path(tempfile.mkdtemp(prefix="prom-noop-patch-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            seen: list[str] = []
            notes: list[dict] = []
            queued = list(results)
            write_modes = list(modes)

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    mode = write_modes.pop(0) if write_modes else "write"
                    if mode == "noop":
                        result = {"ok": True, "path": rel, "replacements": 1}
                    else:
                        result = ws.apply_patch(
                            rel,
                            str(payload.get("old") or ""),
                            str(payload.get("new") or ""),
                        )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes.append({"before": before, "after": after, "mode": mode})
                    return result
                if tool == "run_tests":
                    if not queued:
                        return {"ok": False, "error": "no scripted result"}
                    return dict(queued.pop(0))
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                messages = args[3] if len(args) > 3 else []
                seen.append(str(messages[-1].get("content") if messages else ""))
                index = calls["n"]
                calls["n"] += 1
                if index < len(sequence):
                    tool, payload = sequence[index]
                    return json.dumps({"tool": tool, "args": payload})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text(source, encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert 2 == 5\n", encoding="utf-8")
                (tests / "test_other.py").write_text("def test_other():\n    assert 1 == 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, "\n".join(seen), notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, seen, notes = run_case(
            [
                ("run_tests", {"path": "tests/test_pkg.py"}),
                ("apply_patch", code),
                ("run_tests", {"path": "tests/test_other.py"}),
            ],
            [failure, passed("1 passed")],
            ["noop"],
        )
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched[:3],
            ["run_tests tests/test_pkg.py", "apply_patch pkg.py", "run_tests tests/test_other.py"],
            dispatched,
        )
        self.assertTrue(all(row.startswith("finish") for row in dispatched[3:]), dispatched)
        self.assertEqual(notes[0]["before"], notes[0]["after"])
        self.assertEqual(len(notes[0]["before"]), 26)
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIn(reason, reply)
        self.assertNotIn("1 passed", reply)
        self.assertNotIn(refusal, seen)
        self.assertFalse(tool.get("critic_passed"), tool)
        self.assertIs((payload.get("tests") or {}).get("passed"), False)

        reply, tool, dispatched, seen, notes = run_case(
            [
                ("run_tests", {"path": "tests/test_pkg.py"}),
                ("apply_patch", code),
                ("run_tests", {"path": "tests/test_pkg.py"}),
            ],
            [failure, passed("1 passed")],
            ["write"],
        )
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched,
            [
                "run_tests tests/test_pkg.py",
                "apply_patch pkg.py",
                "run_tests tests/test_pkg.py",
                "finish ",
            ],
            dispatched,
        )
        self.assertNotEqual(notes[0]["before"], notes[0]["after"])
        self.assertIn(b"return 2", notes[0]["after"])
        self.assertTrue(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "finished", payload)
        self.assertEqual(tool.get("verification"), "tests_passed", tool)
        self.assertIn("1 passed", reply)
        self.assertNotIn(reason, reply)
        self.assertNotIn(refusal, seen)

        reply, tool, dispatched, _seen, notes = run_case(
            [
                ("apply_patch", code),
                ("run_tests", {"path": "tests/test_pkg.py"}),
            ],
            [passed("1 passed")],
            ["write"],
        )
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched,
            ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
            dispatched,
        )
        self.assertNotEqual(notes[0]["before"], notes[0]["after"])
        self.assertTrue(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "finished", payload)
        self.assertEqual(tool.get("verification"), "tests_passed", tool)
        self.assertIn("1 passed", reply)
        self.assertNotIn(refusal, reply)

    def test_a_successful_write_that_does_not_change_bytes_does_not_clear_an_earlier_failure(self):
        """A successful write_file that does not change bytes keeps the failure.

        ``tests/test_pkg.py`` fails with ``AssertionError: 2 != 5``. The next
        ``write_file`` returns success and the overlay bytes stay the same.
        ``tests/test_other.py`` then returns ``1 passed``. ``verified`` stays
        false and the phase is not ``finished``. When the bytes do change,
        ``tests/test_pkg.py`` returning ``1 passed`` may finish. ``1 passed``
        as the only run after a byte-changing write still finishes. Syntax,
        LSP, a passing ``run_file``, and ``critic_passed`` do not set
        ``verified``.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _trivial_patch

        source = "def value():\n    return 1\n"
        changed = "def value():\n    return 2\n"
        reason = "AssertionError: 2 != 5"
        refusal = "finish refused: call run_tests after writes, then finish."
        same = {"path": "pkg.py", "content": changed, "reason": "replace the return"}
        failure = {
            "ok": False,
            "tests": {
                "ok": False,
                "passed": False,
                "skipped": False,
                "returncode": 1,
                "summary": reason,
                "stdout": reason + "\n",
            },
        }

        def passed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(len(source.encode("utf-8")), 26)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertFalse(_trivial_patch("write_file", same), same)
        held = completion_record(
            substantive_writes=1,
            last_tests={"passed": False, "summary": reason},
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])
        lone_record = completion_record(
            substantive_writes=1,
            last_tests=passed("1 passed"),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            critic={"passed": False},
        )
        self.assertTrue(lone_record["verified"], lone_record)
        self.assertEqual(lone_record["verification"], "tests_passed")

        def run_case(sequence: list, results: list, modes: list[str]) -> tuple[str, dict, list, str, list]:
            root = Path(tempfile.mkdtemp(prefix="prom-noop-write-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            seen: list[str] = []
            notes: list[dict] = []
            queued = list(results)
            write_modes = list(modes)

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "write_file":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    mode = write_modes.pop(0) if write_modes else "write"
                    if mode == "noop":
                        result = {"ok": True, "path": rel}
                    else:
                        result = ws.write(rel, str(payload.get("content") or ""))
                    after = ws.raw_text(rel).encode("utf-8")
                    notes.append({"before": before, "after": after, "mode": mode})
                    return result
                if tool == "run_tests":
                    if not queued:
                        return {"ok": False, "error": "no scripted result"}
                    return dict(queued.pop(0))
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                messages = args[3] if len(args) > 3 else []
                seen.append(str(messages[-1].get("content") if messages else ""))
                index = calls["n"]
                calls["n"] += 1
                if index < len(sequence):
                    tool, payload = sequence[index]
                    return json.dumps({"tool": tool, "args": payload})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text(source, encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert 2 == 5\n", encoding="utf-8")
                (tests / "test_other.py").write_text("def test_other():\n    assert 1 == 1\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, "\n".join(seen), notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, seen, notes = run_case(
            [
                ("run_tests", {"path": "tests/test_pkg.py"}),
                ("write_file", same),
                ("run_tests", {"path": "tests/test_other.py"}),
            ],
            [failure, passed("1 passed")],
            ["noop"],
        )
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched[:3],
            ["run_tests tests/test_pkg.py", "write_file pkg.py", "run_tests tests/test_other.py"],
            dispatched,
        )
        self.assertTrue(all(row.startswith("finish") for row in dispatched[3:]), dispatched)
        self.assertEqual(notes[0]["before"], notes[0]["after"])
        self.assertEqual(len(notes[0]["before"]), 26)
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIn(reason, reply)
        self.assertNotIn("1 passed", reply)
        self.assertNotIn(refusal, seen)
        self.assertFalse(tool.get("critic_passed"), tool)
        self.assertIs((payload.get("tests") or {}).get("passed"), False)

        reply, tool, dispatched, seen, notes = run_case(
            [
                ("run_tests", {"path": "tests/test_pkg.py"}),
                ("write_file", same),
                ("run_tests", {"path": "tests/test_pkg.py"}),
            ],
            [failure, passed("1 passed")],
            ["write"],
        )
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched,
            [
                "run_tests tests/test_pkg.py",
                "write_file pkg.py",
                "run_tests tests/test_pkg.py",
                "finish ",
            ],
            dispatched,
        )
        self.assertNotEqual(notes[0]["before"], notes[0]["after"])
        self.assertIn(b"return 2", notes[0]["after"])
        self.assertTrue(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "finished", payload)
        self.assertEqual(tool.get("verification"), "tests_passed", tool)
        self.assertIn("1 passed", reply)
        self.assertNotIn(reason, reply)
        self.assertNotIn(refusal, seen)

        reply, tool, dispatched, _seen, notes = run_case(
            [
                ("write_file", same),
                ("run_tests", {"path": "tests/test_pkg.py"}),
            ],
            [passed("1 passed")],
            ["write"],
        )
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched,
            ["write_file pkg.py", "run_tests tests/test_pkg.py", "finish "],
            dispatched,
        )
        self.assertNotEqual(notes[0]["before"], notes[0]["after"])
        self.assertTrue(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "finished", payload)
        self.assertEqual(tool.get("verification"), "tests_passed", tool)
        self.assertIn("1 passed", reply)
        self.assertNotIn(refusal, reply)

    def test_a_passed_flag_with_an_assertion_line_is_not_a_verified_finish(self):
        """A passed flag does not hide ``AssertionError:`` in the same observation.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 0, and text that contains
        both ``AssertionError: 2 != 5`` and ``1 passed``. There is no later
        write. ``verified`` stays false and the phase is not ``finished``.
        Text that is only ``1 passed`` still finishes. ``Ran 1 test`` with
        the word AssertionError and no ``AssertionError:`` line still
        finishes. Syntax, LSP, a passing ``run_file``, and ``critic_passed``
        do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite

        reason = "AssertionError: 2 != 5"
        mixed = reason + "\n1 passed"
        sentence = "Ran 1 test. The word AssertionError is not a failure line."
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}

        def passed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(_MAX_STEPS, 36)
        self.assertIn("AssertionError:", mixed)
        self.assertIn("1 passed", mixed)
        self.assertNotIn("AssertionError:", sentence)
        self.assertIn("AssertionError", sentence)
        self.assertIn("Ran 1 test", sentence)
        for text in (mixed, "1 passed", sentence):
            self.assertFalse(_no_tests_collected(passed(text)), text)
        self.assertTrue(_passed_suite(passed("1 passed")))
        self.assertTrue(_passed_suite(passed(sentence)))
        lone = completion_record(
            substantive_writes=1,
            last_tests=passed("1 passed"),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            critic={"passed": False},
        )
        self.assertTrue(lone["verified"], lone)
        self.assertEqual(lone["verification"], "tests_passed")
        held_red = completion_record(
            substantive_writes=1,
            last_tests={"passed": False, "summary": reason},
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held_red["verified"], held_red)
        self.assertEqual(held_red["verification"], "tests_failed")
        self.assertTrue(held_red["critic_passed"])

        def run_case(text: str) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-assert-line-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return passed(text)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert 2 == 5\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(mixed)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertIn(reason, reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(passed(mixed)))
        held = completion_record(
            substantive_writes=1,
            last_tests=passed(mixed),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])

        reply, tool, dispatched, notes = run_case("1 passed")
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched,
            ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
            dispatched,
        )
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertTrue(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "finished", payload)
        self.assertEqual(tool.get("verification"), "tests_passed", tool)
        self.assertIn("1 passed", reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        reply, tool, dispatched, notes = run_case(sentence)
        payload = json.loads(tool["result"])
        self.assertEqual(
            dispatched,
            ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
            dispatched,
        )
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertTrue(tool.get("verified"), tool)
        self.assertEqual(payload.get("phase"), "finished", payload)
        self.assertEqual(tool.get("verification"), "tests_passed", tool)
        self.assertIn("Ran 1 test", reply)
        self.assertIn("AssertionError", reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

    def test_a_passed_flag_with_a_nonzero_failed_count_is_not_a_verified_finish(self):
        """A passed flag does not hide a non-zero failed count.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 0, and
        ``===== 1 failed in 0.01s =====``. That text has no ``AssertionError:``
        line. ``verified`` stays false and the phase is not ``finished``.
        ``===== 1 passed, 0 failed in 0.01s =====`` and the line
        ``1 passed, 0 failed`` still finish. ``2 failed``, ``10 failed``,
        ``20 failed``, and ``100 failed`` are not a pass. ``0 failed`` is
        not that count. Syntax, LSP, a passing ``run_file``, and
        ``critic_passed`` do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite, _run_tests_failed

        failed = "===== 1 failed in 0.01s ====="
        green_banner = "===== 1 passed, 0 failed in 0.01s ====="
        green_line = "1 passed, 0 failed"
        zero = "===== 0 failed in 0.01s ====="
        counts = (
            "===== 2 failed in 0.01s =====",
            "===== 10 failed in 0.01s =====",
            "2 failed",
            "10 failed",
            "20 failed",
            "100 failed",
        )
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}

        def passed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(_MAX_STEPS, 36)
        for text in (failed, green_banner, green_line, zero, *counts):
            self.assertNotIn("AssertionError:", text)
            self.assertFalse(_no_tests_collected(passed(text)), text)
        self.assertIn("1 failed", failed)
        self.assertIn("0 failed", green_banner)
        self.assertIn("0 failed", green_line)
        self.assertNotIn("1 failed", green_banner)
        self.assertNotIn("1 failed", green_line)
        for text in ("1 passed", green_banner, green_line, zero):
            self.assertTrue(_passed_suite(passed(text)), text)
        self.assertFalse(
            _run_tests_failed({"ok": True, "passed": True, "returncode": 0, "summary": failed})
        )
        self.assertFalse(_run_tests_failed({"ok": True, "tests": passed(failed)}))

        def run_case(text: str) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-failed-count-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return passed(text)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(failed)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(failed, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(passed(failed)))
        held = completion_record(
            substantive_writes=1,
            last_tests=passed(failed),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])
        for text in counts:
            self.assertFalse(_passed_suite(passed(text)), text)
            counted = completion_record(
                substantive_writes=1,
                last_tests=passed(text),
                last_syntax={"ok": True},
                last_lsp={"ok": True, "diagnostics": []},
                last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
                critic={"passed": True, "score": 1},
            )
            self.assertFalse(counted["verified"], text)
            self.assertEqual(counted["verification"], "tests_failed", text)
            self.assertTrue(counted["critic_passed"], text)

        for text in (green_banner, green_line):
            reply, tool, dispatched, notes = run_case(text)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(text, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn(refusal, reply)

    def test_a_passed_flag_with_a_nonzero_error_count_is_not_a_verified_finish(self):
        """A passed flag does not hide a non-zero error count.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 0, and
        ``===== 1 error in 0.01s =====``. That text has no ``AssertionError:``
        line and no ``failed`` word. ``verified`` stays false and the phase is
        not ``finished``. ``===== 1 passed, 0 errors in 0.01s =====`` and the
        line ``1 passed, 0 errors`` still finish. ``2 errors``, ``10 errors``,
        ``20 errors``, and ``100 errors`` are not a pass. ``0 errors`` is not
        that count. ``1 passed`` and ``===== 1 passed, 0 failed in 0.01s =====``
        still pass. Syntax, LSP, a passing ``run_file``, and ``critic_passed``
        do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite, _run_tests_failed

        error = "===== 1 error in 0.01s ====="
        green_banner = "===== 1 passed, 0 errors in 0.01s ====="
        green_line = "1 passed, 0 errors"
        zero = "===== 0 errors in 0.01s ====="
        clean = "1 passed"
        clean_failed = "===== 1 passed, 0 failed in 0.01s ====="
        counts = (
            "===== 2 errors in 0.01s =====",
            "===== 10 errors in 0.01s =====",
            "2 errors",
            "10 errors",
            "20 errors",
            "100 errors",
        )
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}

        def passed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(_MAX_STEPS, 36)
        for text in (error, green_banner, green_line, zero, clean, *counts):
            self.assertNotIn("AssertionError:", text)
            self.assertNotIn("failed", text.lower())
            self.assertFalse(_no_tests_collected(passed(text)), text)
        self.assertNotIn("AssertionError:", clean_failed)
        self.assertIn("0 failed", clean_failed)
        self.assertNotIn("1 error", clean_failed)
        self.assertIn("1 error", error)
        self.assertIn("0 errors", green_banner)
        self.assertIn("0 errors", green_line)
        self.assertNotIn("1 error", green_banner)
        self.assertNotIn("1 error", green_line)
        for text in (clean, green_banner, green_line, zero, clean_failed):
            self.assertTrue(_passed_suite(passed(text)), text)
        self.assertFalse(
            _run_tests_failed({"ok": True, "passed": True, "returncode": 0, "summary": error})
        )
        self.assertFalse(_run_tests_failed({"ok": True, "tests": passed(error)}))

        def run_case(text: str) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-error-count-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return passed(text)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(error)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(error, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(passed(error)))
        held = completion_record(
            substantive_writes=1,
            last_tests=passed(error),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])
        for text in counts:
            self.assertFalse(_passed_suite(passed(text)), text)
            counted = completion_record(
                substantive_writes=1,
                last_tests=passed(text),
                last_syntax={"ok": True},
                last_lsp={"ok": True, "diagnostics": []},
                last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
                critic={"passed": True, "score": 1},
            )
            self.assertFalse(counted["verified"], text)
            self.assertEqual(counted["verification"], "tests_failed", text)
            self.assertTrue(counted["critic_passed"], text)

        for text in (green_banner, green_line):
            reply, tool, dispatched, notes = run_case(text)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(text, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn("failed", text.lower())
            self.assertNotIn(refusal, reply)

    def test_a_passed_flag_with_a_nonzero_failing_count_is_not_a_verified_finish(self):
        """A passed flag does not hide a non-zero Mocha failing count.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 0, and ``1 failing``.
        That text has no ``AssertionError:`` line, no ``failed`` word, and no
        ``error`` word. ``verified`` stays false and the phase is not
        ``finished``. ``0 failing`` and ``1 passing`` still finish.
        ``1 passing, 0 failing`` still finishes. ``2 failing``, ``10 failing``,
        ``20 failing``, and ``100 failing`` are not a pass. ``0 failing`` is
        not that count. Syntax, LSP, a passing ``run_file``, and
        ``critic_passed`` do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import _MAX_STEPS, _no_tests_collected, _passed_suite, _run_tests_failed

        failing = "1 failing"
        zero = "0 failing"
        passing = "1 passing"
        mixed = "1 passing, 0 failing"
        counts = (
            "2 failing",
            "10 failing",
            "20 failing",
            "100 failing",
        )
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}

        def passed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(_MAX_STEPS, 36)
        for text in (failing, zero, passing, mixed, *counts):
            self.assertNotIn("AssertionError:", text)
            self.assertNotIn("failed", text.lower())
            self.assertNotIn("error", text.lower())
            self.assertFalse(_no_tests_collected(passed(text)), text)
        self.assertIn("1 failing", failing)
        self.assertIn("0 failing", zero)
        self.assertIn("0 failing", mixed)
        self.assertNotIn("1 failing", zero)
        self.assertNotIn("1 failing", passing)
        self.assertNotIn("1 failing", mixed)
        for text in (zero, passing, mixed):
            self.assertTrue(_passed_suite(passed(text)), text)
        self.assertFalse(
            _run_tests_failed({"ok": True, "passed": True, "returncode": 0, "summary": failing})
        )
        self.assertFalse(_run_tests_failed({"ok": True, "tests": passed(failing)}))

        def run_case(text: str) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-failing-count-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return passed(text)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(failing)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(failing, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(passed(failing)))
        held = completion_record(
            substantive_writes=1,
            last_tests=passed(failing),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])
        for text in counts:
            self.assertFalse(_passed_suite(passed(text)), text)
            counted = completion_record(
                substantive_writes=1,
                last_tests=passed(text),
                last_syntax={"ok": True},
                last_lsp={"ok": True, "diagnostics": []},
                last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
                critic={"passed": True, "score": 1},
            )
            self.assertFalse(counted["verified"], text)
            self.assertEqual(counted["verification"], "tests_failed", text)
            self.assertTrue(counted["critic_passed"], text)

        for text in (zero, passing, mixed):
            reply, tool, dispatched, notes = run_case(text)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(text, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn("failed", text.lower())
            self.assertNotIn("error", text.lower())
            self.assertNotIn(refusal, reply)

    def test_a_passed_flag_with_a_go_fail_line_is_not_a_verified_finish(self):
        """A passed flag does not hide Go's FAIL line.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 0, and the text

            --- FAIL: TestLimit
            FAIL

        That text has no ``AssertionError:`` line and no ``failed``,
        ``failing``, ``error``, or ``errors`` word. ``verified`` stays false
        and the phase is not ``finished``. A result whose text is only
        ``PASS`` still finishes. A clean ``1 passed`` still finishes.
        ``0 failing`` and ``1 passing`` still pass. A prose sentence that
        contains the letters FAIL inside another word still finishes.
        ``The FAILSAFE latch held.`` and ``Read the FAILURE note.`` are that
        sentence. ``Do not FAIL this sentence.`` is not the line ``FAIL``.
        ``--- FAILURE: note`` is not the prefix ``--- FAIL:``. The line
        ``FAIL`` and the prefix ``--- FAIL:`` are not a pass. Syntax, LSP, a
        passing ``run_file``, and ``critic_passed`` do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import (
            _MAX_STEPS,
            _assertion_failure_line,
            _no_tests_collected,
            _nonzero_error_count,
            _nonzero_failed_count,
            _nonzero_failing_count,
            _passed_suite,
            _run_tests_failed,
        )

        go = "--- FAIL: TestLimit\nFAIL"
        line_only = "FAIL"
        prefix_only = "--- FAIL: TestLimit"
        pass_line = "PASS"
        clean = "1 passed"
        zero = "0 failing"
        passing = "1 passing"
        prose = "The FAILSAFE latch held."
        sentence = "Do not FAIL this sentence."
        failure_note = "Read the FAILURE note."
        not_prefix = "--- FAILURE: note"
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}
        markers = (line_only, prefix_only)
        greens = (pass_line, clean, zero, passing, prose, sentence, failure_note, not_prefix)

        def observed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(go.splitlines(), ["--- FAIL: TestLimit", "FAIL"])
        self.assertEqual(line_only, "FAIL")
        self.assertTrue(prefix_only.startswith("--- FAIL:"))
        self.assertNotEqual(prefix_only.splitlines(), ["FAIL"])
        self.assertIn("FAILSAFE", prose)
        self.assertNotIn("--- FAIL:", prose)
        self.assertNotEqual(prose, "FAIL")
        self.assertIn("FAILURE", failure_note)
        self.assertNotIn("--- FAIL:", failure_note)
        self.assertTrue(not_prefix.startswith("--- FAILURE:"))
        self.assertFalse(not_prefix.startswith("--- FAIL:"))
        self.assertRegex(sentence, r"\bFAIL\b")
        self.assertNotEqual(sentence, "FAIL")
        for text in (go, line_only, prefix_only, pass_line, clean, prose, sentence, failure_note, not_prefix):
            self.assertNotIn("AssertionError:", text)
            self.assertNotIn("failed", text.lower())
            self.assertNotIn("failing", text.lower())
            self.assertNotIn("error", text.lower())
            self.assertNotIn("errors", text.lower())
        self.assertIn("failing", zero)
        self.assertNotIn("1 failing", zero)
        self.assertIn("passing", passing)
        self.assertNotIn("failing", passing)
        for text in (go, line_only, prefix_only, *greens):
            self.assertFalse(_no_tests_collected(observed(text)), text)
        self.assertFalse(_assertion_failure_line(observed(go)))
        self.assertFalse(_nonzero_failed_count(observed(go)))
        self.assertFalse(_nonzero_error_count(observed(go)))
        self.assertFalse(_nonzero_failing_count(observed(go)))
        for text in greens:
            self.assertTrue(_passed_suite(observed(text)), text)
        self.assertFalse(
            _run_tests_failed({"ok": True, "passed": True, "returncode": 0, "summary": go})
        )
        self.assertFalse(_run_tests_failed({"ok": True, "tests": observed(go)}))

        def run_case(text: str) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-go-fail-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return observed(text)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(go)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(go, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(observed(go)))
        held = completion_record(
            substantive_writes=1,
            last_tests=observed(go),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])
        for text in markers:
            self.assertFalse(_passed_suite(observed(text)), text)
            counted = completion_record(
                substantive_writes=1,
                last_tests=observed(text),
                last_syntax={"ok": True},
                last_lsp={"ok": True, "diagnostics": []},
                last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
                critic={"passed": True, "score": 1},
            )
            self.assertFalse(counted["verified"], text)
            self.assertEqual(counted["verification"], "tests_failed", text)
            self.assertTrue(counted["critic_passed"], text)

        for text in (pass_line, clean, prose, sentence):
            reply, tool, dispatched, notes = run_case(text)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(text, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn("failed", text.lower())
            self.assertNotIn("failing", text.lower())
            self.assertNotIn("error", text.lower())
            self.assertNotIn(refusal, reply)

    def test_a_passed_flag_with_a_cargo_failed_result_line_is_not_a_verified_finish(self):
        """A passed flag does not hide Cargo's ``test result: FAILED`` line.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 0, and the text
        ``test result: FAILED``. That text has no ``AssertionError:`` line,
        no line ``FAIL``, no ``--- FAIL:`` prefix, and no lowercase ``failed``,
        ``failing``, or ``error`` word. ``verified`` stays false and the
        phase is not ``finished``. ``test result: ok`` still finishes. The
        line ``PASS`` still finishes. A clean ``1 passed`` still finishes.
        ``The FAILSAFE latch held.`` and ``Do not FAIL this sentence.``
        still finish. Syntax, LSP, a passing ``run_file``, and
        ``critic_passed`` do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import (
            _MAX_STEPS,
            _assertion_failure_line,
            _go_fail_marker,
            _no_tests_collected,
            _nonzero_error_count,
            _nonzero_failed_count,
            _nonzero_failing_count,
            _passed_suite,
            _run_tests_failed,
        )

        cargo = "test result: FAILED"
        ok_line = "test result: ok"
        pass_line = "PASS"
        clean = "1 passed"
        prose = "The FAILSAFE latch held."
        sentence = "Do not FAIL this sentence."
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}
        greens = (ok_line, pass_line, clean, prose, sentence)

        def observed(text: str) -> dict:
            return {
                "ok": True,
                "passed": True,
                "returncode": 0,
                "summary": text,
                "stdout": text + "\n",
            }

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(cargo, "test result: FAILED")
        self.assertNotEqual(cargo, "test result: ok")
        self.assertNotIn("AssertionError:", cargo)
        self.assertNotIn("--- FAIL:", cargo)
        self.assertFalse(any(line == "FAIL" for line in cargo.splitlines()))
        self.assertNotIn("failed", cargo)
        self.assertNotIn("failing", cargo.lower())
        self.assertNotIn("error", cargo.lower())
        self.assertIn("FAILSAFE", prose)
        self.assertNotIn("test result: FAILED", prose)
        self.assertNotIn("test result: FAILED", sentence)
        self.assertNotIn("test result: FAILED", ok_line)
        self.assertNotIn("test result: FAILED", pass_line)
        self.assertNotIn("test result: FAILED", clean)
        for text in (cargo, *greens):
            self.assertNotIn("AssertionError:", text)
            self.assertFalse(any(line == "FAIL" for line in text.splitlines()))
            self.assertNotIn("--- FAIL:", text)
            self.assertNotIn("failing", text.lower())
            self.assertNotIn("error", text.lower())
            self.assertFalse(_no_tests_collected(observed(text)), text)
        self.assertNotIn("failed", cargo)
        for text in greens:
            self.assertNotIn("failed", text.lower())
        self.assertFalse(_assertion_failure_line(observed(cargo)))
        self.assertFalse(_nonzero_failed_count(observed(cargo)))
        self.assertFalse(_nonzero_error_count(observed(cargo)))
        self.assertFalse(_nonzero_failing_count(observed(cargo)))
        self.assertFalse(_go_fail_marker(observed(cargo)))
        for text in greens:
            self.assertTrue(_passed_suite(observed(text)), text)
        self.assertFalse(
            _run_tests_failed({"ok": True, "passed": True, "returncode": 0, "summary": cargo})
        )
        self.assertFalse(_run_tests_failed({"ok": True, "tests": observed(cargo)}))

        def run_case(text: str) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-cargo-fail-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return observed(text)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(cargo)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(cargo, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(observed(cargo)))
        held = completion_record(
            substantive_writes=1,
            last_tests=observed(cargo),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])

        for text in greens:
            reply, tool, dispatched, notes = run_case(text)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(text, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn("failed", text.lower())
            self.assertNotIn("failing", text.lower())
            self.assertNotIn("error", text.lower())
            self.assertNotIn(refusal, reply)

    def test_a_passed_flag_with_returncode_1_is_not_a_verified_finish(self):
        """A passed flag does not hide a process exit of 1.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 1, and the text
        ``1 passed``. That text has no ``AssertionError:`` line, no
        non-zero failed, error, or failing count, no line ``FAIL``, no
        ``--- FAIL:`` prefix, and no ``test result: FAILED`` line.
        ``verified`` stays false and the phase is not ``finished``.
        The same shape with returncode 0 still finishes. The same shape
        with no returncode still finishes. Pytest exit 5 still fails.
        Syntax, LSP, a passing ``run_file``, and ``critic_passed`` do not
        set ``verified``.
        """
        import shutil

        from agents.swe_loop import (
            _MAX_STEPS,
            _assertion_failure_line,
            _cargo_result_failed,
            _go_fail_marker,
            _no_tests_collected,
            _nonzero_error_count,
            _nonzero_failed_count,
            _nonzero_failing_count,
            _passed_suite,
            _run_tests_failed,
        )

        clean = "1 passed"
        missing = object()
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}
        exit_five = {
            "ok": True,
            "passed": True,
            "returncode": 5,
            "summary": clean,
            "stdout": clean + "\n",
        }
        collected = {
            "ok": True,
            "passed": True,
            "returncode": 5,
            "summary": "collected 0 items",
            "stdout": "collected 0 items\n",
        }

        def observed(code):
            row = {
                "ok": True,
                "passed": True,
                "summary": clean,
                "stdout": clean + "\n",
            }
            if code is not missing:
                row["returncode"] = code
            return row

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(clean, "1 passed")
        self.assertNotIn("AssertionError:", clean)
        self.assertNotIn("failed", clean.lower())
        self.assertNotIn("failing", clean.lower())
        self.assertNotIn("error", clean.lower())
        self.assertNotIn("--- FAIL:", clean)
        self.assertNotIn("test result: FAILED", clean)
        self.assertFalse(any(line == "FAIL" for line in clean.splitlines()))
        self.assertEqual(observed(1)["returncode"], 1)
        self.assertEqual(observed(0)["returncode"], 0)
        self.assertNotIn("returncode", observed(missing))
        self.assertTrue(observed(1)["ok"])
        self.assertTrue(observed(1)["passed"])
        for row in (observed(1), observed(0), observed(missing), exit_five):
            self.assertFalse(_assertion_failure_line(row), row)
            self.assertFalse(_nonzero_failed_count(row), row)
            self.assertFalse(_nonzero_error_count(row), row)
            self.assertFalse(_nonzero_failing_count(row), row)
            self.assertFalse(_go_fail_marker(row), row)
            self.assertFalse(_cargo_result_failed(row), row)
        self.assertFalse(_no_tests_collected(observed(1)))
        self.assertFalse(_no_tests_collected(observed(0)))
        self.assertFalse(_no_tests_collected(observed(missing)))
        self.assertTrue(_no_tests_collected(exit_five))
        self.assertTrue(_no_tests_collected(collected))
        self.assertFalse(_passed_suite(exit_five))
        self.assertFalse(_passed_suite(collected))
        self.assertTrue(_passed_suite(observed(0)))
        self.assertTrue(_passed_suite(observed(missing)))
        self.assertFalse(
            _run_tests_failed({"ok": True, "passed": True, "returncode": 1, "summary": clean})
        )
        self.assertFalse(_run_tests_failed({"ok": True, "tests": observed(1)}))

        def run_case(code) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-rc1-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return observed(code)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(1)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(clean, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(observed(1)))
        held = completion_record(
            substantive_writes=1,
            last_tests=observed(1),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])

        for code in (0, missing):
            reply, tool, dispatched, notes = run_case(code)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(clean, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn(refusal, reply)
            self.assertTrue(_passed_suite(observed(code)), code)

    def test_a_passed_flag_with_returncode_2_is_not_a_verified_finish(self):
        """A passed flag does not hide a non-zero process exit.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: true``, ``passed: true``, returncode 2, and the text
        ``1 passed``. That text has no ``AssertionError:`` line, no
        non-zero failed, error, or failing count, no line ``FAIL``, no
        ``--- FAIL:`` prefix, and no ``test result: FAILED`` line.
        ``verified`` stays false and the phase is not ``finished``.
        The same shape with returncode 0 still finishes. The same shape
        with no returncode still finishes. Returncode 1 still fails.
        Pytest exit 5 still fails. Syntax, LSP, a passing ``run_file``,
        and ``critic_passed`` do not set ``verified``.
        """
        import shutil

        from agents.swe_loop import (
            _MAX_STEPS,
            _assertion_failure_line,
            _cargo_result_failed,
            _go_fail_marker,
            _no_tests_collected,
            _nonzero_error_count,
            _nonzero_failed_count,
            _nonzero_failing_count,
            _passed_suite,
            _returncode_one,
            _run_tests_failed,
        )

        clean = "1 passed"
        missing = object()
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}
        exit_five = {
            "ok": True,
            "passed": True,
            "returncode": 5,
            "summary": clean,
            "stdout": clean + "\n",
        }
        collected = {
            "ok": True,
            "passed": True,
            "returncode": 5,
            "summary": "collected 0 items",
            "stdout": "collected 0 items\n",
        }
        boolean_true = {
            "ok": True,
            "passed": True,
            "returncode": True,
            "summary": clean,
            "stdout": clean + "\n",
        }
        skipped = {
            "ok": True,
            "passed": True,
            "skipped": True,
            "returncode": 2,
            "summary": clean,
            "stdout": clean + "\n",
        }

        def observed(code):
            row = {
                "ok": True,
                "passed": True,
                "summary": clean,
                "stdout": clean + "\n",
            }
            if code is not missing:
                row["returncode"] = code
            return row

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(clean, "1 passed")
        self.assertNotIn("AssertionError:", clean)
        self.assertNotIn("failed", clean.lower())
        self.assertNotIn("failing", clean.lower())
        self.assertNotIn("error", clean.lower())
        self.assertNotIn("--- FAIL:", clean)
        self.assertNotIn("test result: FAILED", clean)
        self.assertFalse(any(line == "FAIL" for line in clean.splitlines()))
        self.assertEqual(observed(2)["returncode"], 2)
        self.assertEqual(observed(0)["returncode"], 0)
        self.assertEqual(observed(1)["returncode"], 1)
        self.assertNotIn("returncode", observed(missing))
        self.assertTrue(observed(2)["ok"])
        self.assertTrue(observed(2)["passed"])
        for row in (observed(2), observed(0), observed(1), observed(missing), exit_five):
            self.assertFalse(_assertion_failure_line(row), row)
            self.assertFalse(_nonzero_failed_count(row), row)
            self.assertFalse(_nonzero_error_count(row), row)
            self.assertFalse(_nonzero_failing_count(row), row)
            self.assertFalse(_go_fail_marker(row), row)
            self.assertFalse(_cargo_result_failed(row), row)
        self.assertFalse(_no_tests_collected(observed(2)))
        self.assertFalse(_no_tests_collected(observed(0)))
        self.assertFalse(_no_tests_collected(observed(1)))
        self.assertFalse(_no_tests_collected(observed(missing)))
        self.assertTrue(_no_tests_collected(exit_five))
        self.assertTrue(_no_tests_collected(collected))
        self.assertFalse(_passed_suite(exit_five))
        self.assertFalse(_passed_suite(collected))
        self.assertFalse(_passed_suite(observed(1)))
        self.assertTrue(_passed_suite(observed(0)))
        self.assertTrue(_passed_suite(observed(missing)))
        self.assertTrue(_returncode_one(observed(1)))
        self.assertFalse(_returncode_one(observed(0)))
        self.assertFalse(_returncode_one(observed(missing)))
        self.assertFalse(_returncode_one(boolean_true))
        self.assertFalse(_returncode_one(skipped))
        self.assertFalse(
            _run_tests_failed({"ok": True, "passed": True, "returncode": 2, "summary": clean})
        )
        self.assertFalse(_run_tests_failed({"ok": True, "tests": observed(2)}))

        def run_case(code) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-rc2-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return observed(code)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(2)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(clean, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        for code in (2, 3, -1):
            self.assertTrue(_returncode_one(observed(code)), code)
            self.assertFalse(_passed_suite(observed(code)), code)
        self.assertFalse(_passed_suite(observed(2)))
        held = completion_record(
            substantive_writes=1,
            last_tests=observed(2),
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])

        for code in (0, missing):
            reply, tool, dispatched, notes = run_case(code)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIn(clean, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn(refusal, reply)
            self.assertTrue(_passed_suite(observed(code)), code)
            self.assertFalse(_returncode_one(observed(code)), code)

    def test_ok_false_with_a_passed_flag_is_not_a_verified_finish(self):
        """A passed flag does not hide a tool that reported failure.

        A substantive write changes the overlay. ``run_tests`` then returns
        ``ok: false``, ``passed: true``, returncode 0, and the text
        ``1 passed``. That text has no ``AssertionError:`` line, no
        non-zero failed, error, or failing count, no line ``FAIL``, no
        ``--- FAIL:`` prefix, and no ``test result: FAILED`` line.
        ``verified`` stays false and the phase is not ``finished``.
        The same shape with ``ok: true`` still finishes. The same shape
        with no ``ok`` field still finishes. Returncode 1 and returncode
        2 still fail. A boolean returncode of ``True`` still finishes.
        Syntax, LSP, a passing ``run_file``, and ``critic_passed`` do not
        set ``verified``.
        """
        import shutil

        from agents.swe_loop import (
            _MAX_STEPS,
            _assertion_failure_line,
            _cargo_result_failed,
            _go_fail_marker,
            _no_tests_collected,
            _nonzero_error_count,
            _nonzero_failed_count,
            _nonzero_failing_count,
            _passed_suite,
            _returncode_one,
            _run_tests_failed,
        )

        clean = "1 passed"
        missing = object()
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}
        exit_five = {
            "ok": True,
            "passed": True,
            "returncode": 5,
            "summary": clean,
            "stdout": clean + "\n",
        }
        boolean_true = {
            "ok": True,
            "passed": True,
            "returncode": True,
            "summary": clean,
            "stdout": clean + "\n",
        }
        skipped = {
            "ok": False,
            "passed": True,
            "skipped": True,
            "returncode": 0,
            "summary": clean,
            "stdout": clean + "\n",
        }

        def observed(ok, code=0):
            row = {
                "passed": True,
                "returncode": code,
                "summary": clean,
                "stdout": clean + "\n",
            }
            if ok is not missing:
                row["ok"] = ok
            return row

        false_row = observed(False)
        true_row = observed(True)
        missing_row = observed(missing)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(clean, "1 passed")
        self.assertNotIn("AssertionError:", clean)
        self.assertNotIn("failed", clean.lower())
        self.assertNotIn("failing", clean.lower())
        self.assertNotIn("error", clean.lower())
        self.assertNotIn("--- FAIL:", clean)
        self.assertNotIn("test result: FAILED", clean)
        self.assertFalse(any(line == "FAIL" for line in clean.splitlines()))
        self.assertIs(false_row["ok"], False)
        self.assertIs(false_row["passed"], True)
        self.assertEqual(false_row["returncode"], 0)
        self.assertNotIsInstance(false_row["returncode"], bool)
        self.assertIs(true_row["ok"], True)
        self.assertNotIn("ok", missing_row)
        self.assertIs(boolean_true["returncode"], True)
        for row in (false_row, true_row, missing_row, boolean_true):
            self.assertFalse(_assertion_failure_line(row), row)
            self.assertFalse(_nonzero_failed_count(row), row)
            self.assertFalse(_nonzero_error_count(row), row)
            self.assertFalse(_nonzero_failing_count(row), row)
            self.assertFalse(_go_fail_marker(row), row)
            self.assertFalse(_cargo_result_failed(row), row)
            self.assertFalse(_no_tests_collected(row), row)
        self.assertFalse(_assertion_failure_line(exit_five))
        self.assertFalse(_nonzero_failed_count(exit_five))
        self.assertFalse(_nonzero_error_count(exit_five))
        self.assertFalse(_nonzero_failing_count(exit_five))
        self.assertFalse(_go_fail_marker(exit_five))
        self.assertFalse(_cargo_result_failed(exit_five))
        self.assertTrue(_no_tests_collected(exit_five))
        self.assertFalse(_passed_suite(exit_five))
        self.assertFalse(_returncode_one(false_row))
        self.assertFalse(_returncode_one(true_row))
        self.assertFalse(_returncode_one(missing_row))
        self.assertFalse(_returncode_one(boolean_true))
        self.assertTrue(_returncode_one(observed(True, 1)))
        self.assertTrue(_returncode_one(observed(True, 2)))
        self.assertFalse(_passed_suite(observed(True, 1)))
        self.assertFalse(_passed_suite(observed(True, 2)))
        self.assertTrue(_passed_suite(true_row))
        self.assertTrue(_passed_suite(missing_row))
        self.assertTrue(_passed_suite(boolean_true))
        self.assertFalse(_passed_suite(skipped))
        self.assertTrue(_run_tests_failed(false_row))
        self.assertFalse(_run_tests_failed({"ok": False, "tests": false_row}))
        self.assertFalse(_run_tests_failed(true_row))
        self.assertFalse(_run_tests_failed(missing_row))

        def run_case(row) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-okfalse-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return dict(row)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(false_row)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertFalse(any(row.startswith("apply_patch") or row.startswith("write_file") for row in dispatched[2:]))
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertIs(payload.get("apply_writes"), False)
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(clean, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertFalse(_passed_suite(false_row))
        held = completion_record(
            substantive_writes=1,
            last_tests=false_row,
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])

        for row in (true_row, missing_row, boolean_true):
            reply, tool, dispatched, notes = run_case(row)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIs(tool.get("critic_passed"), None)
            self.assertIn(clean, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn(refusal, reply)
            self.assertTrue(_passed_suite(row), row)
            self.assertFalse(_returncode_one(row), row)

    def test_ok_zero_with_a_passed_flag_is_not_a_verified_finish(self):
        """Integer ``ok: 0`` does not hide behind a passed flag.

        A substantive write changes the overlay. ``run_tests`` then returns
        integer ``ok: 0``, ``passed: true``, returncode 0, and the text
        ``1 passed``. That text has no ``AssertionError:`` line, no
        non-zero failed, error, or failing count, no line ``FAIL``, no
        ``--- FAIL:`` prefix, and no ``test result: FAILED`` line.
        ``verified`` stays false and the phase is not ``finished``.
        Boolean ``ok: false`` stays failed. ``ok: true`` still finishes.
        A missing ``ok`` still finishes. Returncode 1 and returncode 2
        still fail. A boolean returncode of ``True`` still finishes.
        Syntax, LSP, a passing ``run_file``, and ``critic_passed`` do not
        set ``verified``.
        """
        import shutil

        from agents.swe_loop import (
            _MAX_STEPS,
            _assertion_failure_line,
            _cargo_result_failed,
            _go_fail_marker,
            _no_tests_collected,
            _nonzero_error_count,
            _nonzero_failed_count,
            _nonzero_failing_count,
            _ok_false,
            _passed_suite,
            _returncode_one,
            _run_tests_failed,
        )

        clean = "1 passed"
        missing = object()
        refusal = "finish refused: call run_tests after writes, then finish."
        patch_one = {"path": "pkg.py", "old": "value = 1\n", "new": "value = 2\n"}
        boolean_true = {
            "ok": True,
            "passed": True,
            "returncode": True,
            "summary": clean,
            "stdout": clean + "\n",
        }
        skipped_zero = {
            "ok": 0,
            "passed": True,
            "skipped": True,
            "returncode": 0,
            "summary": clean,
            "stdout": clean + "\n",
        }

        def observed(ok, code=0):
            row = {
                "passed": True,
                "returncode": code,
                "summary": clean,
                "stdout": clean + "\n",
            }
            if ok is not missing:
                row["ok"] = ok
            return row

        zero_row = observed(0)
        false_row = observed(False)
        true_row = observed(True)
        missing_row = observed(missing)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(clean, "1 passed")
        self.assertNotIn("AssertionError:", clean)
        self.assertNotIn("failed", clean.lower())
        self.assertNotIn("failing", clean.lower())
        self.assertNotIn("error", clean.lower())
        self.assertNotIn("--- FAIL:", clean)
        self.assertNotIn("test result: FAILED", clean)
        self.assertFalse(any(line == "FAIL" for line in clean.splitlines()))
        self.assertIsInstance(zero_row["ok"], int)
        self.assertNotIsInstance(zero_row["ok"], bool)
        self.assertEqual(zero_row["ok"], 0)
        self.assertIsNot(zero_row["ok"], False)
        self.assertIs(zero_row["passed"], True)
        self.assertEqual(zero_row["returncode"], 0)
        self.assertNotIsInstance(zero_row["returncode"], bool)
        self.assertIs(false_row["ok"], False)
        self.assertIs(true_row["ok"], True)
        self.assertNotIn("ok", missing_row)
        self.assertIs(boolean_true["returncode"], True)
        self.assertIs(skipped_zero["ok"], 0)
        for row in (zero_row, false_row, true_row, missing_row, boolean_true):
            self.assertFalse(_assertion_failure_line(row), row)
            self.assertFalse(_nonzero_failed_count(row), row)
            self.assertFalse(_nonzero_error_count(row), row)
            self.assertFalse(_nonzero_failing_count(row), row)
            self.assertFalse(_go_fail_marker(row), row)
            self.assertFalse(_cargo_result_failed(row), row)
            self.assertFalse(_no_tests_collected(row), row)
        self.assertFalse(_returncode_one(zero_row))
        self.assertFalse(_returncode_one(false_row))
        self.assertFalse(_returncode_one(true_row))
        self.assertFalse(_returncode_one(missing_row))
        self.assertFalse(_returncode_one(boolean_true))
        self.assertTrue(_returncode_one(observed(True, 1)))
        self.assertTrue(_returncode_one(observed(True, 2)))
        self.assertFalse(_passed_suite(observed(True, 1)))
        self.assertFalse(_passed_suite(observed(True, 2)))
        self.assertTrue(_ok_false(false_row))
        self.assertFalse(_passed_suite(false_row))
        self.assertFalse(_ok_false(true_row))
        self.assertFalse(_ok_false(missing_row))
        self.assertFalse(_ok_false(boolean_true))
        self.assertFalse(_ok_false(skipped_zero))
        self.assertTrue(_passed_suite(true_row))
        self.assertTrue(_passed_suite(missing_row))
        self.assertTrue(_passed_suite(boolean_true))
        self.assertFalse(_passed_suite(skipped_zero))
        self.assertFalse(_run_tests_failed(zero_row))
        self.assertFalse(_run_tests_failed({"ok": 0, "tests": zero_row}))
        self.assertTrue(_run_tests_failed(false_row))
        self.assertFalse(_run_tests_failed({"ok": False, "tests": false_row}))

        def run_case(row) -> tuple[str, dict, list, dict]:
            root = Path(tempfile.mkdtemp(prefix="prom-okzero-"))
            calls = {"n": 0}
            dispatched: list[str] = []
            notes: dict = {}

            def fake_dispatch(ws, tool, args, **_kwargs):
                payload = args if isinstance(args, dict) else {}
                dispatched.append(tool + " " + str(payload.get("path") or ""))
                if tool == "apply_patch":
                    rel = str(payload.get("path") or "")
                    before = ws.raw_text(rel).encode("utf-8")
                    result = ws.apply_patch(
                        rel,
                        str(payload.get("old") or ""),
                        str(payload.get("new") or ""),
                    )
                    after = ws.raw_text(rel).encode("utf-8")
                    notes["before"] = before
                    notes["after"] = after
                    return result
                if tool == "run_tests":
                    return dict(row)
                if tool == "finish":
                    return {"ok": True, "finished": True, "summary": str(payload.get("summary") or "")}
                return {"ok": True, "summary": "ok"}

            def fake_llm(*args, **_kwargs):
                system = str(args[2] if len(args) > 2 else "")
                if "strict code critic" in system:
                    return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
                index = calls["n"]
                calls["n"] += 1
                if index == 0:
                    return json.dumps({"tool": "apply_patch", "args": patch_one})
                if index == 1:
                    return json.dumps({"tool": "run_tests", "args": {"path": "tests/test_pkg.py"}})
                return json.dumps({"tool": "finish", "args": {"summary": "all tests passed"}})

            try:
                (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
                tests = root / "tests"
                tests.mkdir()
                (tests / "test_pkg.py").write_text("def test_pkg():\n    assert True\n", encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(harness_write_scope(True))
                    stack.enter_context(patch("agents.run_control.record_checkpoint", return_value=None))
                    self._enter(
                        stack,
                        patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                        patch("agents.swe_loop.dispatch", side_effect=fake_dispatch),
                        patch("agents.swe_loop.run_python_tests", side_effect=AssertionError("real tests")),
                    )
                    reply, tool = run_swe_loop(
                        "update pkg.py",
                        str(root),
                        api_key="test",
                        apply_writes=False,
                        max_steps=8,
                    )
                return reply, tool, dispatched, notes
            finally:
                shutil.rmtree(root, ignore_errors=True)

        reply, tool, dispatched, notes = run_case(zero_row)
        payload = json.loads(tool["result"])
        self.assertEqual(dispatched[0], "apply_patch pkg.py", dispatched)
        self.assertEqual(dispatched[1], "run_tests tests/test_pkg.py", dispatched)
        self.assertTrue(all(row.startswith("finish") for row in dispatched[2:]), dispatched)
        self.assertFalse(any(row.startswith("apply_patch") or row.startswith("write_file") for row in dispatched[2:]))
        self.assertNotEqual(notes["before"], notes["after"])
        self.assertIn(b"value = 2", notes["after"])
        self.assertIs(payload.get("apply_writes"), False)
        self.assertEqual(payload.get("phase"), "failed", payload)
        self.assertNotEqual(payload.get("phase"), "finished")
        self.assertFalse(tool.get("verified"), tool)
        self.assertEqual(tool.get("verification"), "tests_failed", tool)
        self.assertIs(tool.get("critic_passed"), False)
        self.assertTrue((payload.get("tests") or {}).get("passed"), payload)
        self.assertIn(clean, reply)
        self.assertNotIn("AssertionError:", reply)
        self.assertNotIn(refusal, reply)

        self.assertTrue(_ok_false(zero_row))
        self.assertFalse(_passed_suite(zero_row))
        held = completion_record(
            substantive_writes=1,
            last_tests=zero_row,
            last_syntax={"ok": True},
            last_lsp={"ok": True, "diagnostics": []},
            last_run_file={"ok": True, "returncode": 0, "stdout": "ok"},
            critic={"passed": True, "score": 1},
        )
        self.assertFalse(held["verified"], held)
        self.assertEqual(held["verification"], "tests_failed")
        self.assertTrue(held["critic_passed"])

        for row in (true_row, missing_row, boolean_true):
            reply, tool, dispatched, notes = run_case(row)
            payload = json.loads(tool["result"])
            self.assertEqual(
                dispatched,
                ["apply_patch pkg.py", "run_tests tests/test_pkg.py", "finish "],
                dispatched,
            )
            self.assertNotEqual(notes["before"], notes["after"])
            self.assertTrue(tool.get("verified"), tool)
            self.assertEqual(payload.get("phase"), "finished", payload)
            self.assertEqual(tool.get("verification"), "tests_passed", tool)
            self.assertIs(tool.get("critic_passed"), None)
            self.assertIn(clean, reply)
            self.assertNotIn("AssertionError:", reply)
            self.assertNotIn(refusal, reply)
            self.assertTrue(_passed_suite(row), row)
            self.assertFalse(_ok_false(row), row)
            self.assertFalse(_returncode_one(row), row)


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
