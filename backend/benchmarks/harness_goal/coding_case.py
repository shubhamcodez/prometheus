"""Offline coding score: a real edit is verified only when the unittest passes.

No model API, no hardware probe, no GGUF. Provider is openai, so the SWE
history fitter returns the caller's list and does not call inference_budget.

``score_coding_edit`` is the add() operator. ``score_pair_edit`` is a second
failure: ``policy.py`` and ``gate.py`` must name the same limit. The scripted
loop is the one below. A finish line is not the check.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

_GOAL = "Fix add in pkg.py so tests/test_pkg.py passes"
_BUGGY = "def add(left, right):\n    return left - right\n"
_FIXED = "def add(left, right):\n    return left + right\n"
_TEST = (
    "import unittest\n"
    "from pkg import add\n"
    "\n"
    "\n"
    "class AddTests(unittest.TestCase):\n"
    "    def test_add(self):\n"
    "        self.assertEqual(add(2, 3), 5)\n"
)
_PATCH = json.dumps(
    {
        "tool": "apply_patch",
        "args": {
            "path": "pkg.py",
            "old": "    return left - right\n",
            "new": "    return left + right\n",
        },
    }
)
_WRONG = json.dumps(
    {
        "tool": "apply_patch",
        "args": {
            "path": "pkg.py",
            "old": "    return left - right\n",
            "new": "    return left * right\n",
        },
    }
)
_REPAIR = json.dumps(
    {
        "tool": "apply_patch",
        "args": {
            "path": "pkg.py",
            "old": "    return left * right\n",
            "new": "    return left + right\n",
        },
    }
)
_MULTIPLIED = "def add(left, right):\n    return left * right\n"
_FINISH = json.dumps({"tool": "finish", "args": {"summary": "done"}})
_PAIR_GOAL = "Fix policy.py and gate.py so tests/test_pair.py passes"
_POLICY_BUGGY = "LIMIT = 2\n"
_POLICY_FIXED = "LIMIT = 5\n"
_GATE_BUGGY = "def allowed(count):\n    return count <= 3\n"
_GATE_FIXED = "def allowed(count):\n    return count <= 5\n"
_PAIR_TEST = (
    "import unittest\n"
    "from gate import allowed\n"
    "from policy import LIMIT\n"
    "\n"
    "\n"
    "class PairTests(unittest.TestCase):\n"
    "    def test_limit_and_gate_agree(self):\n"
    "        self.assertEqual(LIMIT, 5)\n"
    "        self.assertTrue(allowed(LIMIT))\n"
    "        self.assertFalse(allowed(LIMIT + 1))\n"
)
_POLICY_PATCH = json.dumps(
    {
        "tool": "apply_patch",
        "args": {
            "path": "policy.py",
            "old": "LIMIT = 2\n",
            "new": "LIMIT = 5\n",
        },
    }
)
_GATE_PATCH = json.dumps(
    {
        "tool": "apply_patch",
        "args": {
            "path": "gate.py",
            "old": "    return count <= 3\n",
            "new": "    return count <= 5\n",
        },
    }
)


def _row(status: str, **extra: Any) -> dict[str, Any]:
    item = {
        "module": "benchmarks.harness_goal.coding_case",
        "status": status,
        "symbol": "run_swe_loop",
    }
    item.update(extra)
    return item


def _unittest_result(root: Path, pattern: str = "test_pkg.py") -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root)
    # A same-length edit in the same second keeps a timestamp .pyc. The score
    # has to execute the source that is on disk.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for cache in (root / "__pycache__", root / "tests" / "__pycache__"):
        if cache.is_dir():
            shutil.rmtree(cache, ignore_errors=True)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            "tests",
            "-p",
            pattern,
            "-t",
            ".",
        ],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def _make_repo(root: Path) -> None:
    (root / "pkg.py").write_text(_BUGGY, encoding="utf-8")
    tests = root / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("", encoding="utf-8")
    (tests / "test_pkg.py").write_text(_TEST, encoding="utf-8")


def _tool_tests_passed(tool: dict[str, Any]) -> bool | None:
    raw = tool.get("result")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    tests = payload.get("tests") if isinstance(payload, dict) else None
    if not isinstance(tests, dict) or "passed" not in tests:
        return None
    return bool(tests.get("passed"))


def _forget_run(tool: dict[str, Any]) -> None:
    """Remove this case's artifact directory. The id is the loop's own run id."""
    raw = tool.get("result")
    if not isinstance(raw, str) or not raw.strip():
        return
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return
    run_id = str(payload.get("run_id") or "").strip()
    if not run_id or run_id in {".", ".."} or "/" in run_id or "\\" in run_id:
        return
    from config import data_root

    shutil.rmtree(data_root() / "prometheus-artifacts" / run_id, ignore_errors=True)


def _run_loop(
    root: Path,
    llm,
    *,
    goal: str = _GOAL,
    max_steps: int = 2,
) -> tuple[str, dict[str, Any]]:
    from agents.execution_policy import harness_write_scope
    from agents.swe_loop import run_swe_loop

    # Wave97: product defaults hold failed overlays (F11) and gate live apply
    # behind coding_engine_v2 prepare_commit. This offline oracle needs the
    # classic apply path so scripted stalls still land on disk for assertion.
    with harness_write_scope(True), patch(
        "agents.execution_policy.get_run_mode", return_value="agent"
    ), patch(
        "config.coding_engine_v2_enabled",
        return_value=False,
    ), patch(
        "agents.swe_loop.critic_soft_apply_allowed",
        return_value=True,
    ), patch(
        "agents.subagents.run_explore", return_value={"files": [], "summary": ""}
    ), patch(
        "tools.github_issues.fetch_issue", return_value={"ok": False}
    ), patch(
        "agents.run_control.record_checkpoint", return_value=None
    ), patch("agents.swe_loop._llm_json", side_effect=llm):
        reply, tool = run_swe_loop(
            goal,
            str(root),
            api_key="offline",
            provider="openai",
            apply_writes=True,
            max_steps=max_steps,
        )
    _forget_run(tool if isinstance(tool, dict) else {})
    return reply, tool


def _fixing_model():
    state = {"patched": False}

    def fake(*args, **_kwargs):
        if not state["patched"]:
            state["patched"] = True
            return _PATCH
        return _FINISH

    return fake


def _claim_model(*_args, **_kwargs):
    return _FINISH


def _scripted_model(steps: list[str]):
    """Return each scripted reply once. Later calls, including a critic, stay on finish."""
    state = {"n": 0, "critic": 0, "seen": []}

    def fake(*args, **_kwargs):
        system = str(args[2] if len(args) > 2 else "")
        if "strict code critic" in system:
            state["critic"] += 1
            return '{"score": 0.2, "passed": false, "issues": ["automated tests failed"], "retry_instructions": ""}'
        messages = args[3] if len(args) > 3 else []
        last = ""
        if messages and isinstance(messages[-1], dict):
            last = str(messages[-1].get("content") or "")
        state["seen"].append(last)
        state["n"] += 1
        if state["n"] <= len(steps):
            return steps[state["n"] - 1]
        return _FINISH

    fake.state = state
    return fake


def _recovering_model():
    """Wrong patch, finish, then one repair patch and a finish in the same reply."""
    return _scripted_model([_WRONG, _FINISH, _REPAIR + "\n" + _FINISH])


def _stall_model():
    """Wrong patch, then finish on every later call, including the recovery turn."""
    return _scripted_model([_WRONG, _FINISH])


def _score_pair() -> dict[str, Any]:
    fix_root = Path(tempfile.mkdtemp(prefix="prom-coding-fix-"))
    claim_root = Path(tempfile.mkdtemp(prefix="prom-coding-claim-"))
    try:
        _make_repo(fix_root)
        _make_repo(claim_root)
        red = _unittest_result(fix_root)
        red_out = (red.stdout or "") + (red.stderr or "")
        if red.returncode == 0 or ("AssertionError" not in red_out and "FAIL" not in red_out):
            raise AssertionError("the buggy unittest did not fail the assertion:\n" + red_out)
        reply, tool = _run_loop(fix_root, _fixing_model())
        disk = (fix_root / "pkg.py").read_text(encoding="utf-8")
        green = _unittest_result(fix_root)
        loop_tests = _tool_tests_passed(tool)
        problems: list[str] = []
        if disk != _FIXED:
            problems.append(f"disk file is {disk!r}")
        if green.returncode != 0:
            problems.append(
                "unittest after the edit failed:\n" + (green.stdout or "") + (green.stderr or "")
            )
        if tool.get("verified") is not True:
            problems.append(f"verified={tool.get('verified')!r} verification={tool.get('verification')!r}")
        if tool.get("verification") != "tests_passed":
            problems.append(f"verification={tool.get('verification')!r}")
        if loop_tests is not True:
            problems.append(f"loop tests.passed={loop_tests!r}")
        if problems:
            raise AssertionError(
                "; ".join(problems) + "\nreply:\n" + str(reply)[:1200]
            )
        claim_reply, claim = _run_loop(claim_root, _claim_model)
        claim_disk = (claim_root / "pkg.py").read_text(encoding="utf-8")
        if claim.get("verified") is not False:
            raise AssertionError(
                f"claim verified={claim.get('verified')!r} verification={claim.get('verification')!r}\n"
                + str(claim_reply)[:800]
            )
        if claim_disk != _BUGGY:
            raise AssertionError(f"claim wrote the file: {claim_disk!r}")
        return {
            "verified": True,
            "verification": "tests_passed",
            "critic_passed": tool.get("critic_passed"),
            "loop_tests_passed": True,
            "unittest_passed": True,
            "bug_failed": True,
            "file_changed": True,
            "claim_verified": False,
            "claim_verification": claim.get("verification"),
            "claim_file_changed": False,
        }
    finally:
        shutil.rmtree(fix_root, ignore_errors=True)
        shutil.rmtree(claim_root, ignore_errors=True)


def _tool_phase(tool: dict) -> str:
    try:
        payload = json.loads(tool.get("result") or "{}")
    except (TypeError, ValueError):
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("phase") or "")


def _score_red_suite() -> dict[str, Any]:
    """A wrong patch, then one recovery turn. The stall turn writes nothing."""
    fix_root = Path(tempfile.mkdtemp(prefix="prom-coding-recover-"))
    stall_root = Path(tempfile.mkdtemp(prefix="prom-coding-stall-"))
    try:
        _make_repo(fix_root)
        _make_repo(stall_root)
        fixer = _recovering_model()
        _reply, tool = _run_loop(fix_root, fixer)
        disk = (fix_root / "pkg.py").read_text(encoding="utf-8")
        green = _unittest_result(fix_root)
        prompt = fixer.state["seen"][2] if len(fixer.state["seen"]) > 2 else ""
        stall = _stall_model()
        _stall_reply, stall_tool = _run_loop(stall_root, stall)
        stall_disk = (stall_root / "pkg.py").read_text(encoding="utf-8")
        stall_red = _unittest_result(stall_root)
        stall_out = (stall_red.stdout or "") + (stall_red.stderr or "")
        return {
            "recovery_verified": tool.get("verified"),
            "recovery_verification": tool.get("verification"),
            "recovery_phase": _tool_phase(tool),
            "recovery_unittest_passed": green.returncode == 0,
            "recovery_file_fixed": disk == _FIXED,
            "recovery_model_turns": fixer.state["n"],
            "recovery_critic_calls": fixer.state["critic"],
            "recovery_prompt": prompt,
            "stall_verified": stall_tool.get("verified"),
            "stall_verification": stall_tool.get("verification"),
            "stall_phase": _tool_phase(stall_tool),
            "stall_still_wrong": stall_disk == _MULTIPLIED,
            "stall_unittest_failed": stall_red.returncode != 0
            and ("AssertionError" in stall_out or "FAIL" in stall_out),
            "stall_model_turns": stall.state["n"],
            "stall_critic_calls": stall.state["critic"],
        }
    finally:
        shutil.rmtree(fix_root, ignore_errors=True)
        shutil.rmtree(stall_root, ignore_errors=True)


def red_suite_problems(detail: dict[str, Any]) -> list[str]:
    """Reasons a red-suite recovery did not meet the one-turn contract."""
    problems: list[str] = []
    prompt = str(detail.get("recovery_prompt") or "")
    if detail.get("recovery_verified") is not True:
        problems.append(
            f"recovery verified={detail.get('recovery_verified')!r} "
            f"verification={detail.get('recovery_verification')!r}"
        )
    if detail.get("recovery_verification") != "tests_passed":
        problems.append(f"recovery verification={detail.get('recovery_verification')!r}")
    if detail.get("recovery_phase") != "finished":
        problems.append(f"recovery phase={detail.get('recovery_phase')!r}")
    if detail.get("recovery_unittest_passed") is not True:
        problems.append("unittest after the repair did not pass")
    if detail.get("recovery_file_fixed") is not True:
        problems.append("pkg.py was not return left + right")
    if detail.get("recovery_model_turns") != 3:
        problems.append(f"recovery model turns={detail.get('recovery_model_turns')!r}")
    if detail.get("recovery_critic_calls") != 0:
        problems.append(f"recovery critic calls={detail.get('recovery_critic_calls')!r}")
    if "verified" in prompt.lower():
        problems.append("recovery prompt says verified")
    if "AssertionError" not in prompt and "FAIL" not in prompt:
        problems.append("recovery prompt has no test failure summary")
    if detail.get("stall_verified") is not False:
        problems.append(
            f"stall verified={detail.get('stall_verified')!r} "
            f"verification={detail.get('stall_verification')!r}"
        )
    if detail.get("stall_verification") != "tests_failed":
        problems.append(f"stall verification={detail.get('stall_verification')!r}")
    if detail.get("stall_phase") != "failed":
        problems.append(f"stall phase={detail.get('stall_phase')!r}")
    if detail.get("stall_still_wrong") is not True:
        problems.append("stall did not leave return left * right on disk")
    if detail.get("stall_unittest_failed") is not True:
        problems.append("stall unittest did not stay red")
    if detail.get("stall_model_turns") != 3:
        problems.append(f"stall model turns={detail.get('stall_model_turns')!r}")
    if detail.get("stall_critic_calls") != 0:
        problems.append(f"stall critic calls={detail.get('stall_critic_calls')!r}")
    return problems


def score_coding_edit() -> dict[str, Any]:
    """One real fix, one empty finish, and one red-suite recovery. A failure is status ``failed``."""
    started = time.perf_counter()
    try:
        detail = _score_pair()
        red = _score_red_suite()
        problems = red_suite_problems(red)
        if problems:
            raise AssertionError("; ".join(problems))
        detail.update(
            {
                "recovery_verified": True,
                "recovery_verification": "tests_passed",
                "recovery_unittest_passed": True,
                "recovery_file_fixed": True,
                "recovery_model_turns": red["recovery_model_turns"],
                "stall_verified": False,
                "stall_verification": red["stall_verification"],
                "stall_still_wrong": True,
                "stall_model_turns": red["stall_model_turns"],
            }
        )
    except Exception as exc:
        return _row(
            "failed",
            reason=f"{type(exc).__name__}: {exc}",
            seconds=round(time.perf_counter() - started, 4),
        )
    return _row("passed", seconds=round(time.perf_counter() - started, 4), **detail)


def _make_pair_repo(root: Path) -> None:
    (root / "policy.py").write_text(_POLICY_BUGGY, encoding="utf-8")
    (root / "gate.py").write_text(_GATE_BUGGY, encoding="utf-8")
    tests = root / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("", encoding="utf-8")
    (tests / "test_pair.py").write_text(_PAIR_TEST, encoding="utf-8")


def _pair_unittest(root: Path) -> subprocess.CompletedProcess[str]:
    return _unittest_result(root, "test_pair.py")


def _suite_failed(proc: subprocess.CompletedProcess[str]) -> bool:
    text = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode != 0 and ("AssertionError" in text or "FAIL" in text)


def _pair_recovering_model():
    """Correct the declared limit, finish, then correct the gate on the recovery turn."""
    return _scripted_model([_POLICY_PATCH, _FINISH, _GATE_PATCH + "\n" + _FINISH])


def _policy_stall_model():
    """Correct only policy.py. The recovery turn finishes again and writes nothing."""
    return _scripted_model([_POLICY_PATCH, _FINISH])


def _gate_stall_model():
    """Correct only gate.py. The recovery turn finishes again and writes nothing."""
    return _scripted_model([_GATE_PATCH, _FINISH])


def _score_limit_pair() -> dict[str, Any]:
    """One file stays red. Both files, on the recovery turn, go green and verified."""
    recover_root = Path(tempfile.mkdtemp(prefix="prom-coding-pair-"))
    policy_root = Path(tempfile.mkdtemp(prefix="prom-coding-pair-policy-"))
    gate_root = Path(tempfile.mkdtemp(prefix="prom-coding-pair-gate-"))
    try:
        _make_pair_repo(recover_root)
        _make_pair_repo(policy_root)
        _make_pair_repo(gate_root)
        red = _pair_unittest(recover_root)
        if not _suite_failed(red):
            text = (red.stdout or "") + (red.stderr or "")
            raise AssertionError("the buggy pair unittest did not fail the assertion:\n" + text)
        fixer = _pair_recovering_model()
        _reply, tool = _run_loop(recover_root, fixer, goal=_PAIR_GOAL)
        policy_disk = (recover_root / "policy.py").read_text(encoding="utf-8")
        gate_disk = (recover_root / "gate.py").read_text(encoding="utf-8")
        green = _pair_unittest(recover_root)
        prompt = fixer.state["seen"][2] if len(fixer.state["seen"]) > 2 else ""
        policy_stall = _policy_stall_model()
        _policy_reply, policy_tool = _run_loop(policy_root, policy_stall, goal=_PAIR_GOAL)
        policy_only_policy = (policy_root / "policy.py").read_text(encoding="utf-8")
        policy_only_gate = (policy_root / "gate.py").read_text(encoding="utf-8")
        policy_red = _pair_unittest(policy_root)
        gate_stall = _gate_stall_model()
        _gate_reply, gate_tool = _run_loop(gate_root, gate_stall, goal=_PAIR_GOAL)
        gate_only_policy = (gate_root / "policy.py").read_text(encoding="utf-8")
        gate_only_gate = (gate_root / "gate.py").read_text(encoding="utf-8")
        gate_red = _pair_unittest(gate_root)
        return {
            "bug_failed": True,
            "recovery_verified": tool.get("verified"),
            "recovery_verification": tool.get("verification"),
            "recovery_phase": _tool_phase(tool),
            "recovery_critic_passed": tool.get("critic_passed"),
            "recovery_unittest_passed": green.returncode == 0,
            "recovery_policy_fixed": policy_disk == _POLICY_FIXED,
            "recovery_gate_fixed": gate_disk == _GATE_FIXED,
            "recovery_model_turns": fixer.state["n"],
            "recovery_critic_calls": fixer.state["critic"],
            "recovery_prompt": prompt,
            "policy_only_verified": policy_tool.get("verified"),
            "policy_only_verification": policy_tool.get("verification"),
            "policy_only_phase": _tool_phase(policy_tool),
            "policy_only_policy_fixed": policy_only_policy == _POLICY_FIXED,
            "policy_only_gate_unchanged": policy_only_gate == _GATE_BUGGY,
            "policy_only_unittest_failed": _suite_failed(policy_red),
            "policy_stall_model_turns": policy_stall.state["n"],
            "policy_stall_critic_calls": policy_stall.state["critic"],
            "gate_only_verified": gate_tool.get("verified"),
            "gate_only_verification": gate_tool.get("verification"),
            "gate_only_phase": _tool_phase(gate_tool),
            "gate_only_policy_unchanged": gate_only_policy == _POLICY_BUGGY,
            "gate_only_gate_fixed": gate_only_gate == _GATE_FIXED,
            "gate_only_unittest_failed": _suite_failed(gate_red),
            "gate_stall_model_turns": gate_stall.state["n"],
            "gate_stall_critic_calls": gate_stall.state["critic"],
        }
    finally:
        shutil.rmtree(recover_root, ignore_errors=True)
        shutil.rmtree(policy_root, ignore_errors=True)
        shutil.rmtree(gate_root, ignore_errors=True)


def pair_edit_problems(detail: dict[str, Any]) -> list[str]:
    """Reasons the two-module case did not meet the existing phase rules."""
    problems: list[str] = []
    prompt = str(detail.get("recovery_prompt") or "")
    if detail.get("bug_failed") is not True:
        problems.append("buggy pair suite did not fail")
    if detail.get("recovery_verified") is not True:
        problems.append(
            f"recovery verified={detail.get('recovery_verified')!r} "
            f"verification={detail.get('recovery_verification')!r}"
        )
    if detail.get("recovery_verification") != "tests_passed":
        problems.append(f"recovery verification={detail.get('recovery_verification')!r}")
    if detail.get("recovery_phase") != "finished":
        problems.append(f"recovery phase={detail.get('recovery_phase')!r}")
    if detail.get("recovery_unittest_passed") is not True:
        problems.append("unittest after both files did not pass")
    if detail.get("recovery_policy_fixed") is not True:
        problems.append("policy.py was not LIMIT = 5")
    if detail.get("recovery_gate_fixed") is not True:
        problems.append("gate.py was not return count <= 5")
    if detail.get("recovery_critic_passed") is not False:
        problems.append(f"recovery critic_passed={detail.get('recovery_critic_passed')!r}")
    if detail.get("recovery_model_turns") != 3:
        problems.append(f"recovery model turns={detail.get('recovery_model_turns')!r}")
    if detail.get("recovery_critic_calls") != 0:
        problems.append(f"recovery critic calls={detail.get('recovery_critic_calls')!r}")
    if "verified" in prompt.lower():
        problems.append("recovery prompt says verified")
    if "AssertionError" not in prompt and "FAIL" not in prompt:
        problems.append("recovery prompt has no test failure summary")
    if detail.get("policy_only_verified") is not False:
        problems.append(
            f"policy-only verified={detail.get('policy_only_verified')!r} "
            f"verification={detail.get('policy_only_verification')!r}"
        )
    if detail.get("policy_only_verification") != "tests_failed":
        problems.append(f"policy-only verification={detail.get('policy_only_verification')!r}")
    if detail.get("policy_only_phase") != "failed":
        problems.append(f"policy-only phase={detail.get('policy_only_phase')!r}")
    if detail.get("policy_only_policy_fixed") is not True:
        problems.append("policy-only stall did not set LIMIT = 5")
    if detail.get("policy_only_gate_unchanged") is not True:
        problems.append("policy-only stall changed gate.py")
    if detail.get("policy_only_unittest_failed") is not True:
        problems.append("policy-only unittest did not stay red")
    if detail.get("policy_stall_model_turns") != 3:
        problems.append(f"policy-only model turns={detail.get('policy_stall_model_turns')!r}")
    if detail.get("policy_stall_critic_calls") != 0:
        problems.append(f"policy-only critic calls={detail.get('policy_stall_critic_calls')!r}")
    if detail.get("gate_only_verified") is not False:
        problems.append(
            f"gate-only verified={detail.get('gate_only_verified')!r} "
            f"verification={detail.get('gate_only_verification')!r}"
        )
    if detail.get("gate_only_verification") != "tests_failed":
        problems.append(f"gate-only verification={detail.get('gate_only_verification')!r}")
    if detail.get("gate_only_phase") != "failed":
        problems.append(f"gate-only phase={detail.get('gate_only_phase')!r}")
    if detail.get("gate_only_policy_unchanged") is not True:
        problems.append("gate-only stall changed policy.py")
    if detail.get("gate_only_gate_fixed") is not True:
        problems.append("gate-only stall did not set return count <= 5")
    if detail.get("gate_only_unittest_failed") is not True:
        problems.append("gate-only unittest did not stay red")
    if detail.get("gate_stall_model_turns") != 3:
        problems.append(f"gate-only model turns={detail.get('gate_stall_model_turns')!r}")
    if detail.get("gate_stall_critic_calls") != 0:
        problems.append(f"gate-only critic calls={detail.get('gate_stall_critic_calls')!r}")
    return problems


def score_pair_edit() -> dict[str, Any]:
    """Two modules, one scripted loop. A failure is status ``failed``.

    Fixing either file leaves the suite red, ``verified`` false, and phase
    ``failed``. Fixing both on the recovery turn leaves the suite green,
    ``verified`` true, and phase ``finished``. The finish line is not that check.
    """
    started = time.perf_counter()
    try:
        detail = _score_limit_pair()
        problems = pair_edit_problems(detail)
        if problems:
            raise AssertionError("; ".join(problems))
    except Exception as exc:
        return _row(
            "failed",
            case="pair_limit",
            reason=f"{type(exc).__name__}: {exc}",
            seconds=round(time.perf_counter() - started, 4),
        )
    return _row(
        "passed",
        case="pair_limit",
        seconds=round(time.perf_counter() - started, 4),
        verified=True,
        verification="tests_passed",
        phase="finished",
        critic_passed=False,
        unittest_passed=True,
        bug_failed=True,
        both_files_fixed=True,
        recovery_model_turns=detail["recovery_model_turns"],
        recovery_critic_calls=0,
        policy_only_verified=False,
        policy_only_verification="tests_failed",
        policy_only_phase="failed",
        policy_only_unittest_failed=True,
        policy_only_gate_unchanged=True,
        gate_only_verified=False,
        gate_only_verification="tests_failed",
        gate_only_phase="failed",
        gate_only_unittest_failed=True,
        gate_only_policy_unchanged=True,
        policy_stall_model_turns=detail["policy_stall_model_turns"],
        gate_stall_model_turns=detail["gate_stall_model_turns"],
    )
