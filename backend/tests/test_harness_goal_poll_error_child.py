"""A poll-loop error must close the job before the pipe join so the grandchild cannot write."""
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


class _PollTime:
    """Stand-in for tools.code_exec.time that fails one poll sleep.

    The first time.sleep(0.05) after the grandchild has written `started`
    raises. Every other call, including monotonic, goes to the real module.
    The grandchild is another process, so its own sleep is not this object.
    """

    def __init__(self, real, started: Path):
        self._real = real
        self._started = started
        self.raised = False

    def __getattr__(self, name):
        return getattr(self._real, name)

    def sleep(self, seconds):
        if not self.raised and seconds == 0.05 and self._started.is_file():
            self.raised = True
            raise RuntimeError("poll loop failed")
        return self._real.sleep(seconds)


class PollErrorGrandchildTests(unittest.TestCase):
    def test_a_poll_error_reaps_the_shell_grandchild_before_it_writes(self):
        # run_shell_command starts the shell through spawn_limited. That shell
        # starts a second Python process. An exception in the poll loop must
        # close the kill-on-close job before the pipe join, so the grandchild
        # dies during its sleep. The result stays that poll error: not a
        # timeout, and not Stopped. A call that finishes with no exception
        # still succeeds. No run id and no current run is not a stop. An
        # unrelated sleeper stays alive.
        if sys.platform != "win32":
            self.skipTest("job objects are Windows-only")
        import os
        import subprocess

        import tools.code_exec as code_exec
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

        # The poll join is 2s. The sleep is under that, so an unfixed join
        # waits until the grandchild writes done. It is long enough that the
        # process is still inside the sleep when the poll exception fires.
        timeout_sec = 8
        sleep_sec = 1.5
        marks = Path(tempfile.mkdtemp(prefix="prom-poll-shell-"))
        started = marks / "started"
        done = marks / "done"
        marker = marks / "fast-ran"
        other_proc: subprocess.Popen | None = None
        gpid = 0
        real_time = None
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
                "    'started\\n' + str(os.getpid()) + '\\n' + str(os.getppid()) + '\\n' + str(time.time()),\n"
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
            real_time = code_exec.time
            code_exec.time = _PollTime(real_time, started)
            began = time.monotonic()
            try:
                result = run_shell_command(launch(grand), timeout_sec=timeout_sec)
            finally:
                code_exec.time = real_time
                real_time = None
            elapsed = time.monotonic() - began
            self.assertTrue(started.is_file(), {"elapsed": elapsed, "result": result})
            text = started.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(text), 4, text)
            self.assertEqual(text[0].strip(), "started")
            gpid = int(text[1].strip() or "0")
            ppid = int(text[2].strip() or "0")
            started_at = float(text[3].strip() or "0")
            since_started = time.time() - started_at
            self.assertGreater(gpid, 0)
            self.assertGreater(ppid, 0)
            self.assertNotEqual(gpid, int(other_proc.pid))
            error = str(result.get("error") or "")
            self.assertFalse(result.get("ok"), result)
            self.assertEqual(result.get("containment"), "job", result)
            self.assertIn("RuntimeError", error)
            self.assertNotIn("Stopped", error)
            self.assertNotIn("timeout", error.lower())
            self.assertFalse(result.get("cancelled"), result)
            self.assertFalse(result.get("timed_out"), result)
            self.assertLess(elapsed, timeout_sec, {"elapsed": elapsed, "result": result})
            self.assertFalse(
                done.is_file(),
                {
                    "since_started": since_started,
                    "elapsed": elapsed,
                    "result": result,
                },
            )
            # The unfixed join waits out the 1.5s sleep. Returning before that
            # sleep ends is the proof the job closed first.
            self.assertLess(
                since_started,
                1.2,
                {"since_started": since_started, "elapsed": elapsed, "result": result},
            )
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and (_still_running(gpid) or _still_running(ppid)):
                time.sleep(0.05)
            self.assertFalse(_still_running(gpid), f"grandchild {gpid} still alive after poll error")
            self.assertFalse(_still_running(ppid), f"shell {ppid} still alive after poll error")
            self.assertFalse(done.is_file())
            self.assertTrue(_still_running(int(other_proc.pid)), "poll error killed an unrelated process")
        finally:
            if real_time is not None:
                code_exec.time = real_time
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
