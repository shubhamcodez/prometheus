"""
Host shell execution for the shell agent (enabled by default — dangerous).

Shell is **on** unless explicitly turned off with `PROMETHEUS_ENABLE_SHELL=0` / `false`, or
`PROMETHEUS_DISABLE_SHELL=1`. Commands run under a configurable
working directory (default: <data>/prometheus-shell-work). On Windows, uses Git Bash when it is a real
bash, otherwise PowerShell. The System32 WSL stub is not used. Override with PROMETHEUS_SHELL=bash|powershell|sh.

This is NOT a security boundary. Anyone who can reach the API can wipe data.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def _getenv(*keys: str) -> str:
    for k in keys:
        v = os.environ.get(k)
        if v is not None and str(v).strip() != "":
            return str(v)
    return ""


def is_shell_enabled() -> bool:
    """On in repo/dev. Off in a packaged install until Settings or PROMETHEUS_ENABLE_SHELL=1."""
    d = _getenv("PROMETHEUS_DISABLE_SHELL").strip().lower()
    if d in ("1", "true", "yes", "on"):
        return False
    v = _getenv("PROMETHEUS_ENABLE_SHELL").strip().lower()
    if v in ("0", "false", "no", "off", "disabled"):
        return False
    if v in ("1", "true", "yes", "on"):
        return True
    try:
        from config import get_shell_enabled_pref, is_packaged

        if is_packaged():
            return get_shell_enabled_pref()
    except Exception:
        if os.environ.get("PROMETHEUS_PACKAGED", "").strip().lower() in ("1", "true", "yes", "on"):
            return False
    return True


def get_shell_workdir() -> Path:
    raw = _getenv("PROMETHEUS_SHELL_WORKDIR").strip()
    if raw:
        p = Path(raw).expanduser()
    else:
        try:
            from config import data_root

            p = data_root() / "prometheus-shell-work"
        except Exception:
            p = Path(__file__).resolve().parents[2] / "user_data" / "prometheus-shell-work"
    return p.resolve()


def ensure_shell_workdir() -> Path:
    wd = get_shell_workdir()
    wd.mkdir(parents=True, exist_ok=True)
    return wd


def shell_runtime_label() -> str:
    """Short description for LLM prompts."""
    mode = _resolve_shell_mode()
    from tools.coding_scope import coding_shell_cwd

    wd = coding_shell_cwd() or get_shell_workdir()
    plat = "Windows" if sys.platform == "win32" else "Unix"
    return f"{plat}, backend={mode}, cwd={wd}"


def _bash_path() -> str:
    """A real bash. The Windows System32 WSL stub exits before it can run a command."""
    bash = shutil.which("bash") or ""
    if sys.platform == "win32" and "system32" in bash.replace("/", "\\").lower():
        return ""
    return bash


def _powershell_argv() -> tuple[str, list[str]]:
    forced = _getenv("PROMETHEUS_SHELL").strip().lower()
    mode = "pwsh" if forced == "pwsh" else "powershell"
    exe = shutil.which("pwsh" if mode == "pwsh" else "powershell") or mode
    setup = (
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; "
        "$OutputEncoding = [Console]::OutputEncoding"
    )
    return mode, [exe, "-NoLogo", "-NoProfile", "-NoExit", "-Command", setup]


def _interactive_argv() -> tuple[str, list[str]]:
    """A shell that stays open. On Windows, skip the WSL bash stub and use PowerShell."""
    forced = _getenv("PROMETHEUS_SHELL").strip().lower()
    if forced in ("powershell", "pwsh") or (sys.platform == "win32" and forced not in ("bash", "sh")):
        return _powershell_argv()
    bash = _bash_path()
    if bash:
        return "bash", [bash, "--noprofile", "--norc"]
    if forced == "bash" and sys.platform == "win32":
        return _powershell_argv()
    return "sh", [shutil.which("sh") or "sh"]


def _resolve_shell_mode() -> str:
    v = _getenv("PROMETHEUS_SHELL").strip().lower()
    if v in ("powershell", "pwsh", "sh"):
        return v
    if v == "bash":
        if _bash_path():
            return "bash"
        return "powershell" if sys.platform == "win32" else "bash"
    if _bash_path():
        return "bash"
    if sys.platform == "win32":
        return "powershell"
    return "sh"


def _clip(text: str | None, max_len: int) -> str:
    if not text:
        return ""
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 20] + "\n…[truncated]…"


# Minimal guardrails — not sufficient for untrusted users.
_BLOCKED_PATTERNS = [
    re.compile(r"rm\s+(-[rfFR]+\s+)+/(?:\s|$)", re.I),  # rm -rf / ...
    re.compile(r"rm\s+(-[rfFR]+\s+)+\*", re.I),
    re.compile(r":\s*\(\)\s*\{", re.I),  # fork bomb
    re.compile(r"\bdd\b.*\bif\s*=\s*/dev/", re.I),
    re.compile(r"\bmkfs\.", re.I),
    re.compile(r"\\\.\\", re.I),  # Windows device paths
    re.compile(r"\bformat\.?\s+[a-z]\s*:", re.I),
    re.compile(r"Invoke-WebRequest.*-OutFile", re.I),
    re.compile(r"\bcurl\b.*\|\s*(iex|invoke-expression)", re.I),
    re.compile(r"iwr\s+.+\|\s*iex", re.I),
    re.compile(r"-enc(?:odedcommand)?\s+", re.I),
    re.compile(r"\bstop-computer\b", re.I),
    re.compile(r"\bshutdown\b", re.I),
    re.compile(r"rd\s+/s", re.I),
]

_BLOCKED_SUBSTRINGS = [
    "rm -rf / ",
    "rm -rf /*",
    "rm -fr /",
    "rm -rf /\t",
    "del /f /s /q c:\\",
    "remove-item -recurse -force c:\\windows",
]


def why_command_blocked(command: str) -> str | None:
    """Return a short reason if the command is refused, else None."""
    cmd = (command or "").strip()
    if not cmd:
        return "empty command"
    if len(cmd) > 8000:
        return "command too long"
    low = cmd.lower()
    for sub in _BLOCKED_SUBSTRINGS:
        if sub in low:
            return f"blocked pattern ({sub[:40]!r})"
    for rx in _BLOCKED_PATTERNS:
        if rx.search(cmd):
            return "blocked pattern (high-risk shell construct)"
    try:
        from tools.agentignore import command_deny_reason

        root = None
        try:
            from config import get_workspace_root

            raw = (get_workspace_root() or "").strip()
            if raw:
                root = Path(raw)
        except Exception:
            root = None
        secret = command_deny_reason(cmd, root=root)
        if secret:
            return secret
    except Exception:
        pass
    return None


def _kill_proc(proc: subprocess.Popen) -> None:
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream:
                stream.close()
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=2)
    except Exception:
        pass


def run_shell_command(
    command: str,
    timeout_sec: float | None = None,
    *,
    run_id: str | None = None,
) -> dict:
    """
    Run one command in the configured shell under PROMETHEUS_SHELL_WORKDIR.
    Returns dict: ok, returncode, stdout, stderr, error (optional), shell (mode).
    """
    if not is_shell_enabled():
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": "Shell tool disabled (PROMETHEUS_ENABLE_SHELL=0 or PROMETHEUS_DISABLE_SHELL=1).",
            "shell": None,
        }

    reason = why_command_blocked(command)
    if reason:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": f"Command blocked: {reason}",
            "shell": _resolve_shell_mode(),
        }
    from tools.coding_scope import coding_shell_cwd, shell_outside_reason

    outside = shell_outside_reason(command)
    if outside:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": outside,
            "shell": _resolve_shell_mode(),
        }

    cwd = coding_shell_cwd() or ensure_shell_workdir()
    mode = _resolve_shell_mode()
    t = timeout_sec if timeout_sec is not None else float(
        _getenv("PROMETHEUS_SHELL_TIMEOUT") or "120"
    )
    max_out = int(_getenv("PROMETHEUS_SHELL_MAX_OUTPUT") or "32000")
    _KEEP = {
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
    }
    env = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku in _KEEP or ku.startswith("PROCESSOR_") or ku.startswith("LC_") or ku.startswith("PROGRAMFILES"):
            env[k] = v

    if mode in ("powershell", "pwsh"):
        exe = shutil.which("pwsh" if mode == "pwsh" else "powershell") or (
            "pwsh" if mode == "pwsh" else "powershell"
        )
        argv = [exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", command]
    elif mode == "bash":
        bash = shutil.which("bash") or "bash"
        argv = [bash, "-lc", command]
    else:
        exe = shutil.which("sh") or "/bin/sh"
        argv = [exe, "-c", command]

    try:
        from tools.win_subprocess import popen_hidden

        proc = popen_hidden(
            argv,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
    except FileNotFoundError as e:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": f"shell not found: {e}",
            "shell": mode,
        }
    except Exception as e:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": str(e),
            "shell": mode,
        }

    deadline = time.monotonic() + max(1.0, float(t))
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    truncated = {"stdout": False, "stderr": False}

    def _read_capped(stream, limit: int, sink: list[str], flag: str) -> None:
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

    out_thread = threading.Thread(
        target=_read_capped, args=(proc.stdout, max_out, stdout_parts, "stdout"), daemon=True
    )
    err_thread = threading.Thread(
        target=_read_capped, args=(proc.stderr, max_out, stderr_parts, "stderr"), daemon=True
    )
    out_thread.start()
    err_thread.start()
    try:
        while proc.poll() is None:
            if run_id:
                try:
                    from agents.run_control import is_cancelled

                    if is_cancelled(run_id):
                        _kill_proc(proc)
                        return {
                            "ok": False,
                            "returncode": -1,
                            "stdout": "",
                            "stderr": "",
                            "error": "Stopped by user.",
                            "shell": mode,
                        }
                except Exception:
                    pass
            if time.monotonic() >= deadline:
                _kill_proc(proc)
                return {
                    "ok": False,
                    "returncode": -1,
                    "stdout": "",
                    "stderr": "[timeout]",
                    "error": f"timeout after {t}s",
                    "shell": mode,
                }
            time.sleep(0.2)
    except Exception as e:
        _kill_proc(proc)
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": str(e),
            "shell": mode,
        }
    out_thread.join(timeout=2)
    err_thread.join(timeout=2)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass

    def _bounded(parts: list[str], hit: bool) -> str:
        text = "".join(parts)
        if hit:
            marker = "\n…[truncated]…"
            keep = max(0, max_out - len(marker))
            return (text[:keep] + marker).strip()
        return _clip(text, max_out)

    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": _bounded(stdout_parts, truncated["stdout"]),
        "stderr": _bounded(stderr_parts, truncated["stderr"]),
        "shell": mode,
    }


class _ShellSession:
    _LINE_MAX = 4000

    def __init__(self, proc: subprocess.Popen, shell: str) -> None:
        import threading

        self.proc = proc
        self.shell = shell
        self.lines: list[str] = []
        self._lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        stdout = self.proc.stdout
        if not stdout:
            return
        limit = self._LINE_MAX
        while True:
            try:
                line = stdout.readline(limit)
            except Exception:
                return
            if not line:
                return
            if not line.endswith(b"\n") and len(line) >= limit:
                try:
                    while True:
                        more = stdout.readline(limit)
                        if not more or more.endswith(b"\n"):
                            break
                except Exception:
                    return
                text = line.decode("utf-8", errors="replace") + "…\n"
            else:
                text = line.decode("utf-8", errors="replace")
            with self._lock:
                self.lines.append(text)
                del self.lines[:-200]

    def write(self, command: str, timeout: float = 8.0) -> str:
        """Send one line to the same process and wait until that process prints the sentinel."""
        import secrets

        if not self.proc.stdin:
            return ""
        marker = f"__PROM_{secrets.token_hex(4)}__"
        if self.shell == "powershell":
            trailer = f"Write-Output '{marker}'"
        else:
            trailer = f"printf '%s\\n' '{marker}'"
        payload = command.rstrip("\n") + "\n" + trailer + "\n"
        with self._lock:
            before = len(self.lines)
        self.proc.stdin.write(payload.encode("utf-8"))
        self.proc.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                chunk = "".join(self.lines[before:])
            if marker in chunk or self.proc.poll() is not None:
                break
            time.sleep(0.05)
        with self._lock:
            chunk = "".join(self.lines[before:])
        kept = [line for line in chunk.splitlines() if line.strip() != marker]
        return "\n".join(kept).strip()

    def output(self) -> str:
        with self._lock:
            return "".join(self.lines)


_SESSIONS: dict[str, _ShellSession] = {}
_SESSION_MAX = 4


def _make_room() -> None:
    """Stop exited shells, then the oldest live shell, so sessions cannot pile up."""
    for sid, session in list(_SESSIONS.items()):
        if session.proc.poll() is not None:
            stop_shell_session(sid)
    while len(_SESSIONS) >= _SESSION_MAX:
        stop_shell_session(next(iter(_SESSIONS)))


def start_shell_session() -> dict:
    """Keep a shell process open so later writes are the next lines, not new processes."""
    if not is_shell_enabled():
        return {"ok": False, "error": "Shell tool disabled."}
    import secrets

    from tools.win_subprocess import popen_hidden

    mode, cmd = _interactive_argv()
    _make_room()
    from tools.coding_scope import coding_shell_cwd

    proc = popen_hidden(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=str(coding_shell_cwd() or ensure_shell_workdir()),
    )
    sid = secrets.token_hex(4)
    _SESSIONS[sid] = _ShellSession(proc, mode)
    return {"ok": True, "id": sid, "shell": mode}


def write_shell_session(session_id: str, command: str) -> dict:
    session = _SESSIONS.get(session_id)
    if session is None:
        return {"ok": False, "error": "unknown shell session"}
    reason = why_command_blocked(command)
    if reason:
        return {"ok": False, "error": f"Command blocked: {reason}"}
    from tools.coding_scope import shell_outside_reason

    outside = shell_outside_reason(command)
    if outside:
        return {"ok": False, "error": outside}
    try:
        output = session.write(command)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "id": session_id, "output": output, "shell": session.shell}


def stop_shell_session(session_id: str) -> dict:
    session = _SESSIONS.pop(session_id, None)
    if session is None:
        return {"ok": False, "error": "unknown shell session"}
    _kill_proc(session.proc)
    return {"ok": True, "id": session_id}
