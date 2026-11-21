"""Baseline-aware check for one staged candidate. No new process spawner.

The check command is the argv the caller passes. This module does not guess a
package test hook. The live tree is not written; the candidate is applied only
on a temporary copy.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional

from coding_v2.contracts import VerificationReport

_FAIL_LINE = re.compile(
    r"(?m)^(?:FAIL|ERROR):\s+([A-Za-z_][\w]*)|(?:^|\s)FAILED\s+\S*?::([A-Za-z_][\w]*)|^FAILED\s+([A-Za-z_][\w]*)"
)
_INTERPRETERS = frozenset(
    {"python", "python3", "python.exe", "python3.exe", "py", "py.exe"}
)
_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", ".prometheus"})


def verify_candidate(
    root: str | Path,
    staged: dict,
    command: Optional[list[str]],
) -> VerificationReport:
    """Compare the check before the edit with the same check on a temp copy of the candidate."""
    digest = str(staged.get("new_hash") or "").strip().lower()
    payload = staged.get("new_bytes")
    path = str(staged.get("path") or "").replace("\\", "/")
    if staged.get("status") != "staged" or not isinstance(payload, (bytes, bytearray)):
        return _report(False, "failed", digest, ["not_staged"], ["The candidate is not staged."])
    import hashlib

    if hashlib.sha256(bytes(payload)).hexdigest() != digest or not digest:
        return _report(False, "failed", digest, ["digest_mismatch"], ["The staged digest does not match the bytes."])
    base = _workspace(root)
    if base is None or not _inside(base, path):
        return _report(False, "failed", digest, ["path_outside_workspace"], ["That path leaves the workspace."])
    from config import verification_v2_enabled

    if not verification_v2_enabled():
        report = _report(
            False,
            "inconclusive",
            digest,
            ["baseline_skipped"],
            ["Baseline check skipped."],
        )
        _remember(report)
        return report
    argv = [str(part) for part in (command or []) if str(part).strip()]
    if not argv:
        report = _report(
            False,
            "inconclusive",
            digest,
            ["no_command"],
            ["No check command was configured."],
        )
        _remember(report)
        return report
    before = _run(base, argv)
    blocked = _blocked(before, digest)
    if blocked is not None:
        _remember(blocked)
        return blocked
    missing = _inconclusive(before)
    if missing:
        report = _report(False, "inconclusive", digest, ["command_inconclusive"], [missing])
        _remember(report)
        return report
    before_fails = _failures(before)
    try:
        after_fails, after_problem = _failures_on_copy(base, path, bytes(payload), argv)
    except OSError as exc:
        report = _report(False, "inconclusive", digest, ["command_inconclusive"], [str(exc)])
        _remember(report)
        return report
    if after_problem == "blocked":
        report = _report(False, "blocked", digest, ["command_blocked"], ["The check could not be contained."])
        _remember(report)
        return report
    if after_problem:
        report = _report(False, "inconclusive", digest, ["command_inconclusive"], [after_problem])
        _remember(report)
        return report
    regressions = sorted(after_fails - before_fails)
    stayed = sorted(after_fails & before_fails)
    if regressions:
        report = _report(
            False,
            "failed",
            digest,
            ["baseline", "new_regression"],
            [f"new: {', '.join(regressions)}"],
        )
        _remember(report)
        return report
    notes = ["No new regression."]
    checks = ["baseline", "no_new_regression"]
    if stayed:
        notes.append("pre-existing: " + ", ".join(stayed))
        checks.append("preexisting")
    report = _report(True, "passed", digest, checks, notes)
    _remember(report)
    return report


def outcome_for_report(report: VerificationReport | dict) -> str:
    """verified only when a baseline check passed. Scope-only pass is unverified."""
    if isinstance(report, VerificationReport):
        status = str(report.status or "").strip().lower()
        checks = list(report.checks or [])
    elif isinstance(report, dict):
        status = str(report.get("status") or "").strip().lower()
        checks = list(report.get("checks") or [])
    else:
        return "unverified"
    if status == "blocked":
        return "blocked"
    if status == "cancelled":
        return "cancelled"
    if status == "conflict":
        return "conflict"
    if status == "passed" and "baseline" in checks:
        from config import verification_v2_enabled

        if not verification_v2_enabled():
            return "unverified"
        return "verified"
    if status == "failed" and ("new_regression" in checks or "assertion_removed" in checks):
        return "failed"
    return "unverified"


def live_verification_report(root: str | Path, staged: dict, command: Optional[list[str]] = None):
    """Scope and assertion checks always run. The baseline command runs only when verification_v2 is on."""
    from config import verification_v2_enabled
    from coding_v2.patches import verify_staged

    scope = verify_staged(root, staged)
    if not scope.passed or not verification_v2_enabled():
        return scope
    argv = [str(part) for part in (command or []) if str(part).strip()]
    if not argv:
        return scope
    baseline = verify_candidate(root, staged, argv)
    if scope.snapshot_id and baseline.snapshot_id != scope.snapshot_id:
        return baseline.model_copy(update={"snapshot_id": scope.snapshot_id})
    return baseline


def _report(passed: bool, status: str, digest: str, checks: list[str], notes: list[str]) -> VerificationReport:
    return VerificationReport(
        passed=passed,
        status=status,
        candidate_digest=digest,
        checks=checks,
        notes=notes,
    )


def _remember(report: VerificationReport) -> None:
    word = outcome_for_report(report)
    if word == "verified":
        return
    try:
        from coding_v2.orchestrator import note_outcome

        note_outcome(word)
    except Exception:
        return


def _workspace(root: str | Path) -> Optional[Path]:
    try:
        base = Path(root).expanduser().resolve()
    except OSError:
        return None
    if not base.is_dir():
        return None
    return base


def _inside(root: Path, rel: str) -> bool:
    raw = (rel or "").strip().replace("\\", "/")
    path = Path(raw)
    if not raw or path.is_absolute() or ".." in path.parts:
        return False
    try:
        (root / path).resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _script_rel(command: list[str]) -> str:
    if not command:
        return ""
    args = list(command)
    head = Path(args[0]).name.lower()
    script = args[1] if head in _INTERPRETERS and len(args) > 1 else args[0]
    text = str(script or "").strip().replace("\\", "/")
    if text.startswith("./"):
        text = text[2:]
    path = Path(text)
    if not text or path.is_absolute() or ".." in path.parts:
        return ""
    return text


def _run(cwd: Path, command: list[str]):
    from coding_v2.commands import ScriptRequest, ScriptResult, run_script

    rel = _script_rel(command)
    if not rel:
        return ScriptResult(status="rejected", cwd=str(cwd), rel_path="", argv=list(command))
    return run_script(
        ScriptRequest(cwd=str(cwd), rel_path=rel, argv=list(command), timeout_sec=60)
    )


def _blocked(result, digest: str) -> Optional[VerificationReport]:
    if getattr(result, "status", "") == "blocked":
        return _report(False, "blocked", digest, ["command_blocked"], ["The check could not be contained."])
    return None


def _inconclusive(result) -> str:
    status = str(getattr(result, "status", "") or "")
    code = getattr(result, "exit_code", None)
    if status == "blocked":
        return ""
    text = f"{getattr(result, 'stdout', '')}\n{getattr(result, 'stderr', '')}".lower()
    cannot_start = any(
        phrase in text
        for phrase in (
            "can't open file",
            "no such file",
            "file not found",
            "the check command could not run",
            "filenotfounderror",
        )
    )
    if cannot_start and code != 0:
        return "The check command could not run."
    if status in {"rejected", "failed"} and code in (None, -1):
        detail = str(getattr(result, "stderr", "") or "").strip()
        return detail or "The check command could not run."
    if status not in {"completed", "failed"}:
        return "The check command could not run."
    return ""


def _failures(result) -> set[str]:
    if getattr(result, "exit_code", None) == 0:
        return set()
    text = f"{getattr(result, 'stdout', '')}\n{getattr(result, 'stderr', '')}"
    names = {group for match in _FAIL_LINE.finditer(text) for group in match.groups() if group}
    if names:
        return names
    code = getattr(result, "exit_code", None)
    if isinstance(code, int) and code not in (0, None, -1):
        return {f"exit:{code}"}
    return {f"exit:{code}"}


def _failures_on_copy(root: Path, rel: str, payload: bytes, command: list[str]) -> tuple[set[str], str]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        dest = Path(tmp) / "tree"
        _copy_tree(root, dest)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        ran = _run(dest, command)
        if getattr(ran, "status", "") == "blocked":
            return set(), "blocked"
        problem = _inconclusive(ran)
        if problem:
            return set(), problem
        return _failures(ran), ""


def _copy_tree(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = [
            name
            for name in dirnames
            if name not in _SKIP_DIRS and not os.path.islink(os.path.join(dirpath, name))
        ]
        rel = os.path.relpath(dirpath, src)
        out = dest if rel == "." else dest / rel
        out.mkdir(parents=True, exist_ok=True)
        for name in filenames:
            src_file = Path(dirpath) / name
            if src_file.is_symlink():
                continue
            shutil.copy2(src_file, out / name)
