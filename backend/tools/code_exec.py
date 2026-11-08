"""
One process spawner for the coding sandbox and workspace Run.

Python snippets still go through the restricted worker in python_sandbox.py.
JavaScript goes through Node's permission model (filesystem jail, no network,
no child processes). Other interpreters are rejected.

On Windows the child is placed in a Job Object with KILL_ON_JOB_CLOSE so the
process tree dies when the job handle closes. That is process lifetime, not
a filesystem or network sandbox.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Optional

MAX_CODE_BYTES = 100_000
DEFAULT_TIMEOUT_SEC = 15.0
MAX_TIMEOUT_SEC = 60.0
MAX_OUTPUT_CHARS = 32_000

# Languages the coding agent may execute. python -> restricted worker.
# javascript -> node --permission, only when `node` is on PATH.
_LANGUAGE_ALIASES = {
    "python": "python",
    "py": "python",
    "javascript": "javascript",
    "js": "javascript",
    "node": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
}

# Present on a typical Windows host, and intentionally not a coding-sandbox
# interpreter. Shell scripts stay on the shell agent / explicit workspace Run.
_DENIED_INTERPRETERS = frozenset(
    {
        "powershell",
        "pwsh",
        "cmd",
        "bat",
        "batch",
        "bash",
        "sh",
        "exe",
        "com",
        "ruby",
        "perl",
        "php",
        "go",
        "lua",
        "r",
        "rscript",
        "deno",
        "bun",
        "dotnet",
    }
)

_JOB_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _IOCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimit),
            ("IoInfo", _IOCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
else:
    _kernel32 = None
    _ExtendedLimit = None  # type: ignore[misc, assignment]


def clamp_timeout(timeout_sec: float, *, default: float = DEFAULT_TIMEOUT_SEC, maximum: float = MAX_TIMEOUT_SEC) -> float:
    try:
        t = float(timeout_sec)
    except (TypeError, ValueError):
        t = default
    return max(1.0, min(t, maximum))


def normalize_language(language: str | None) -> str:
    return (language or "python").strip().lower()


def language_allowed(language: str | None) -> str | None:
    """Return the canonical language, or None when the interpreter is refused."""
    lang = normalize_language(language)
    if not lang or lang in _DENIED_INTERPRETERS:
        return None
    return _LANGUAGE_ALIASES.get(lang)


def reject_escape(filename: str | None) -> None:
    """Raise ValueError when a relative script name leaves the jail."""
    if filename is None:
        return
    raw = str(filename).strip().replace("\\", "/")
    if not raw or raw.startswith("/") or raw.startswith("~"):
        raise ValueError("path escapes the sandbox directory")
    if ":" in raw:
        raise ValueError("path escapes the sandbox directory")
    parts = Path(raw).parts
    if not parts or ".." in parts:
        raise ValueError("path escapes the sandbox directory")


def resolve_inside(root: Path, relative: str) -> Path:
    """Resolve relative under root. Raises ValueError on escape."""
    reject_escape(relative)
    base = Path(root).resolve()
    target = (base / relative).resolve()
    target.relative_to(base)
    return target


def _minimal_env(scratch: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PATHEXT": os.environ.get("PATHEXT", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "WINDIR": os.environ.get("WINDIR", ""),
        "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", ""),
        "TEMP": str(scratch),
        "TMP": str(scratch),
        "LANG": os.environ.get("LANG", "C"),
    }
    return {k: v for k, v in env.items() if v}


def node_executable() -> str | None:
    return shutil.which("node")


def node_argv(script: Path, jail: Path, extra: list[str] | None = None) -> list[str]:
    """
    Node with the permission system enabled.

    Filesystem read/write are limited to jail. Network and child processes
    stay denied because --allow-net and --allow-child-process are omitted.
    """
    node = node_executable()
    if not node:
        raise FileNotFoundError("Node.js is not on PATH. Install Node to run JavaScript.")
    jail_s = str(Path(jail).resolve())
    script_s = str(Path(script).resolve())
    argv = [
        node,
        "--permission",
        f"--allow-fs-read={jail_s}",
        f"--allow-fs-write={jail_s}",
    ]
    if extra:
        argv.extend(extra)
    argv.append(script_s)
    return argv


def _open_kill_job():
    if _kernel32 is None or _ExtendedLimit is None:
        return None
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _ExtendedLimit()
    info.BasicLimitInformation.LimitFlags = _JOB_LIMIT_KILL_ON_JOB_CLOSE
    ok = _kernel32.SetInformationJobObject(
        job,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        _kernel32.CloseHandle(job)
        return None
    return job


def _assign_job(job, proc: subprocess.Popen) -> bool:
    if not job or _kernel32 is None:
        return False
    try:
        handle = getattr(proc, "_handle", None)
        if handle is None:
            return False
        return bool(_kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(int(handle))))
    except Exception:
        return False


def _close_job(job) -> None:
    if job and _kernel32 is not None:
        try:
            _kernel32.CloseHandle(job)
        except Exception:
            pass


def _kill_proc(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=2)
    except Exception:
        pass


def _cancelled(run_id: Optional[str]) -> bool:
    if not run_id:
        return False
    try:
        from agents.run_control import is_cancelled

        return bool(is_cancelled(run_id))
    except Exception:
        return False


def _stopped_spawn_reason(run_id: Optional[str]) -> Optional[str]:
    """Why this spawn must not start, or None when it may.

    An explicit run id and the current run are both checked. No id at all is
    not a stop: the user sandbox, workspace Run, and tests pass none.
    """
    ids: list[str] = []
    if run_id:
        ids.append(run_id)
    try:
        from agents.run_control import current_run_id, stop_reason

        current = current_run_id()
        if current and current not in ids:
            ids.append(current)
        for rid in ids:
            halt = stop_reason(rid)
            if halt:
                return halt
    except Exception:
        return None
    return None


def spawn_limited(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_sec: float,
    stdin_text: str | None = None,
    run_id: Optional[str] = None,
    max_output: int = 2_000_000,
) -> dict[str, Any]:
    """
    Run argv with cwd, a stripped env supplied by the caller, and a timeout.

    Stdout and stderr are kept up to max_output characters. The rest is discarded
    so a long print cannot fill memory, and the kept text ends with a truncated note.
    """
    from tools.win_subprocess import popen_hidden

    halt = _stopped_spawn_reason(run_id)
    if halt:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": halt,
            "containment": "none",
        }
    job = _open_kill_job()
    containment = "job" if job else "subprocess"
    proc: subprocess.Popen | None = None
    try:
        proc = popen_hidden(
            argv,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=str(cwd),
        )
        if job and not _assign_job(job, proc):
            containment = "subprocess"
            _close_job(job)
            job = None
        if stdin_text is not None and proc.stdin is not None:
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except Exception:
                pass
        deadline = time.monotonic() + float(timeout_sec)
        limit = max(1, int(max_output))
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        truncated = {"stdout": False, "stderr": False}

        def _read_capped(stream, sink: list[str], flag: str) -> None:
            if stream is None:
                return
            total = 0
            try:
                while True:
                    block = stream.read(8192)
                    if not block:
                        break
                    if total < limit:
                        room = limit - total
                        sink.append(block[:room])
                        total += min(len(block), room)
                        if len(block) > room:
                            truncated[flag] = True
                    else:
                        truncated[flag] = True
                    if truncated[flag]:
                        while stream.read(8192):
                            pass
                        break
            except Exception:
                return

        import threading

        out_thread = threading.Thread(target=_read_capped, args=(proc.stdout, stdout_parts, "stdout"), daemon=True)
        err_thread = threading.Thread(target=_read_capped, args=(proc.stderr, stderr_parts, "stderr"), daemon=True)
        out_thread.start()
        err_thread.start()
        try:
            while proc.poll() is None:
                if _cancelled(run_id):
                    _kill_proc(proc)
                    return {
                        "ok": False,
                        "error": "Stopped by user.",
                        "stdout": "",
                        "stderr": "",
                        "returncode": -1,
                        "timed_out": False,
                        "cancelled": True,
                        "containment": containment,
                    }
                if time.monotonic() >= deadline:
                    _kill_proc(proc)
                    return {
                        "ok": False,
                        "error": f"timeout after {timeout_sec}s",
                        "stdout": "",
                        "stderr": "",
                        "returncode": -1,
                        "timed_out": True,
                        "cancelled": False,
                        "containment": containment,
                    }
                time.sleep(0.05)
        except Exception as e:
            _kill_proc(proc)
            return {
                "ok": False,
                "error": f"subprocess failed: {type(e).__name__}: {e}",
                "stdout": "",
                "stderr": "",
                "returncode": -1,
                "timed_out": False,
                "cancelled": False,
                "containment": containment,
            }
        out_thread.join(timeout=2)
        err_thread.join(timeout=2)
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

        def _bounded(parts: list[str], hit: bool) -> str:
            text = "".join(parts)
            if not hit:
                return text
            marker = "\n…[truncated]…"
            keep = max(0, limit - len(marker))
            return text[:keep] + marker

        stdout = _bounded(stdout_parts, truncated["stdout"])
        stderr = _bounded(stderr_parts, truncated["stderr"])
        code = int(proc.returncode if proc.returncode is not None else -1)
        return {
            "ok": code == 0,
            "stdout": stdout,
            "stderr": stderr,
            "returncode": code,
            "error": None if code == 0 else (stderr or "").strip() or f"exited with code {code}",
            "timed_out": False,
            "cancelled": False,
            "containment": containment,
        }
    except Exception as e:
        if proc is not None:
            _kill_proc(proc)
        return {
            "ok": False,
            "error": f"subprocess failed: {type(e).__name__}: {e}",
            "stdout": "",
            "stderr": "",
            "returncode": -1,
            "timed_out": False,
            "cancelled": False,
            "containment": containment,
        }
    finally:
        _close_job(job)


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n… truncated ({len(text)} chars)"


def run_sandboxed_code(
    language: str | None,
    code: str,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    *,
    run_id: Optional[str] = None,
    filename: str | None = None,
    office_dest: str | Path | None = None,
) -> dict[str, Any]:
    """
    Execute one snippet.

    Python uses the restricted worker (import allowlist, plot path).
    JavaScript uses Node's permission model inside a fresh directory.
    """
    text = (code or "").strip()
    if not text:
        return {"ok": False, "error": "no code provided"}
    if len(text.encode("utf-8")) > MAX_CODE_BYTES:
        return {"ok": False, "error": f"code exceeds {MAX_CODE_BYTES} bytes"}

    try:
        reject_escape(filename)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "language": normalize_language(language)}

    canonical = language_allowed(language)
    if canonical is None:
        shown = normalize_language(language) or language
        return {
            "ok": False,
            "error": f"interpreter {shown!r} is not allowed",
            "language": normalize_language(language),
        }

    t = clamp_timeout(timeout_sec)
    if canonical == "python":
        from tools.python_sandbox import run_sandboxed_python

        return run_sandboxed_python(
            text,
            timeout_sec=t,
            run_id=run_id,
            office_dest=Path(office_dest) if office_dest else None,
        )

    if not node_executable():
        return {
            "ok": False,
            "error": "Node.js is not on PATH. Install Node to run JavaScript.",
            "language": "javascript",
            "runtime": "Node",
        }

    name = filename or "main.js"
    scratch = Path(tempfile.mkdtemp(prefix="prometheus-sandbox-"))
    office_reports: list[dict[str, Any]] = []
    try:
        try:
            script = resolve_inside(scratch, name)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "language": "javascript"}
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(text, encoding="utf-8")
        spawned = spawn_limited(
            node_argv(script, scratch),
            cwd=scratch,
            env=_minimal_env(scratch),
            timeout_sec=t,
            run_id=run_id,
        )
        from tools.office_check import harvest_office_files

        office_reports = harvest_office_files(scratch, office_dest)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    stdout = _clip(spawned.get("stdout") or "")
    stderr = _clip(spawned.get("stderr") or "")
    result = {
        "ok": bool(spawned.get("ok")),
        "stdout": stdout,
        "stderr": stderr,
        "returncode": spawned.get("returncode", -1),
        "language": "javascript",
        "runtime": "Node",
        "network": False,
        "containment": spawned.get("containment") or "subprocess",
    }
    if spawned.get("error") and not spawned.get("ok"):
        result["error"] = spawned.get("error")
    from tools.office_check import merge_office_checks

    return merge_office_checks(result, office_reports)
