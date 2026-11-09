"""A timeout must close the job before the pipe join so the grandchild cannot write."""
from __future__ import annotations

import shutil
import sys
import tempfile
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
        import os

        os.kill(pid, 0)
    except OSError:
        return False
    return True


class TimeoutGrandchildTests(unittest.TestCase):
    def test_a_timeout_reaps_the_shell_grandchild_before_it_writes(self):
        # run_shell_command starts the shell through spawn_limited. That shell
        # starts a second Python process. The timeout closes the kill-on-close
        # job before the pipe join, so the grandchild dies during its sleep.
        # The result stays a timeout. A call that finishes before the deadline
        # still succeeds. No run id and no current run is not a stop. An
        # unrelated sleeper stays alive.
        if sys.platform != "win32":
            self.skipTest("job objects are Windows-only")
        import os
        import subprocess

        from agents.run_control import current_run_id, set_current_ids
        from tools.shell_runner import _resolve_shell_mode, is_shell_enabled, run_shell_command
        from tools.win_subprocess import popen_hidden

        if not is_shell_enabled():
            self.skipTest("shell is disabled")

        def launch(script: Path) -> str:
            exe = str(Path(sys.executable))
            target = str(script)
            if _resolve_shell_mode() in ("powershell", "pwsh"):
                return f"& '{exe}' '{target}'"
            text_exe = exe.replace("\\", "/")
            text_target = target.replace("\\", "/")
            if len(text_exe) >= 2 and text_exe[1] == ":":
                text_exe = "/" + text_exe[0].lower() + text_exe[2:]
            if len(text_target) >= 2 and text_target[1] == ":":
                text_target = "/" + text_target[0].lower() + text_target[2:]
            return f"'{text_exe}' '{text_target}'"

        # Long enough for PowerShell to start Python and for that process to
        # write started. The sleep is past this deadline, so done is not due
        # until after the call must already have returned.
        timeout_sec = 6
        sleep_sec = 12
        marks = Path(tempfile.mkdtemp(prefix="prom-timeout-shell-"))
        started = marks / "started"
        done = marks / "done"
        marker = marks / "fast-ran"
        other_proc: subprocess.Popen | None = None
        gpid = 0
        try:
            set_current_ids(run_id="", chat_id="")
            self.assertFalse(current_run_id())
            fast_py = marks / "fast.py"
            fast_py.write_text(
                "import pathlib\n"
                f"pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
                "print('still-ran')\n",
                encoding="utf-8",
            )
            fast_at = time.monotonic()
            fast = run_shell_command(launch(fast_py), timeout_sec=timeout_sec)
            fast_elapsed = time.monotonic() - fast_at
            self.assertTrue(fast.get("ok"), fast)
            self.assertLess(fast_elapsed, timeout_sec, fast)
            self.assertIn("still-ran", fast.get("stdout") or "")
            self.assertTrue(marker.is_file(), fast)
            self.assertFalse(fast.get("cancelled"), fast)
            self.assertNotIn("timeout", str(fast.get("error") or "").lower())
            self.assertNotIn("Stopped", str(fast.get("error") or ""))
            self.assertEqual(fast.get("containment"), "job", fast)

            grand = marks / "grandchild.py"
            grand.write_text(
                "import os\n"
                "import pathlib\n"
                "import time\n"
                f"pathlib.Path({str(started)!r}).write_text(\n"
                "    'started\\n' + str(os.getpid()) + '\\n' + str(os.getppid()),\n"
                "    encoding='utf-8',\n"
                ")\n"
                f"time.sleep({sleep_sec})\n"
                f"pathlib.Path({str(done)!r}).write_text('done', encoding='utf-8')\n",
                encoding="utf-8",
            )
            other_proc = popen_hidden(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            began = time.monotonic()
            result = run_shell_command(launch(grand), timeout_sec=timeout_sec)
            elapsed = time.monotonic() - began
            self.assertTrue(started.is_file(), {"elapsed": elapsed, "result": result})
            text = started.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(text), 3, text)
            self.assertEqual(text[0].strip(), "started")
            gpid = int(text[1].strip() or "0")
            ppid = int(text[2].strip() or "0")
            self.assertGreater(gpid, 0)
            self.assertGreater(ppid, 0)
            self.assertNotEqual(gpid, int(other_proc.pid))
            error = str(result.get("error") or "")
            self.assertFalse(result.get("ok"), result)
            self.assertEqual(result.get("containment"), "job", result)
            self.assertIn("timeout", error.lower())
            self.assertNotIn("Stopped", error)
            self.assertFalse(result.get("cancelled"), result)
            self.assertEqual(result.get("stderr"), "[timeout]")
            self.assertLess(elapsed, timeout_sec + 3.0, {"elapsed": elapsed, "result": result})
            self.assertGreaterEqual(elapsed, timeout_sec - 1.0, {"elapsed": elapsed, "result": result})
            self.assertFalse(done.is_file(), "shell grandchild wrote a file after timeout")
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and (_still_running(gpid) or _still_running(ppid)):
                time.sleep(0.05)
            self.assertFalse(_still_running(gpid), f"grandchild {gpid} still alive after timeout")
            self.assertFalse(_still_running(ppid), f"shell {ppid} still alive after timeout")
            self.assertFalse(done.is_file())
            self.assertTrue(_still_running(int(other_proc.pid)), "timeout killed an unrelated process")
        finally:
            if other_proc is not None and other_proc.poll() is None:
                other_proc.kill()
                try:
                    other_proc.wait(timeout=2)
                except Exception:
                    pass
            if gpid and _still_running(gpid):
                try:
                    import os

                    os.kill(gpid, 15)
                except OSError:
                    pass
            set_current_ids(run_id="", chat_id="")
            shutil.rmtree(marks, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
