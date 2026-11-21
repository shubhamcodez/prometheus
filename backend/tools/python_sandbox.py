"""
Sandboxed Python execution for model/tool use: child process, timeout, restricted builtins.

Other languages go through tools.code_exec.run_sandboxed_code. This module stays
the restricted Python worker client (plots, numpy, pandas, yfinance).

Security: best-effort only; do not expose to untrusted humans without extra isolation (VM, container).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

WORKER = Path(__file__).resolve().parent / "sandbox_worker.py"
MAX_CODE_BYTES = 100_000
DEFAULT_TIMEOUT_SEC = 15.0
MAX_TIMEOUT_SEC = 60.0

_PYTHON_FENCE = re.compile(r"```(?:python|py)\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_JS_FENCE = re.compile(r"```(?:javascript|js|node)\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)

# User must show intent to execute; avoids running random pasted code.
_RUN_TRIGGERS = frozenset(
    {
        "run this",
        "run the",
        "execute this",
        "execute the",
        "run python",
        "python sandbox",
        "in the sandbox",
        "evaluate this",
        "compute with python",
        "calculate with python",
    }
)


def run_sandboxed_python(
    code: str,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    *,
    run_id: Optional[str] = None,
    office_dest: Optional[Path] = None,
) -> dict[str, Any]:
    """
    Execute Python in a subprocess with restricted globals (see sandbox_worker.py).

    Returns a dict with ok, stdout, stderr, and optional error/traceback.
    """
    code = (code or "").strip()
    if not code:
        return {"ok": False, "error": "no code provided"}
    encoded = code.encode("utf-8")
    if len(encoded) > MAX_CODE_BYTES:
        return {"ok": False, "error": f"code exceeds {MAX_CODE_BYTES} bytes"}

    try:
        t = float(timeout_sec)
    except (TypeError, ValueError):
        t = DEFAULT_TIMEOUT_SEC
    t = max(1.0, min(t, MAX_TIMEOUT_SEC))

    frozen = bool(getattr(sys, "frozen", False))
    if not frozen and not WORKER.is_file():
        return {"ok": False, "error": "sandbox_worker.py missing"}

    scratch = tempfile.mkdtemp(prefix="prometheus-sandbox-")
    office_reports: list[dict[str, Any]] = []
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "WINDIR": os.environ.get("WINDIR", ""),
        "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
        "TEMP": scratch,
        "TMP": scratch,
        "LANG": os.environ.get("LANG", "C"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "MPLBACKEND": "Agg",
        "PYTHONNOUSERSITE": "1",
        "PROMETHEUS_SANDBOX": "1",
        "PROMETHEUS_SANDBOX_MAX_OUTPUT": os.environ.get("PROMETHEUS_SANDBOX_MAX_OUTPUT", "1000000"),
    }
    if frozen:
        env["PROMETHEUS_SANDBOX_WORKER"] = "1"
    env = {k: v for k, v in env.items() if v}
    if frozen:
        argv = [sys.executable]
    else:
        # The AppContainer can read the scratch copy. The linked project is not the script.
        local_worker = Path(scratch) / "_prometheus_sandbox_worker.py"
        shutil.copyfile(WORKER, local_worker)
        argv = [sys.executable, str(local_worker)]

    from tools.code_exec import spawn_limited

    try:
        spawned = spawn_limited(
            argv,
            cwd=Path(scratch),
            env=env,
            timeout_sec=t,
            stdin_text=json.dumps({"code": code}),
            run_id=run_id,
            # Stops a fork bomb if the import block is bypassed. Memory stays
            # uncapped so numpy and matplotlib can allocate.
            active_process_limit=32,
            require_job=True,
        )
        from tools.office_check import harvest_office_files

        office_reports = harvest_office_files(scratch, office_dest)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    def _with_office(result: dict[str, Any]) -> dict[str, Any]:
        from tools.office_check import merge_office_checks

        return merge_office_checks(result, office_reports)

    if spawned.get("cancelled") or spawned.get("timed_out"):
        return _with_office({"ok": False, "error": spawned.get("error") or "sandbox failed", "stdout": "", "stderr": ""})
    raw_out = (spawned.get("stdout") or "").strip()
    if not raw_out:
        if spawned.get("error") and spawned.get("returncode") == -1:
            refused = {
                "ok": False,
                "error": spawned.get("error"),
                "stderr": (spawned.get("stderr") or "")[:2000],
                "returncode": -1,
            }
            if spawned.get("containment"):
                refused["containment"] = spawned.get("containment")
            return _with_office(refused)
        err = (spawned.get("stderr") or "").strip()
        return _with_office(
            {
                "ok": False,
                "error": "sandbox produced no output",
                "stderr": err,
                "returncode": spawned.get("returncode", -1),
            }
        )
    try:
        result = json.loads(raw_out.splitlines()[-1])
    except json.JSONDecodeError:
        return _with_office(
            {
                "ok": False,
                "error": "invalid sandbox JSON output",
                "raw_stdout": raw_out[:2000],
                "stderr": (spawned.get("stderr") or "")[:2000],
            }
        )
    if spawned.get("returncode") not in (0, None) and not result.get("ok"):
        result.setdefault("returncode", spawned.get("returncode"))
    return _with_office(result)


def extract_python_fences(text: str) -> list[str]:
    return [m.strip() for m in _PYTHON_FENCE.findall(text or "") if m.strip()]


def extract_javascript_fences(text: str) -> list[str]:
    return [m.strip() for m in _JS_FENCE.findall(text or "") if m.strip()]


def _wants_run(message_lower: str) -> bool:
    if any(tr in message_lower for tr in _RUN_TRIGGERS):
        return True
    if "python" in message_lower and (
        "run " in message_lower or "execute" in message_lower or "evaluate" in message_lower
    ):
        return True
    return False


def try_python_sandbox_tool(message: str) -> Optional[tuple[str, dict[str, Any]]]:
    """
    If the user clearly asked to run a ```python or ```javascript fence, execute it in the coding sandbox.

    Returns (system_block, tool_used) or None.
    """
    text = message or ""
    if not text.strip():
        return None
    lower = text.lower()
    if not _wants_run(lower):
        return None
    py_blocks = extract_python_fences(text)
    js_blocks = [] if py_blocks else extract_javascript_fences(text)
    if py_blocks:
        code = "\n\n".join(py_blocks)
        result = run_sandboxed_python(code)
        label = "PYTHON"
    elif js_blocks:
        from tools.code_exec import run_sandboxed_code

        code = "\n\n".join(js_blocks)
        result = run_sandboxed_code("javascript", code)
        label = "JAVASCRIPT"
    else:
        return None
    from canonical_json import canonical_json
    from observability.redact import redact_for_model

    summary = redact_for_model(canonical_json(result), 8000)
    if result.get("ok"):
        block = (
            f"SANDBOXED {label} RESULT (use this in your answer; stdout is the program output):\n"
            f"{summary}"
        )
    else:
        block = (
            f"SANDBOXED {label} RUN FAILED (explain briefly to the user):\n"
            f"{summary}"
        )
    tool_used = {
        "name": "python_sandbox",
        "input": code[:2000] + ("…" if len(code) > 2000 else ""),
        "result": summary[:8000],
    }
    return block, tool_used
