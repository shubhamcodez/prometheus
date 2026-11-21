"""One entry for a coding-agent script run. No new process sandbox."""
from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

_STDOUT_CAP = 8_000
_STDERR_CAP = 4_000


class ScriptRequest(BaseModel):
    """A script inside one workspace. argv is optional; rel_path is the script."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    cwd: str
    rel_path: str = ""
    argv: list[str] = Field(default_factory=list)
    timeout_sec: float = 45


class ScriptResult(BaseModel):
    """What the run returned. stdout and stderr are capped."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    status: str
    cwd: str
    rel_path: str = ""
    argv: list[str] = Field(default_factory=list)
    timeout_sec: float = 45
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    failure_category: str = ""


def _clip(text: object, limit: int) -> str:
    raw = str(text or "")
    if len(raw) <= limit:
        return raw
    return raw[:limit] + "\n… truncated"


def _inside(root: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def script_target(root: Path, rel_path: str) -> Optional[Path]:
    """The script file, or None when the path leaves the workspace."""
    from coding_v2.patches import path_leaves_workspace

    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw or path_leaves_workspace(rel_path):
        return None
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        return None
    try:
        base = root.resolve()
        if not base.is_dir():
            return None
        target = (base / path).resolve()
    except OSError:
        return None
    if not _inside(base, target):
        return None
    return target


def run_script(
    request: ScriptRequest,
    *,
    run_id: str | None = None,
    python: str | None = None,
) -> ScriptResult:
    """Run one workspace script through the existing runner.

    A cwd or script path that escapes the workspace is rejected before a process
    starts. Network permission is not added.
    """
    cwd = (request.cwd or "").strip()
    rel = (request.rel_path or "").strip()
    argv = list(request.argv)
    timeout = float(request.timeout_sec or 45)
    from coding_v2.orchestrator import admit_task_action

    if not admit_task_action("run_script"):
        return ScriptResult(
            status="failed",
            cwd=cwd,
            rel_path=rel.replace("\\", "/"),
            argv=argv,
            timeout_sec=timeout,
            failure_category="spawn_failure",
            stderr="The task budget was exceeded.",
        )
    root = Path(cwd) if cwd else None
    if root is None or not root.is_dir() or script_target(root, rel) is None:
        return ScriptResult(
            status="rejected",
            cwd=cwd,
            rel_path=rel.replace("\\", "/"),
            argv=argv,
            timeout_sec=timeout,
            failure_category="spawn_failure",
        )
    from tools.workspace_run import AGENT_SCRIPT_SUFFIXES, run_tree_file

    ran = run_tree_file(
        root,
        rel,
        timeout_sec=timeout,
        suffixes=AGENT_SCRIPT_SUFFIXES,
        python=python,
        run_id=run_id,
        require_job=True,
    )
    if ran.get("containment") == "blocked":
        return ScriptResult(
            status="blocked",
            cwd=str(root),
            rel_path=rel.replace("\\", "/"),
            argv=argv or [rel.replace("\\", "/")],
            timeout_sec=timeout,
            exit_code=None,
            stdout="",
            stderr=_clip(ran.get("error") or "The process job could not be assigned.", _STDERR_CAP),
            failure_category="spawn_failure",
        )
    from observability.redact import redact_text

    code = ran.get("returncode")
    exit_code = int(code) if isinstance(code, int) else None
    stdout = redact_text(str(ran.get("stdout") or ""), max_len=1_000_000)
    stderr = redact_text(str(ran.get("stderr") or ran.get("error") or ""), max_len=1_000_000)
    started = exit_code not in (None, -1) or bool(stdout or stderr)
    status = "completed" if started else "failed"
    if ran.get("timed_out"):
        category = "timeout"
    elif exit_code in (None, -1) or not ran.get("ok") and exit_code in (None, -1):
        category = "spawn_failure"
    elif exit_code not in (None, 0):
        category = "nonzero_exit"
    else:
        category = ""
    return ScriptResult(
        status=status,
        cwd=str(root),
        rel_path=rel.replace("\\", "/"),
        argv=argv or [rel.replace("\\", "/")],
        timeout_sec=timeout,
        exit_code=exit_code,
        stdout=_clip(stdout, _STDOUT_CAP),
        stderr=_clip(stderr, _STDERR_CAP),
        failure_category=category,
    )


def as_run_record(result: ScriptResult) -> dict:
    """The dict the coding harness already formats."""
    ok = result.status == "completed" and result.exit_code == 0
    return {
        "ok": ok,
        "returncode": result.exit_code if result.exit_code is not None else -1,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "error": None if ok else (result.stderr or result.status),
        "path": result.rel_path,
        "display": result.rel_path,
        "status": result.status,
    }
