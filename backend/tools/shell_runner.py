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
from typing import Any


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


def _interactive_argv(*, for_pty: bool = False) -> tuple[str, list[str]]:
    """A shell that stays open. On Windows, skip the WSL bash stub and use PowerShell.

    ``for_pty`` uses a leaner PowerShell argv (no -Command setup) so ConPTY gets a
    normal interactive prompt instead of a one-shot -Command that then -NoExit's.
    """
    forced = _getenv("PROMETHEUS_SHELL").strip().lower()
    if forced in ("powershell", "pwsh") or (sys.platform == "win32" and forced not in ("bash", "sh")):
        if for_pty:
            mode = "pwsh" if forced == "pwsh" else "powershell"
            exe = shutil.which("pwsh" if mode == "pwsh" else "powershell") or mode
            # Drop PSReadLine so typed lines are not character-echo VT spam.
            return mode, [
                exe,
                "-NoLogo",
                "-NoProfile",
                "-NoExit",
                "-Command",
                "Remove-Module PSReadLine -ErrorAction SilentlyContinue",
            ]
        return _powershell_argv()
    bash = _bash_path()
    if bash:
        if for_pty:
            return "bash", [bash, "--noprofile", "--norc", "-i"]
        return "bash", [bash, "--noprofile", "--norc"]
    if forced == "bash" and sys.platform == "win32":
        if for_pty:
            exe = shutil.which("powershell") or "powershell"
            return "powershell", [
                exe,
                "-NoLogo",
                "-NoProfile",
                "-NoExit",
                "-Command",
                "Remove-Module PSReadLine -ErrorAction SilentlyContinue",
            ]
        return _powershell_argv()
    sh = shutil.which("sh") or "sh"
    if for_pty:
        return "sh", [sh, "-i"]
    return "sh", [sh]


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


_SHELL_ENV_KEEP = {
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
_SHELL_ENV_DROP = ("API_KEY", "SECRET", "PASSWORD", "TOKEN", "CREDENTIAL", "PASSWD")


def shell_child_env() -> dict[str, str]:
    """Environment for one-shot commands and interactive sessions.

    Provider keys and other secret-named variables are not copied, including
    when the name would otherwise match the keep list.
    """
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        folded = key.upper()
        if any(part in folded for part in _SHELL_ENV_DROP):
            continue
        if folded in _SHELL_ENV_KEEP or folded.startswith(("PROCESSOR_", "LC_", "PROGRAMFILES")):
            env[key] = value
    env.setdefault("TERM", "xterm-256color")
    return env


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
    # Kill before the pipes. stop_shell_session reaches this when close
    # raised, including a failed job close. A grandchild that still holds
    # stdout can block a pipe close that runs first.
    try:
        proc.kill()
    except Exception:
        pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream:
                stream.close()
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
    if run_id:
        try:
            from agents.run_control import stop_reason

            halt = stop_reason(run_id)
        except Exception:
            halt = None
        if halt:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": "",
                "error": halt,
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
    undo_prep = None
    try:
        from tools.shell_side_effects import prepare_shell_undo

        undo_prep = prepare_shell_undo(command, cwd)
    except Exception:
        undo_prep = None
    t = timeout_sec if timeout_sec is not None else float(
        _getenv("PROMETHEUS_SHELL_TIMEOUT") or "120"
    )
    max_out = int(_getenv("PROMETHEUS_SHELL_MAX_OUTPUT") or "32000")
    env = shell_child_env()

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

    from tools.code_exec import spawn_limited

    try:
        spawned = spawn_limited(
            argv,
            cwd=Path(cwd),
            env=env,
            timeout_sec=max(1.0, float(t)),
            run_id=run_id,
            max_output=max_out,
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

    # QA-09: spawn_limited reports a missing executable as a generic
    # "subprocess failed" dict instead of raising, so map it back here.
    _err = str(spawned.get("error") or "")
    if not spawned.get("ok") and _err.startswith("subprocess failed: FileNotFoundError"):
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": "shell not found: " + _err.split("FileNotFoundError:", 1)[-1].strip(),
            "shell": mode,
        }

    if spawned.get("timed_out"):
        result = {
            "ok": False,
            "returncode": -1,
            "stdout": spawned.get("stdout") or "",
            "stderr": "[timeout]",
            "error": spawned.get("error") or f"timeout after {t}s",
            "shell": mode,
            "containment": spawned.get("containment"),
        }
    elif spawned.get("cancelled"):
        result = {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": spawned.get("error") or "Stopped by user.",
            "shell": mode,
            "containment": spawned.get("containment"),
        }
    else:
        code = int(spawned.get("returncode") if spawned.get("returncode") is not None else -1)
        stdout = _clip(spawned.get("stdout") or "", max_out)
        stderr = _clip(spawned.get("stderr") or "", max_out)
        result = {
            "ok": bool(spawned.get("ok")),
            "returncode": code,
            "stdout": stdout,
            "stderr": stderr,
            "error": None if spawned.get("ok") else (spawned.get("error") or stderr or f"exited with code {code}"),
            "shell": mode,
            "containment": spawned.get("containment"),
        }
    if undo_prep is not None:
        try:
            from tools.shell_side_effects import finalize_shell_undo

            cp = finalize_shell_undo(undo_prep, run_id=run_id, command=command)
            if cp and cp.get("id"):
                result["undo_checkpoint"] = cp.get("id")
                if undo_prep.get("irreversible") or (
                    not (undo_prep.get("files") or {}) and undo_prep.get("skipped")
                ):
                    result["undo_skipped"] = list(undo_prep.get("skipped") or [])[:8]
                else:
                    result["undo_files"] = sorted((undo_prep.get("files") or {}).keys())
        except Exception:
            pass
    return result


class _ShellSession:
    """Pipe-backed interactive shell (fallback when no PTY/ConPTY)."""

    _LINE_MAX = 4000

    def __init__(self, proc: subprocess.Popen, shell: str, job: Any = None) -> None:
        import threading

        self.proc = proc
        self.shell = shell
        self.pty = False
        self.backend = "pipe"
        self.cols = 0
        self.rows = 0
        self.lines: list[str] = []
        self._seq = 0
        self._chunks: list[tuple[int, str]] = []
        self._lock = threading.Lock()
        # Kill-on-close job for this direct process. None when the OS has no
        # job object or the process could not be assigned. Close it once.
        self._job = job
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
                if not hasattr(self, "_seq"):
                    self._seq = 0
                if not hasattr(self, "_chunks"):
                    self._chunks = []
                self._seq += 1
                self._chunks.append((self._seq, text))
                del self._chunks[:-400]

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
            self._chunks = [(seq, text) for seq, text in self._chunks if marker not in text]
            self.lines = [line for line in self.lines if marker not in line]
        kept = [line for line in chunk.splitlines() if line.strip() != marker]
        return "\n".join(kept).strip()

    def write_raw(self, data: str | bytes) -> None:
        if not self.proc.stdin:
            return
        blob = data.encode("utf-8") if isinstance(data, str) else data
        self.proc.stdin.write(blob)
        self.proc.stdin.flush()

    def poll_output(self, after: int = 0, *, max_chars: int = 32_000) -> dict[str, Any]:
        with self._lock:
            parts = [text for seq, text in self._chunks if seq > int(after or 0)]
            next_seq = self._seq
        text = "".join(parts)
        if len(text) > max_chars:
            text = text[-max_chars:]
        return {
            "text": text,
            "after": next_seq,
            "alive": self.proc.poll() is None,
            "pty": False,
            "backend": self.backend,
            "cols": self.cols,
            "rows": self.rows,
        }

    def resize(self, cols: int, rows: int) -> bool:
        return False

    def output(self) -> str:
        with self._lock:
            return "".join(self.lines)

    def _release_job(self) -> None:
        # Hold the handle until a close is attempted. Clearing it first drops
        # the only reference when the import or _close_job raises before
        # CloseHandle, and a later close cannot retry. A returned _close_job
        # is the one close. The fallback runs only when that call does not
        # return, so the success path does not close the handle twice.
        job = self._job
        if not job:
            return
        closed = False
        try:
            from tools.code_exec import _close_job

            _close_job(job)
            closed = True
        finally:
            if not closed:
                kernel = None
                try:
                    from tools.code_exec import _kernel32

                    kernel = _kernel32
                except Exception:
                    kernel = None
                if kernel is not None:
                    try:
                        kernel.CloseHandle(job)
                        closed = True
                    except Exception:
                        closed = False
                elif isinstance(job, int):
                    try:
                        import ctypes
                        from ctypes import wintypes

                        lib = ctypes.WinDLL("kernel32", use_last_error=True)
                        lib.CloseHandle.argtypes = [wintypes.HANDLE]
                        lib.CloseHandle(job)
                        closed = True
                    except Exception:
                        closed = False
            if closed:
                self._job = None

    def close(self) -> None:
        # Close the job before the pipes. TerminateProcess on PowerShell leaves
        # the process it started, and that grandchild holds stdout until it
        # exits, so a pipe close waits out the sleep and the file still lands.
        self._release_job()
        try:
            alive = self.proc.poll() is None
        except Exception:
            alive = True
        if alive:
            try:
                self.proc.kill()
            except Exception:
                pass
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                if stream:
                    stream.close()
            except Exception:
                pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            pass


class _PtyShellSession:
    """Real PTY/ConPTY session: raw bytes in, streamed bytes out, optional resize."""

    def __init__(self, host: Any, shell: str, backend: str) -> None:
        import threading

        self.host = host
        self.shell = shell
        self.pty = True
        self.backend = backend
        self.cols = int(getattr(host, "cols", 80) or 80)
        self.rows = int(getattr(host, "rows", 24) or 24)
        # Compatibility with session-cap cleanup that looks at .proc.poll().
        self.proc = host
        self._seq = 0
        self._chunks: list[tuple[int, str]] = []
        self._lock = threading.Lock()
        self._stop = False
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        while not self._stop:
            try:
                raw = self.host.read_available(65536)
            except Exception:
                break
            if raw:
                text = raw.decode("utf-8", errors="replace")
                # Strip common ConPTY/OSC noise for the line-oriented UI; keep newlines.
                with self._lock:
                    self._seq += 1
                    self._chunks.append((self._seq, text))
                    del self._chunks[:-800]
            elif self.host.poll() is not None:
                break
            else:
                time.sleep(0.03)

    def write(self, command: str, timeout: float = 8.0) -> str:
        """Send one line and return output that arrives after a short quiet period."""
        with self._lock:
            before = self._seq
        # CR+LF works for PowerShell and bash under ConPTY/Unix PTY.
        payload = command.rstrip("\r\n") + "\r\n"
        self.host.write(payload.encode("utf-8"))
        deadline = time.time() + max(1.2, float(timeout))
        last_change = time.time()
        last_seq = before
        saw = False
        while time.time() < deadline:
            with self._lock:
                now_seq = self._seq
            if now_seq != last_seq:
                saw = True
                last_seq = now_seq
                last_change = time.time()
            elif saw and time.time() - last_change >= 0.3:
                break
            if self.host.poll() is not None:
                break
            time.sleep(0.04)
        with self._lock:
            parts = [text for seq, text in self._chunks if seq > before]
        return "".join(parts).strip()

    def write_raw(self, data: str | bytes) -> None:
        blob = data.encode("utf-8") if isinstance(data, str) else data
        self.host.write(blob)

    def poll_output(self, after: int = 0, *, max_chars: int = 32_000) -> dict[str, Any]:
        with self._lock:
            parts = [text for seq, text in self._chunks if seq > int(after or 0)]
            next_seq = self._seq
        text = "".join(parts)
        if len(text) > max_chars:
            text = text[-max_chars:]
        return {
            "text": text,
            "after": next_seq,
            "alive": self.host.poll() is None,
            "pty": True,
            "backend": self.backend,
            "cols": self.cols,
            "rows": self.rows,
        }

    def resize(self, cols: int, rows: int) -> bool:
        ok = bool(self.host.resize(cols, rows))
        if ok:
            self.cols = int(getattr(self.host, "cols", cols) or cols)
            self.rows = int(getattr(self.host, "rows", rows) or rows)
        return ok

    def close(self) -> None:
        self._stop = True
        try:
            self.host.close()
        except Exception:
            pass


_SESSIONS: dict[str, _ShellSession | _PtyShellSession] = {}
_SESSION_MAX = 4


def _make_room() -> None:
    """Stop exited shells, then the oldest live shell, so sessions cannot pile up."""
    for sid, session in list(_SESSIONS.items()):
        try:
            dead = session.proc.poll() is not None
        except Exception:
            dead = True
        if dead:
            stop_shell_session(sid)
    while len(_SESSIONS) >= _SESSION_MAX:
        stop_shell_session(next(iter(_SESSIONS)))


def _session_env() -> dict[str, str]:
    """Same allowlist as a one-shot command. A live session does not inherit API keys."""
    env = shell_child_env()
    env.setdefault("COLORTERM", "truecolor")
    return env


def _raw_line_block(session, text: str) -> tuple[str | None, bool]:
    """Refuse a command once its line is complete, including when it was typed in pieces.

    Returns ``(reason, cancel_partial)``. ``cancel_partial`` is true when earlier
    keystrokes were already sent and a Ctrl-C should drop that unfinished line.
    """
    if "\x03" in text:
        session._line_buf = ""
        return None, False
    previous = str(getattr(session, "_line_buf", "") or "")
    stripped = text.strip()
    if stripped and ("\n" in text or "\r" in text or len(text) > 2):
        reason = why_command_blocked(stripped)
        if reason:
            session._line_buf = ""
            return reason, bool(previous)
        try:
            from tools.coding_scope import shell_outside_reason

            outside = shell_outside_reason(stripped)
        except Exception:
            outside = None
        if outside:
            session._line_buf = ""
            return outside, bool(previous)
    combined = (previous + text).replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in combined:
        session._line_buf = combined[-8000:]
        return None, False
    lines = combined.split("\n")
    for line in lines[:-1]:
        piece = line.strip()
        if not piece:
            continue
        reason = why_command_blocked(piece)
        if not reason:
            try:
                from tools.coding_scope import shell_outside_reason

                reason = shell_outside_reason(piece)
            except Exception:
                reason = None
        if reason:
            session._line_buf = ""
            return reason, bool(previous)
    session._line_buf = lines[-1][-8000:]
    return None, False


def _run_mode_shell_block() -> dict | None:
    """Ask, Plan, and Architect do not start a shell, including Get-Date and systeminfo."""
    from runtime.gateway import check_effect

    blocked = check_effect("shell", source="shell_runner")
    if not blocked:
        return None
    return blocked


def _session_phase(*, present: bool, alive: bool | None = None) -> str:
    from agents.lifecycles.shell_session import classify_shell_session

    return classify_shell_session(present=present, alive=alive).value


def _session_alive(session) -> bool:
    proc = getattr(session, "proc", None)
    if proc is None:
        return False
    try:
        return proc.poll() is None
    except Exception:
        return False


def _phase_for(session) -> str:
    if session is None:
        return _session_phase(present=False)
    return _session_phase(present=True, alive=_session_alive(session))


def _blocked_session(session_id: str | None = None) -> dict | None:
    """Run-mode refusal for a session call, with the session phase when one exists."""
    blocked = _run_mode_shell_block()
    if not blocked:
        return None
    session = _SESSIONS.get(session_id) if session_id else None
    blocked["phase"] = _phase_for(session)
    return blocked


def _session_error(session, error: str) -> dict:
    return {"ok": False, "error": error, "phase": _phase_for(session)}


def start_shell_session(*, cols: int = 80, rows: int = 24) -> dict:
    """Keep a shell open. Prefer ConPTY/Unix PTY; fall back to a pipe session."""
    if not is_shell_enabled():
        return _session_error(None, "Shell tool disabled.")
    blocked = _blocked_session()
    if blocked:
        return blocked
    import secrets

    from tools.coding_scope import coding_shell_cwd
    from tools.pty_host import open_pty_host

    mode, cmd = _interactive_argv(for_pty=True)
    _make_room()
    cwd = str(coding_shell_cwd() or ensure_shell_workdir())
    sid = secrets.token_hex(4)
    opened = open_pty_host(cmd, cwd=cwd, cols=cols, rows=rows, env=_session_env())
    if opened.ok and opened.host is not None:
        session = _PtyShellSession(opened.host, mode, opened.backend or "pty")
        _SESSIONS[sid] = session
        return {
            "ok": True,
            "id": sid,
            "shell": mode,
            "pty": True,
            "backend": session.backend,
            "cols": session.cols,
            "rows": session.rows,
            "fallback": "",
            "phase": _phase_for(session),
        }

    from tools.code_exec import _assign_job, _open_kill_job, _release_job_handle
    from tools.win_subprocess import popen_hidden

    mode, cmd = _interactive_argv(for_pty=False)
    job = _open_kill_job()
    try:
        proc = popen_hidden(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=cwd,
            env=_session_env(),
        )
    except Exception:
        # Close the job, then re-raise the start failure. Swallow a close
        # error so it does not replace that failure.
        holder = [job]
        try:
            _release_job_handle(holder)
        except Exception:
            pass
        raise
    if job is not None and not _assign_job(job, proc):
        # The process is not in the job. Close the handle and still start
        # the session. A raising _close_job still CloseHandles once.
        holder = [job]
        try:
            _release_job_handle(holder)
        except Exception:
            pass
        job = holder[0]
    session = _ShellSession(proc, mode, job)
    _SESSIONS[sid] = session
    return {
        "ok": True,
        "id": sid,
        "shell": mode,
        "pty": False,
        "backend": "pipe",
        "cols": 0,
        "rows": 0,
        "fallback": opened.error or "PTY unavailable; using pipe session.",
        "phase": _phase_for(session),
    }


def write_shell_session(session_id: str, command: str) -> dict:
    blocked = _blocked_session(session_id)
    if blocked:
        return blocked
    session = _SESSIONS.get(session_id)
    if session is None:
        return _session_error(None, "unknown shell session")
    reason = why_command_blocked(command)
    if reason:
        return _session_error(session, f"Command blocked: {reason}")
    from tools.coding_scope import shell_outside_reason

    outside = shell_outside_reason(command)
    if outside:
        return _session_error(session, outside)
    session._line_buf = ""
    try:
        output = session.write(command)
    except Exception as e:
        return _session_error(session, str(e))
    return {
        "ok": True,
        "id": session_id,
        "output": output,
        "shell": session.shell,
        "pty": bool(getattr(session, "pty", False)),
        "backend": getattr(session, "backend", "pipe"),
        "phase": _phase_for(session),
    }


def write_shell_session_raw(session_id: str, data: str) -> dict:
    """Raw bytes into a live session (keys, Ctrl-C). Still gated like a command when printable."""
    blocked = _blocked_session(session_id)
    if blocked:
        return blocked
    session = _SESSIONS.get(session_id)
    if session is None:
        return _session_error(None, "unknown shell session")
    text = data if isinstance(data, str) else ""
    reason, cancel_partial = _raw_line_block(session, text)
    if reason:
        if cancel_partial:
            try:
                session.write_raw("\x03")
            except Exception:
                pass
        return _session_error(session, f"Command blocked: {reason}")
    try:
        session.write_raw(text)
    except Exception as e:
        return _session_error(session, str(e))
    return {
        "ok": True,
        "id": session_id,
        "pty": bool(getattr(session, "pty", False)),
        "backend": getattr(session, "backend", "pipe"),
        "phase": _phase_for(session),
    }


def poll_shell_session(session_id: str, after: int = 0) -> dict:
    session = _SESSIONS.get(session_id)
    if session is None:
        return _session_error(None, "unknown shell session")
    out = session.poll_output(after)
    out["ok"] = True
    out["id"] = session_id
    out["shell"] = session.shell
    out["phase"] = _session_phase(present=True, alive=out.get("alive") is not False)
    return out


def resize_shell_session(session_id: str, cols: int, rows: int) -> dict:
    session = _SESSIONS.get(session_id)
    if session is None:
        return _session_error(None, "unknown shell session")
    ok = session.resize(cols, rows)
    return {
        "ok": True,
        "id": session_id,
        "resized": bool(ok),
        "pty": bool(getattr(session, "pty", False)),
        "backend": getattr(session, "backend", "pipe"),
        "cols": getattr(session, "cols", 0),
        "rows": getattr(session, "rows", 0),
        "phase": _phase_for(session),
    }


def stop_shell_session(session_id: str) -> dict:
    session = _SESSIONS.pop(session_id, None)
    if session is None:
        return _session_error(None, "unknown shell session")
    close = getattr(session, "close", None)
    if callable(close):
        try:
            close()
            return {"ok": True, "id": session_id, "phase": _session_phase(present=True, alive=False)}
        except Exception:
            pass
    proc = getattr(session, "proc", None)
    if proc is not None:
        _kill_proc(proc)
    return {"ok": True, "id": session_id, "phase": _session_phase(present=True, alive=False)}
