"""Stopping a ctypes ConPTY shell must reap the grandchild before it can write."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path


def _still_running(pid: int) -> bool:
    """True while the process has not exited.

    OpenProcess stays true after exit until the last handle closes, so the
    exit code is the check. 259 is STILL_ACTIVE.
    """
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        if not ok:
            return False
        return int(code.value) == 259
    try:
        import os as _os

        _os.kill(pid, 0)
    except OSError:
        return False
    return True


def _direct_pid(session) -> int:
    """Pid of the ctypes host's direct process."""
    host = getattr(session, "proc", None)
    if host is None:
        return 0
    for candidate in (
        getattr(host, "pid", None),
        getattr(host, "_pid", None),
    ):
        if isinstance(candidate, int) and candidate > 0:
            return candidate
    return 0


class CtypesStopGrandchildTests(unittest.TestCase):
    def test_ctypes_stop_reaps_the_shell_grandchild_before_it_writes(self):
        # open_pty_host tries pywinpty, then the ctypes CreatePseudoConsole host
        # when that open raises (pty_host._open_conpty). The pipe flag stays off.
        # Stop must kill the Python grandchild PowerShell started, and the stop
        # result is a closed session, not a finished command. A fast command
        # that exits on its own still returns its output. No run id is passed.
        # An unrelated sleeper stays alive.
        if sys.platform != "win32":
            self.skipTest("ctypes ConPTY job is measured on Windows")
        import subprocess
        from unittest.mock import patch

        from agents.run_control import current_run_id, set_current_ids
        from tools import pty_host
        from tools.pty_host import pty_forced_off
        from tools.shell_runner import (
            _SESSIONS,
            is_shell_enabled,
            start_shell_session,
            stop_shell_session,
            write_shell_session,
        )
        from tools.win_subprocess import popen_hidden

        if not is_shell_enabled():
            self.skipTest("shell is disabled")

        def launch(script: Path, shell: str) -> str:
            exe = str(Path(sys.executable))
            target = str(script)
            if shell in ("powershell", "pwsh"):
                return f"& '{exe}' '{target}'"
            return f"'{exe}' '{target}'"

        def winpty_open_fails(*_args, **_kwargs):
            raise OSError("winpty open failed")

        # Long enough that a stop which only terminates PowerShell returns
        # while this grandchild is still inside the sleep.
        sleep_sec = 10
        marks = Path(tempfile.mkdtemp(prefix="prom-ctypes-stop-"))
        started = marks / "started"
        done = marks / "done"
        marker = marks / "fast-ran"
        other_proc: subprocess.Popen | None = None
        gpid = 0
        shell_pid = 0
        sid = ""
        try:
            set_current_ids(run_id="", chat_id="")
            self.assertFalse(current_run_id())
            other_proc = popen_hidden(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("PROMETHEUS_FORCE_PIPE_SHELL", None)
                self.assertFalse(pty_forced_off())
                with patch.object(pty_host, "_WinptyHost", side_effect=winpty_open_fails), patch(
                    "agents.execution_policy.get_run_mode", return_value="agent"
                ):
                    opened = start_shell_session()
            self.assertTrue(opened.get("ok"), opened)
            self.assertFalse(current_run_id())
            if opened.get("backend") != "conpty_ctypes":
                sid = str(opened.get("id") or "")
                self.skipTest("ctypes host cannot be selected without editing production")
            self.assertTrue(opened.get("pty"), opened)
            self.assertEqual(opened.get("backend"), "conpty_ctypes", opened)
            self.assertNotEqual(opened.get("backend"), "pipe")
            self.assertNotEqual(opened.get("backend"), "conpty")
            self.assertFalse(pty_forced_off())
            sid = str(opened.get("id") or "")
            self.assertTrue(sid)
            shell = str(opened.get("shell") or "")
            session = _SESSIONS.get(sid)
            self.assertIsNotNone(session)
            self.assertTrue(getattr(session, "pty", False))
            self.assertEqual(getattr(session, "backend", ""), "conpty_ctypes")
            host = getattr(session, "proc", None)
            self.assertEqual(type(host).__name__, "_ConPtyHost", opened)
            shell_pid = _direct_pid(session)
            self.assertGreater(shell_pid, 0, opened)
            self.assertNotEqual(shell_pid, int(other_proc.pid))

            fast_py = marks / "fast.py"
            fast_py.write_text(
                "import pathlib\n"
                f"pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
                "print('fast-ok')\n",
                encoding="utf-8",
            )
            fast_at = time.monotonic()
            with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                fast = write_shell_session(sid, launch(fast_py, shell))
            fast_elapsed = time.monotonic() - fast_at
            # A shell that is already dead cannot return fast-ok. That failure
            # is the measurement: do not skip it.
            self.assertTrue(fast.get("ok"), fast)
            self.assertLess(fast_elapsed, 8, fast)
            self.assertIn("fast-ok", fast.get("output") or "", fast)
            self.assertTrue(marker.is_file(), fast)
            self.assertEqual(fast.get("phase"), "open", fast)
            self.assertEqual(fast.get("backend"), "conpty_ctypes", fast)
            self.assertTrue(fast.get("pty"), fast)
            self.assertNotIn("returncode", fast)
            self.assertNotEqual(fast.get("returncode"), 0)
            self.assertTrue(_still_running(int(other_proc.pid)), "fast command killed an unrelated process")
            self.assertTrue(_still_running(shell_pid), "fast command killed the shell")

            grand = marks / "grandchild.py"
            grand.write_text(
                "import os\n"
                "import pathlib\n"
                "import time\n"
                f"pathlib.Path({str(started)!r}).write_text(\n"
                "    'started\\n' + str(os.getpid()) + '\\n' + str(os.getppid()) + '\\n' + str(time.time()),\n"
                "    encoding='utf-8',\n"
                ")\n"
                f"time.sleep({sleep_sec})\n"
                "print('grandchild-finished')\n"
                f"pathlib.Path({str(done)!r}).write_text('done', encoding='utf-8')\n",
                encoding="utf-8",
            )
            held: dict = {}

            def _send() -> None:
                with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                    held["result"] = write_shell_session(sid, launch(grand, shell))

            worker = threading.Thread(target=_send, daemon=True)
            worker.start()
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not started.is_file():
                time.sleep(0.05)
            self.assertTrue(started.is_file(), {"waited": True, "shell": shell, "backend": opened.get("backend")})
            text = started.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(text), 4, text)
            self.assertEqual(text[0].strip(), "started")
            gpid = int(text[1].strip() or "0")
            ppid = int(text[2].strip() or "0")
            started_at = float(text[3].strip() or "0")
            self.assertGreater(gpid, 0)
            self.assertGreater(ppid, 0)
            self.assertEqual(ppid, shell_pid, {"ppid": ppid, "shell": shell_pid, "opened": opened})
            self.assertNotEqual(gpid, int(other_proc.pid))
            self.assertNotEqual(gpid, shell_pid)
            with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                stopped = stop_shell_session(sid)
            sid = ""
            since_started = time.time() - started_at
            grandchild_alive = _still_running(gpid)
            shell_alive = _still_running(shell_pid)
            # A closed session is not a command that exited 0.
            self.assertTrue(stopped.get("ok"), stopped)
            self.assertEqual(stopped.get("phase"), "closed", stopped)
            self.assertNotIn("returncode", stopped)
            self.assertNotIn("stdout", stopped)
            self.assertNotIn("stderr", stopped)
            self.assertNotIn("output", stopped)
            self.assertIsNone(stopped.get("returncode"))
            self.assertNotEqual(stopped.get("returncode"), 0)
            self.assertFalse(
                done.is_file() or grandchild_alive,
                {
                    "done": done.is_file(),
                    "since_started": since_started,
                    "gpid": gpid,
                    "alive": grandchild_alive,
                    "shell": shell_pid,
                    "shell_alive": shell_alive,
                    "stopped": stopped,
                    "opened": {k: opened.get(k) for k in ("shell", "pty", "backend", "fallback")},
                },
            )
            self.assertLess(
                since_started,
                sleep_sec,
                {"since_started": since_started, "done": done.is_file(), "alive": grandchild_alive, "stopped": stopped},
            )
            self.assertFalse(done.is_file())
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and (_still_running(gpid) or _still_running(shell_pid)):
                time.sleep(0.05)
            self.assertFalse(
                _still_running(gpid),
                {
                    "gpid": gpid,
                    "done": done.is_file(),
                    "since_started": time.time() - started_at,
                    "shell": shell_pid,
                    "shell_alive": _still_running(shell_pid),
                    "stopped": stopped,
                },
            )
            self.assertFalse(_still_running(shell_pid), f"shell {shell_pid} still alive after stop")
            self.assertFalse(done.is_file())
            self.assertTrue(_still_running(int(other_proc.pid)), "stop killed an unrelated process")
            self.assertTrue(fast.get("ok"), fast)
            self.assertIn("fast-ok", fast.get("output") or "")
            worker.join(timeout=3)
            wrote = held.get("result") or {}
            self.assertNotIn("grandchild-finished", wrote.get("output") or "")
            self.assertNotIn("returncode", wrote)
        finally:
            if sid:
                try:
                    stop_shell_session(sid)
                except Exception:
                    pass
            if other_proc is not None and other_proc.poll() is None:
                other_proc.kill()
                try:
                    other_proc.wait(timeout=2)
                except Exception:
                    pass
            if gpid and _still_running(gpid):
                try:
                    os.kill(gpid, 15)
                except OSError:
                    pass
            if shell_pid and _still_running(shell_pid):
                try:
                    os.kill(shell_pid, 15)
                except OSError:
                    pass
            set_current_ids(run_id="", chat_id="")
            shutil.rmtree(marks, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
