"""Run a file under the linked workspace (VS Code–style Run, not the host shell)."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any

_MAX_OUTPUT = 32_000
_DEFAULT_TIMEOUT = 120.0
_MAX_TIMEOUT = 300.0

# The coding agent may run these. PowerShell, Batch, and Bash stay on the shell runtime.
AGENT_SCRIPT_SUFFIXES = frozenset({".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts"})

_BLOCKED_EXTS = frozenset(
    {
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".com",
        ".scr",
        ".msi",
        ".sys",
        ".bin",
        ".env",
    }
)

_KEEP_ENV = {
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "USERNAME",
    "LANG",
    "LC_ALL",
    "TERM",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "SYSTEMDRIVE",
    "PROGRAMFILES",
    "PROGRAMDATA",
    "LOCALAPPDATA",
    "APPDATA",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "NODE_PATH",
}


def _which(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _python_argv(path: Path, python: str | None = None) -> list[str]:
    if python:
        return [python, str(path)]
    if getattr(sys, "frozen", False):
        py = _which("python", "python3", "py")
        if not py:
            raise FileNotFoundError("Python is not on PATH. Install Python to run .py files.")
        if Path(py).name.lower() in ("py.exe", "py"):
            return [py, "-3", str(path)]
        return [py, str(path)]
    return [sys.executable, str(path)]


def command_for_path(path: Path, *, jail: Path | None = None, python: str | None = None) -> dict[str, Any]:
    """Map a file to argv + runtime label. Does not execute."""
    from tools.code_exec import node_argv

    ext = path.suffix.lower()
    if ext in _BLOCKED_EXTS or path.name.lower() in {".env", ".env.local"}:
        raise ValueError(f"Refusing to run {path.name} (blocked file type).")

    root = Path(jail).resolve() if jail is not None else path.resolve().parent
    if ext in {".py", ".pyw"}:
        argv = _python_argv(path, python)
        return {"argv": argv, "runtime": "Python"}
    if ext in {".js", ".mjs", ".cjs"}:
        return {"argv": node_argv(path, root), "runtime": "Node"}
    if ext in {".ts", ".mts", ".cts"}:
        return {
            "argv": node_argv(path, root, extra=["--experimental-strip-types"]),
            "runtime": "TypeScript",
        }
    if ext == ".ps1":
        exe = _which("pwsh", "powershell")
        if not exe:
            raise FileNotFoundError("PowerShell is not on PATH.")
        return {
            "argv": [exe, "-NoProfile", "-NonInteractive", "-File", str(path)],
            "runtime": "PowerShell",
        }
    if ext in {".sh", ".bash"}:
        bash = _which("bash")
        if not bash:
            raise FileNotFoundError("bash is not on PATH.")
        return {"argv": [bash, str(path)], "runtime": "Bash"}
    if ext == ".rb":
        ruby = _which("ruby")
        if not ruby:
            raise FileNotFoundError("Ruby is not on PATH.")
        return {"argv": [ruby, str(path)], "runtime": "Ruby"}
    if ext == ".go":
        go = _which("go")
        if not go:
            raise FileNotFoundError("Go is not on PATH.")
        return {"argv": [go, "run", str(path)], "runtime": "Go"}
    if ext == ".php":
        php = _which("php")
        if not php:
            raise FileNotFoundError("PHP is not on PATH.")
        return {"argv": [php, str(path)], "runtime": "PHP"}
    if ext == ".pl":
        perl = _which("perl")
        if not perl:
            raise FileNotFoundError("Perl is not on PATH.")
        return {"argv": [perl, str(path)], "runtime": "Perl"}
    if ext == ".lua":
        lua = _which("lua", "luajit")
        if not lua:
            raise FileNotFoundError("Lua is not on PATH.")
        return {"argv": [lua, str(path)], "runtime": "Lua"}
    if ext in {".r", ".R"}:
        rscript = _which("Rscript")
        if not rscript:
            raise FileNotFoundError("Rscript is not on PATH.")
        return {"argv": [rscript, str(path)], "runtime": "R"}
    if ext in {".bat", ".cmd"}:
        comspec = os.environ.get("COMSPEC") or _which("cmd") or "cmd.exe"
        return {"argv": [comspec, "/c", str(path)], "runtime": "Batch"}

    raise ValueError(
        f"No Run command for {ext or 'this'} files. Open a Python, JavaScript, PowerShell, or similar script."
    )


def _clip(text: str | None) -> str:
    s = text or ""
    if len(s) <= _MAX_OUTPUT:
        return s
    return s[:_MAX_OUTPUT] + f"\n… truncated ({len(s)} chars)"


def _child_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku in _KEEP_ENV or ku.startswith("PROCESSOR_") or ku.startswith("LC_") or ku.startswith("PROGRAMFILES"):
            env[k] = v
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _display_command(argv: list[str], rel_path: str) -> str:
    pretty: list[str] = []
    rel = rel_path.replace("\\", "/")
    base = Path(rel).name
    for a in argv:
        p = Path(a)
        if p.is_absolute() and p.name == base:
            pretty.append(rel)
        else:
            pretty.append(a)
    return " ".join(pretty)


def _fail(error: str, *, display: str = "", runtime: str | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "returncode": -1,
        "stdout": "",
        "stderr": "",
        "error": error,
        "runtime": runtime,
        "display": display,
    }


def run_tree_file(
    root: Path,
    rel_path: str,
    timeout_sec: float | None = None,
    *,
    suffixes: frozenset[str] | None = None,
    python: str | None = None,
    run_id: str | None = None,
    require_job: bool = False,
) -> dict[str, Any]:
    """Run one script with cwd at root. suffixes limits the coding agent to Python and JavaScript."""
    from runtime.gateway import check_effect
    from tools.workspace_io import resolve_under_root

    blocked = check_effect("host_exec", source="workspace_run")
    if blocked:
        return _fail(str(blocked.get("error") or "Host execution blocked by run mode."))

    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return _fail(f"Workspace path is not a directory: {base}")
    try:
        target = resolve_under_root(rel_path, base)
    except ValueError as e:
        return _fail(str(e))
    if suffixes is not None and target.suffix.lower() not in suffixes:
        return _fail(
            f"run_file only runs Python or JavaScript ({target.name}). "
            "Shell scripts stay on the shell step."
        )
    if not target.is_file():
        return _fail(f"File not found: {rel_path}")
    try:
        if python is None and target.suffix.lower() in {".py", ".pyw"}:
            # QA-61: repo code needs the checkout's own venv (its deps), not Prometheus's.
            try:
                from tools.diagnostics import project_python

                python = project_python(base)
            except Exception:
                python = None
        spec = command_for_path(target, jail=base, python=python)
    except (ValueError, FileNotFoundError) as e:
        return _fail(str(e))

    argv = spec["argv"]
    runtime = spec["runtime"]
    display = _display_command(argv, rel_path)
    t = _DEFAULT_TIMEOUT if timeout_sec is None else float(timeout_sec)
    t = max(1.0, min(_MAX_TIMEOUT, t))

    # --allow-fs-read is this project. A hard link is an allowed path to another
    # inode. The scratch walk refuses that before Node starts and does not unlink it.
    # Workspace Run does not enter the junk directories a tree walk already skips.
    # The scratch call does not pass that set. A name under a skipped directory
    # is not scanned.
    if runtime in {"Node", "TypeScript"}:
        from tools.code_exec import _javascript_scratch_hard_link
        from tools.workspace_io import _SKIP_DIR_NAMES

        refused = _javascript_scratch_hard_link(base, skip_dir_names=_SKIP_DIR_NAMES)
        if refused:
            return _fail(refused, display=display, runtime=runtime)

    # The Python runtime is the normal interpreter. There is no Node jail. The
    # same walk refuses a hard link before that process starts and does not
    # unlink it. Junk directories stay skipped. The scratch call omits that set.
    if runtime == "Python":
        from tools.code_exec import _javascript_scratch_hard_link
        from tools.workspace_io import _SKIP_DIR_NAMES

        refused = _javascript_scratch_hard_link(base, skip_dir_names=_SKIP_DIR_NAMES)
        if refused:
            return _fail(refused, display=display, runtime=runtime)

    # PowerShell and Bash are host processes in this function. A hard link is
    # another name for a file outside the project. The same walk refuses that
    # before the process starts and does not unlink it. Junk directories stay
    # skipped. The scratch call omits that set.
    if runtime in {"PowerShell", "Bash"}:
        from tools.code_exec import _javascript_scratch_hard_link
        from tools.workspace_io import _SKIP_DIR_NAMES

        refused = _javascript_scratch_hard_link(base, skip_dir_names=_SKIP_DIR_NAMES)
        if refused:
            return _fail(refused, display=display, runtime=runtime)

    # Batch is the host cmd.exe. A hard link is another name for a file outside
    # the project. The same walk refuses that before cmd starts and does not
    # unlink it. .bat and .cmd share this runtime. Junk directories stay
    # skipped. The scratch call omits that set.
    if runtime == "Batch":
        from tools.code_exec import _javascript_scratch_hard_link
        from tools.workspace_io import _SKIP_DIR_NAMES

        refused = _javascript_scratch_hard_link(base, skip_dir_names=_SKIP_DIR_NAMES)
        if refused:
            return _fail(refused, display=display, runtime=runtime)

    from tools.code_exec import spawn_limited

    spawned = spawn_limited(
        argv,
        cwd=base,
        env=_child_env(),
        timeout_sec=t,
        run_id=run_id,
        require_job=require_job,
    )
    if spawned.get("containment") == "blocked":
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": str(spawned.get("error") or "The process job could not be assigned."),
            "runtime": runtime,
            "display": display,
            "containment": "blocked",
            "path": rel_path.replace("\\", "/").lstrip("/"),
        }
    if spawned.get("timed_out"):
        return {
            "ok": False,
            "returncode": -1,
            "stdout": _clip(spawned.get("stdout")),
            "stderr": _clip(spawned.get("stderr")),
            "error": f"Timed out after {int(t)}s.",
            "runtime": runtime,
            "display": display,
            "timed_out": True,
        }
    if spawned.get("error") and spawned.get("returncode") == -1 and not spawned.get("ok"):
        err = str(spawned.get("error") or "")
        if "FileNotFoundError" in err or "not found" in err.lower():
            err = f"Interpreter not found: {err}"
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": err,
            "runtime": runtime,
            "display": display,
        }

    code = int(spawned.get("returncode") if spawned.get("returncode") is not None else -1)
    stderr = spawned.get("stderr") or ""
    return {
        "ok": code == 0,
        "returncode": code,
        "stdout": _clip(spawned.get("stdout")),
        "stderr": _clip(stderr),
        "error": None if code == 0 else (stderr.strip() or f"Exited with code {code}."),
        "runtime": runtime,
        "display": display,
        "path": rel_path.replace("\\", "/").lstrip("/"),
        "elapsed_ms": None,
    }


def run_workspace_file(
    rel_path: str,
    timeout_sec: float | None = None,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Execute one workspace file under the linked root. Does not require host shell.

    A missing ``run_id`` is not a stop. The IDE route passes the id Stop cancels.
    """
    from tools.workspace_io import get_workspace_root

    try:
        raw = get_workspace_root()
        if not raw:
            raise ValueError("No workspace folder is linked.")
        root = Path(raw).expanduser().resolve()
    except ValueError as e:
        return _fail(str(e))
    if not root.is_dir():
        return _fail(f"Workspace path is not a directory: {root}")
    return run_tree_file(root, rel_path, timeout_sec, run_id=run_id)
