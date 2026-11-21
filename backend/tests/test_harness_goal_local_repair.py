"""Scripted SWE repairs on provider local. No model, no GGUF, no llama-server.

The stubs match ``benchmarks.harness_goal.coding_case._run_loop``. That helper
still calls ``run_swe_loop`` with ``provider="openai"``. These tests pass
``provider="local"`` and ``api_key="offline"`` so a later edit to
``fit_swe_messages`` is scored on the local path.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agents.execution_policy import harness_write_scope
from agents.swe_loop import fit_swe_messages as real_fit_swe_messages
from agents.swe_loop import run_swe_loop
from benchmarks.harness_goal.coding_case import (
    _BUGGY,
    _FIXED,
    _GATE_BUGGY,
    _GATE_FIXED,
    _GOAL,
    _PAIR_GOAL,
    _POLICY_BUGGY,
    _POLICY_FIXED,
    _claim_model,
    _forget_run,
    _gate_stall_model,
    _make_pair_repo,
    _make_repo,
    _pair_recovering_model,
    _pair_unittest,
    _policy_stall_model,
    _recovering_model,
    _tool_phase,
    _unittest_result,
)


def _refuse_model(name: str):
    def _refused(*_args, **_kwargs):
        raise AssertionError(name)

    return _refused


class LocalScriptedAddRepairTests(unittest.TestCase):
    def test_scripted_add_repair_and_no_write_claim_on_the_local_provider(self):
        fix_root = Path(tempfile.mkdtemp(prefix="prom-local-add-"))
        claim_root = Path(tempfile.mkdtemp(prefix="prom-local-claim-"))
        tool: dict = {}
        claim: dict = {}
        providers: list[str] = []

        def fitting(messages, **kwargs):
            providers.append(str(kwargs.get("provider") or ""))
            return real_fit_swe_messages(messages, **kwargs)

        try:
            _make_repo(fix_root)
            _make_repo(claim_root)
            red = _unittest_result(fix_root)
            red_out = (red.stdout or "") + (red.stderr or "")
            self.assertNotEqual(red.returncode, 0)
            self.assertTrue("AssertionError" in red_out or "FAIL" in red_out)
            self.assertEqual((fix_root / "pkg.py").read_text(encoding="utf-8"), _BUGGY)

            _reply, tool = self._run_local(fix_root, _recovering_model(), fitting)
            self.assertIs(tool.get("verified"), True, tool)
            self.assertEqual(tool.get("verification"), "tests_passed")
            self.assertEqual(_tool_phase(tool), "finished")
            self.assertEqual((fix_root / "pkg.py").read_text(encoding="utf-8"), _FIXED)
            green = _unittest_result(fix_root)
            self.assertEqual(green.returncode, 0, (green.stdout or "") + (green.stderr or ""))

            _claim_reply, claim = self._run_local(claim_root, _claim_model, fitting)
            self.assertIs(claim.get("verified"), False, claim)
            self.assertEqual(claim.get("verification"), "unverified_claim")
            self.assertEqual((claim_root / "pkg.py").read_text(encoding="utf-8"), _BUGGY)

            self.assertTrue(providers)
            self.assertTrue(all(item == "local" for item in providers), providers)
        finally:
            _forget_run(tool if isinstance(tool, dict) else {})
            _forget_run(claim if isinstance(claim, dict) else {})
            shutil.rmtree(fix_root, ignore_errors=True)
            shutil.rmtree(claim_root, ignore_errors=True)

    def test_scripted_pair_repair_and_one_file_stalls_on_the_local_provider(self):
        both_root = Path(tempfile.mkdtemp(prefix="prom-local-pair-"))
        policy_root = Path(tempfile.mkdtemp(prefix="prom-local-pair-policy-"))
        gate_root = Path(tempfile.mkdtemp(prefix="prom-local-pair-gate-"))
        both: dict = {}
        policy: dict = {}
        gate: dict = {}
        providers: list[str] = []

        def fitting(messages, **kwargs):
            providers.append(str(kwargs.get("provider") or ""))
            return real_fit_swe_messages(messages, **kwargs)

        try:
            for root in (both_root, policy_root, gate_root):
                _make_pair_repo(root)
                self.assertEqual((root / "policy.py").read_text(encoding="utf-8"), _POLICY_BUGGY)
                self.assertEqual((root / "gate.py").read_text(encoding="utf-8"), _GATE_BUGGY)
            red = _pair_unittest(both_root)
            red_out = (red.stdout or "") + (red.stderr or "")
            self.assertNotEqual(red.returncode, 0)
            self.assertTrue("AssertionError" in red_out or "FAIL" in red_out)

            _reply, both = self._run_local(
                both_root, _pair_recovering_model(), fitting, goal=_PAIR_GOAL
            )
            self.assertIs(both.get("verified"), True, both)
            self.assertEqual(both.get("verification"), "tests_passed")
            self.assertEqual(_tool_phase(both), "finished")
            self.assertEqual((both_root / "policy.py").read_text(encoding="utf-8"), _POLICY_FIXED)
            self.assertEqual((both_root / "gate.py").read_text(encoding="utf-8"), _GATE_FIXED)
            green = _pair_unittest(both_root)
            self.assertEqual(green.returncode, 0, (green.stdout or "") + (green.stderr or ""))

            _policy_reply, policy = self._run_local(
                policy_root, _policy_stall_model(), fitting, goal=_PAIR_GOAL
            )
            self.assertIs(policy.get("verified"), False, policy)
            self.assertEqual(policy.get("verification"), "tests_failed")
            self.assertEqual(_tool_phase(policy), "failed")
            self.assertEqual((policy_root / "policy.py").read_text(encoding="utf-8"), _POLICY_FIXED)
            self.assertEqual((policy_root / "gate.py").read_text(encoding="utf-8"), _GATE_BUGGY)
            policy_red = _pair_unittest(policy_root)
            policy_out = (policy_red.stdout or "") + (policy_red.stderr or "")
            self.assertNotEqual(policy_red.returncode, 0)
            self.assertTrue("AssertionError" in policy_out or "FAIL" in policy_out)

            _gate_reply, gate = self._run_local(
                gate_root, _gate_stall_model(), fitting, goal=_PAIR_GOAL
            )
            self.assertIs(gate.get("verified"), False, gate)
            self.assertEqual(gate.get("verification"), "tests_failed")
            self.assertEqual(_tool_phase(gate), "failed")
            self.assertEqual((gate_root / "policy.py").read_text(encoding="utf-8"), _POLICY_BUGGY)
            self.assertEqual((gate_root / "gate.py").read_text(encoding="utf-8"), _GATE_FIXED)
            gate_red = _pair_unittest(gate_root)
            gate_out = (gate_red.stdout or "") + (gate_red.stderr or "")
            self.assertNotEqual(gate_red.returncode, 0)
            self.assertTrue("AssertionError" in gate_out or "FAIL" in gate_out)

            self.assertTrue(providers)
            self.assertTrue(all(item == "local" for item in providers), providers)
        finally:
            _forget_run(both if isinstance(both, dict) else {})
            _forget_run(policy if isinstance(policy, dict) else {})
            _forget_run(gate if isinstance(gate, dict) else {})
            shutil.rmtree(both_root, ignore_errors=True)
            shutil.rmtree(policy_root, ignore_errors=True)
            shutil.rmtree(gate_root, ignore_errors=True)

    def _run_local(self, root: Path, llm, fitting, *, goal: str = _GOAL):
        """``_run_loop`` stubs, with the provider set to local."""
        with harness_write_scope(True), patch(
            "agents.execution_policy.get_run_mode", return_value="agent"
        ), patch(
            "agents.subagents.run_explore", return_value={"files": [], "summary": ""}
        ), patch(
            "tools.github_issues.fetch_issue", return_value={"ok": False}
        ), patch(
            "agents.run_control.record_checkpoint", return_value=None
        ), patch(
            "agents.swe_loop.critic_soft_apply_allowed", return_value=True
        ), patch(
            "config.coding_engine_v2_enabled", return_value=False
        ), patch("agents.swe_loop._llm_json", side_effect=llm), patch(
            "agents.swe_loop.fit_swe_messages", side_effect=fitting
        ), patch(
            "agents.local_models.load_model", side_effect=_refuse_model("load_model")
        ), patch(
            "agents.local_models.ensure_ready", side_effect=_refuse_model("ensure_ready")
        ), patch(
            "agents.local_models.download_model", side_effect=_refuse_model("download_model")
        ), patch(
            "agents.local_models.generate_chat", side_effect=_refuse_model("generate_chat")
        ), patch(
            "agents.llama_cpp_bin.start_server", side_effect=_refuse_model("start_server")
        ), patch(
            "agents.geniex_bin.start_server", side_effect=_refuse_model("geniex_start_server")
        ):
            return run_swe_loop(
                goal,
                str(root),
                api_key="offline",
                provider="local",
                apply_writes=True,
                max_steps=2,
            )


if __name__ == "__main__":
    unittest.main()
