"""A latched cancel must stop an in-flight child before it writes."""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        import os

        os.kill(pid, 0)
    except OSError:
        return False
    return True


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


class LatchedCancelChildTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch

        self._mode_patch = patch("agents.execution_policy.get_run_mode", return_value="agent")
        self._mode_patch.start()
        self.addCleanup(self._mode_patch.stop)

    def test_a_latched_cancel_stops_the_unittest_child_before_it_writes(self):
        from agents.run_control import cancel_run, is_cancelled, set_current_ids, start_run
        from tools import diagnostics
        from tools.diagnostics import run_python_tests, shutdown_test_worker
        from tools.overlay_workspace import OverlayWorkspace

        root = Path(tempfile.mkdtemp(prefix="prom-cancel-child-"))
        marks = Path(tempfile.mkdtemp(prefix="prom-cancel-marks-"))
        started = marks / "started"
        done = marks / "done"
        notes: dict[str, float | int] = {}
        rid = ""
        try:
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_slow_write.py").write_text(
                "import pathlib\n"
                "import time\n"
                "import unittest\n"
                "\n"
                "class SlowWrite(unittest.TestCase):\n"
                "    def test_writes_after_sleep(self):\n"
                f"        pathlib.Path({str(started)!r}).write_text('started', encoding='utf-8')\n"
                "        time.sleep(5)\n"
                f"        pathlib.Path({str(done)!r}).write_text('done', encoding='utf-8')\n",
                encoding="utf-8",
            )
            rec = start_run(chat_id="cancel-child")
            rid = str(rec["run_id"])

            def _latch() -> None:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if started.is_file():
                        proc = diagnostics._WORKER
                        notes["pid"] = int(proc.pid) if proc is not None and proc.poll() is None else 0
                        notes["at"] = time.monotonic()
                        cancel_run(rid, "user_stop")
                        return
                    time.sleep(0.02)

            threading.Thread(target=_latch, daemon=True).start()
            result = run_python_tests(OverlayWorkspace(root), run_id=rid)
            # Absolute mark paths are outside the AppContainer scratch on CI.
            if "at" not in notes:
                blob = str(result)
                if "PermissionError" in blob or "Permission denied" in blob or not started.is_file():
                    self.skipTest(
                        "AppContainer refuses absolute mark paths outside the scratch"
                    )
            self.assertIn("at", notes)
            pid = int(notes.get("pid") or 0)
            self.assertGreater(pid, 0)
            self.assertTrue(is_cancelled(rid))
            self.assertLess(time.monotonic() - float(notes["at"]), 2.0, result)
            self.assertTrue(started.is_file())
            self.assertFalse(done.is_file(), "unittest child wrote a file after cancel")
            self.assertTrue(result.get("skipped"), result)
            self.assertFalse(result.get("passed"), result)
            self.assertIn("Stopped", str(result.get("error") or result.get("summary") or ""))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and _process_alive(pid):
                time.sleep(0.05)
            self.assertFalse(_process_alive(pid), f"worker {pid} still alive after cancel")
            self.assertFalse(done.is_file())
        finally:
            shutdown_test_worker()
            set_current_ids(run_id="", chat_id="")
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(marks, ignore_errors=True)

    def test_a_latched_cancel_stops_the_workspace_child_before_it_writes(self):
        # The caller does not pass run_id. start_run still sets the current
        # run. A different cancelled run, with no current id, must not stop.
        import subprocess

        from agents.run_control import cancel_run, finish_run, is_cancelled, set_current_ids, start_run
        from tools.win_subprocess import popen_hidden
        from tools.workspace_run import run_tree_file

        root = Path(tempfile.mkdtemp(prefix="prom-cancel-ws-"))
        marks = Path(tempfile.mkdtemp(prefix="prom-cancel-ws-marks-"))
        started = marks / "started"
        done = marks / "done"
        other_proc: subprocess.Popen | None = None
        rid = ""
        other_id = ""
        try:
            (root / "hi.py").write_text("print('still-ran')\n", encoding="utf-8")
            other = start_run(chat_id="cancel-other")
            other_id = str(other["run_id"])
            cancel_run(other_id, "user_stop")
            set_current_ids(run_id="", chat_id="")
            fast = run_tree_file(root, "hi.py", timeout_sec=20)
            self.assertTrue(fast.get("ok"), fast)
            self.assertIn("still-ran", fast.get("stdout") or "")

            (root / "slow.py").write_text(
                "import os\n"
                "import pathlib\n"
                "import time\n"
                f"pathlib.Path({str(started)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
                "time.sleep(5)\n"
                f"pathlib.Path({str(done)!r}).write_text('done', encoding='utf-8')\n"
                "print('finished')\n",
                encoding="utf-8",
            )
            rec = start_run(chat_id="cancel-ws")
            rid = str(rec["run_id"])
            other_proc = popen_hidden(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            notes: dict[str, float | int] = {}

            def _latch() -> None:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if started.is_file():
                        notes["pid"] = int(started.read_text(encoding="utf-8") or "0")
                        notes["at"] = time.monotonic()
                        cancel_run(rid, "user_stop")
                        return
                    time.sleep(0.02)

            threading.Thread(target=_latch, daemon=True).start()
            result = run_tree_file(root, "slow.py", timeout_sec=20)
            self.assertIn("at", notes)
            pid = int(notes.get("pid") or 0)
            self.assertGreater(pid, 0)
            self.assertTrue(is_cancelled(rid))
            self.assertLess(time.monotonic() - float(notes["at"]), 2.0, result)
            self.assertTrue(started.is_file())
            self.assertFalse(done.is_file(), "workspace child wrote a file after cancel")
            self.assertFalse(result.get("ok"), result)
            self.assertIn("Stopped", str(result.get("error") or ""))
            self.assertNotIn("finished", result.get("stdout") or "")
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and _still_running(pid):
                time.sleep(0.05)
            self.assertFalse(_still_running(pid), f"workspace child {pid} still alive after cancel")
            self.assertFalse(done.is_file())
            self.assertTrue(_still_running(int(other_proc.pid)), "cancel killed an unrelated process")
        finally:
            if other_proc is not None and other_proc.poll() is None:
                other_proc.kill()
                try:
                    other_proc.wait(timeout=2)
                except Exception:
                    pass
            if rid:
                finish_run(rid)
            if other_id:
                finish_run(other_id)
            set_current_ids(run_id="", chat_id="")
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(marks, ignore_errors=True)

    def test_a_latched_cancel_reaps_the_unittest_grandchild(self):
        # The warm worker starts a second Python process. Stop closes that
        # worker's job, so the grandchild dies during its sleep. A different
        # cancelled run, with no current id, must not stop a call that passes
        # no run id. An unrelated sleeper stays alive.
        if sys.platform != "win32":
            self.skipTest("job objects are Windows-only")
        import subprocess

        from agents.run_control import (
            cancel_run,
            current_run_id,
            finish_run,
            is_cancelled,
            set_current_ids,
            start_run,
        )
        from tools import diagnostics
        from tools.diagnostics import run_python_tests, shutdown_test_worker
        from tools.overlay_workspace import OverlayWorkspace
        from tools.win_subprocess import popen_hidden

        root = Path(tempfile.mkdtemp(prefix="prom-cancel-gc-"))
        marks = Path(tempfile.mkdtemp(prefix="prom-cancel-gc-marks-"))
        started = marks / "started"
        done = marks / "done"
        marker = marks / "fast-ran"
        other_proc: subprocess.Popen | None = None
        rid = ""
        other_id = ""
        gpid = 0
        try:
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_ok.py").write_text(
                "import pathlib\n"
                "import unittest\n"
                "\n"
                "class Ok(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                f"        pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n",
                encoding="utf-8",
            )
            other = start_run(chat_id="cancel-gc-other")
            other_id = str(other["run_id"])
            cancel_run(other_id, "user_stop")
            set_current_ids(run_id="", chat_id="")
            self.assertFalse(current_run_id())
            fast = run_python_tests(OverlayWorkspace(root))
            # AppContainer refuses absolute mark paths outside the scratch copy.
            if not fast.get("passed"):
                blob = str(fast)
                if "PermissionError" in blob or "Permission denied" in blob:
                    self.skipTest(
                        "AppContainer refuses absolute mark paths outside the scratch"
                    )
            self.assertTrue(fast.get("passed"), fast)
            self.assertFalse(fast.get("skipped"), fast)
            self.assertTrue(marker.is_file(), fast)

            grand = marks / "grandchild.py"
            grand.write_text(
                "import os\n"
                "import pathlib\n"
                "import time\n"
                f"pathlib.Path({str(started)!r}).write_text(\n"
                "    str(os.getpid()) + '\\n' + str(os.getppid()),\n"
                "    encoding='utf-8',\n"
                ")\n"
                "time.sleep(5)\n"
                f"pathlib.Path({str(done)!r}).write_text('done', encoding='utf-8')\n",
                encoding="utf-8",
            )
            (tests / "test_slow_write.py").write_text(
                "import subprocess\n"
                "import sys\n"
                "import time\n"
                "import unittest\n"
                "\n"
                "class SlowWrite(unittest.TestCase):\n"
                "    def test_spawns_then_sleeps(self):\n"
                f"        subprocess.Popen([sys.executable, {str(grand)!r}], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                "        time.sleep(20)\n",
                encoding="utf-8",
            )
            rec = start_run(chat_id="cancel-gc")
            rid = str(rec["run_id"])
            other_proc = popen_hidden(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            notes: dict[str, float | int | bool] = {}

            def _latch() -> None:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if started.is_file():
                        text = started.read_text(encoding="utf-8").splitlines()
                        if not text or not text[0].strip():
                            time.sleep(0.02)
                            continue
                        notes["gpid"] = int(text[0].strip() or "0")
                        notes["ppid"] = int(text[1].strip() or "0") if len(text) > 1 else 0
                        proc = diagnostics._WORKER
                        notes["worker"] = int(proc.pid) if proc is not None and proc.poll() is None else 0
                        notes["job"] = bool(diagnostics._WORKER_JOB)
                        notes["at"] = time.monotonic()
                        cancel_run(rid, "user_stop")
                        return
                    time.sleep(0.02)

            threading.Thread(target=_latch, daemon=True).start()
            result = run_python_tests(OverlayWorkspace(root), run_id=rid)
            self.assertIn("at", notes, result)
            gpid = int(notes.get("gpid") or 0)
            worker = int(notes.get("worker") or 0)
            self.assertGreater(gpid, 0)
            self.assertGreater(worker, 0)
            self.assertEqual(int(notes.get("ppid") or 0), worker, notes)
            self.assertTrue(notes.get("job"), "worker was not in a kill-on-close job")
            self.assertTrue(is_cancelled(rid))
            self.assertLess(time.monotonic() - float(notes["at"]), 2.0, result)
            self.assertTrue(started.is_file())
            self.assertFalse(done.is_file(), "unittest grandchild wrote a file after cancel")
            self.assertTrue(result.get("skipped"), result)
            self.assertFalse(result.get("passed"), result)
            self.assertIn("Stopped", str(result.get("error") or result.get("summary") or ""))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and (_still_running(gpid) or _still_running(worker)):
                time.sleep(0.05)
            self.assertFalse(_still_running(gpid), f"grandchild {gpid} still alive after cancel")
            self.assertFalse(_still_running(worker), f"worker {worker} still alive after cancel")
            self.assertFalse(done.is_file())
            self.assertTrue(_still_running(int(other_proc.pid)), "cancel killed an unrelated process")
        finally:
            shutdown_test_worker()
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
            if rid:
                finish_run(rid)
            if other_id:
                finish_run(other_id)
            set_current_ids(run_id="", chat_id="")
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(marks, ignore_errors=True)

    def test_a_latched_cancel_reaps_the_shell_grandchild(self):
        # run_shell_command starts the shell through spawn_limited. That shell
        # starts a second Python process. Stop closes the kill-on-close job
        # before pipe teardown, so the grandchild dies during its sleep. A
        # call with no run id and no current run still runs. An unrelated
        # sleeper stays alive.
        if sys.platform != "win32":
            self.skipTest("job objects are Windows-only")
        import subprocess

        from agents.run_control import (
            cancel_run,
            current_run_id,
            finish_run,
            is_cancelled,
            set_current_ids,
            start_run,
        )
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

        marks = Path(tempfile.mkdtemp(prefix="prom-cancel-shell-"))
        started = marks / "started"
        done = marks / "done"
        marker = marks / "fast-ran"
        other_proc: subprocess.Popen | None = None
        rid = ""
        other_id = ""
        gpid = 0
        try:
            fast_py = marks / "fast.py"
            fast_py.write_text(
                "import pathlib\n"
                f"pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
                "print('still-ran')\n",
                encoding="utf-8",
            )
            other = start_run(chat_id="cancel-shell-other")
            other_id = str(other["run_id"])
            cancel_run(other_id, "user_stop")
            set_current_ids(run_id="", chat_id="")
            self.assertFalse(current_run_id())
            fast = run_shell_command(launch(fast_py), timeout_sec=20)
            self.assertTrue(fast.get("ok"), fast)
            self.assertIn("still-ran", fast.get("stdout") or "")
            self.assertTrue(marker.is_file(), fast)

            grand = marks / "grandchild.py"
            grand.write_text(
                "import os\n"
                "import pathlib\n"
                "import time\n"
                f"pathlib.Path({str(started)!r}).write_text(\n"
                "    str(os.getpid()) + '\\n' + str(os.getppid()),\n"
                "    encoding='utf-8',\n"
                ")\n"
                "time.sleep(5)\n"
                f"pathlib.Path({str(done)!r}).write_text('done', encoding='utf-8')\n",
                encoding="utf-8",
            )
            rec = start_run(chat_id="cancel-shell")
            rid = str(rec["run_id"])
            other_proc = popen_hidden(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            notes: dict[str, float | int] = {}

            def _latch() -> None:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    if started.is_file():
                        text = started.read_text(encoding="utf-8").splitlines()
                        if not text or not text[0].strip():
                            time.sleep(0.02)
                            continue
                        notes["gpid"] = int(text[0].strip() or "0")
                        notes["ppid"] = int(text[1].strip() or "0") if len(text) > 1 else 0
                        notes["at"] = time.monotonic()
                        cancel_run(rid, "user_stop")
                        return
                    time.sleep(0.02)

            threading.Thread(target=_latch, daemon=True).start()
            result = run_shell_command(launch(grand), timeout_sec=20, run_id=rid)
            self.assertIn("at", notes, result)
            gpid = int(notes.get("gpid") or 0)
            ppid = int(notes.get("ppid") or 0)
            self.assertGreater(gpid, 0)
            self.assertGreater(ppid, 0)
            self.assertEqual(result.get("containment"), "job", result)
            self.assertTrue(is_cancelled(rid))
            self.assertLess(time.monotonic() - float(notes["at"]), 2.0, result)
            self.assertTrue(started.is_file())
            self.assertFalse(done.is_file(), "shell grandchild wrote a file after cancel")
            self.assertFalse(result.get("ok"), result)
            self.assertIn("Stopped", str(result.get("error") or ""))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and (_still_running(gpid) or _still_running(ppid)):
                time.sleep(0.05)
            self.assertFalse(_still_running(gpid), f"grandchild {gpid} still alive after cancel")
            self.assertFalse(_still_running(ppid), f"shell {ppid} still alive after cancel")
            self.assertFalse(done.is_file())
            self.assertTrue(_still_running(int(other_proc.pid)), "cancel killed an unrelated process")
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
            if rid:
                finish_run(rid)
            if other_id:
                finish_run(other_id)
            set_current_ids(run_id="", chat_id="")
            shutil.rmtree(marks, ignore_errors=True)


class IdeRunStopTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch

        self._mode_patch = patch("agents.execution_policy.get_run_mode", return_value="agent")
        self._mode_patch.start()
        self.addCleanup(self._mode_patch.stop)

    def test_the_ide_run_stop_kills_that_child_before_it_writes(self):
        # POST /workspace/run is the IDE Run button. Stop is
        # POST /agent/runs/{id}/stop. A spawn with no explicit id and no
        # current run still runs: cancelling a different run leaves hi.py.
        import asyncio
        import os
        import subprocess
        from unittest.mock import patch

        from agents.run_control import (
            cancel_run,
            finish_run,
            get_run,
            list_active,
            set_current_ids,
            start_run,
        )
        from main import WorkspaceRunRequest, api_stop_run, api_workspace_run
        from tools.win_subprocess import popen_hidden
        from tools.workspace_run import run_tree_file

        root = Path(tempfile.mkdtemp(prefix="prom-ide-stop-"))
        marks = Path(tempfile.mkdtemp(prefix="prom-ide-stop-marks-"))
        started = marks / "started"
        done = marks / "done"
        other_proc: subprocess.Popen | None = None
        other_id = ""
        child_pid = 0
        try:
            (root / "hi.py").write_text("print('still-ran')\n", encoding="utf-8")
            other = start_run(chat_id="ide-stop-other")
            other_id = str(other["run_id"])
            cancel_run(other_id, "user_stop")
            set_current_ids(run_id="", chat_id="")
            fast = run_tree_file(root, "hi.py", timeout_sec=20)
            self.assertTrue(fast.get("ok"), fast)
            self.assertIn("still-ran", fast.get("stdout") or "")

            (root / "slow.py").write_text(
                "import os\n"
                "import pathlib\n"
                "import time\n"
                f"pathlib.Path({str(started)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
                "time.sleep(5)\n"
                f"pathlib.Path({str(done)!r}).write_text('done', encoding='utf-8')\n"
                "print('finished')\n",
                encoding="utf-8",
            )
            other_proc = popen_hidden(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            before = {str(rec.get("run_id") or "") for rec in list_active()}
            notes: dict[str, object] = {}

            async def _go():
                return await api_workspace_run(
                    WorkspaceRunRequest(rel_path="slow.py", timeout_sec=20)
                )

            def _run() -> None:
                notes["result"] = asyncio.run(_go())

            worker = threading.Thread(target=_run)
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                worker.start()
                deadline = time.monotonic() + 15
                rid = ""
                while time.monotonic() < deadline:
                    if started.is_file():
                        child_pid = int(started.read_text(encoding="utf-8") or "0")
                        fresh = [
                            rec
                            for rec in list_active()
                            if str(rec.get("run_id") or "") not in before
                        ]
                        if len(fresh) == 1:
                            rid = str(fresh[0].get("run_id") or "")
                            notes["at"] = time.monotonic()
                            notes["stopped"] = asyncio.run(api_stop_run(rid))
                            break
                    time.sleep(0.02)
                worker.join(timeout=8)
            notes["alive"] = worker.is_alive()
            result = notes.get("result") if isinstance(notes.get("result"), dict) else {}
            self.assertIn("at", notes, {"notes": notes, "done": done.is_file(), "result": result})
            self.assertFalse(notes["alive"], "workspace run did not return after Stop")
            self.assertGreater(child_pid, 0)
            self.assertTrue(isinstance(notes.get("stopped"), dict), notes.get("stopped"))
            stopped = notes["stopped"]
            assert isinstance(stopped, dict)
            self.assertEqual(stopped.get("run_id"), rid)
            self.assertTrue(stopped.get("cancelled"), stopped)
            self.assertLess(time.monotonic() - float(notes["at"]), 2.0, result)
            self.assertTrue(started.is_file())
            self.assertFalse(done.is_file(), "IDE run wrote a file after Stop")
            self.assertFalse(result.get("ok"), result)
            self.assertEqual(result.get("run_id"), rid)
            self.assertIn("Stopped", str(result.get("error") or ""))
            self.assertNotIn("finished", result.get("stdout") or "")
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and _still_running(child_pid):
                time.sleep(0.05)
            self.assertFalse(_still_running(child_pid), f"IDE child {child_pid} still alive after Stop")
            self.assertFalse(done.is_file())
            self.assertTrue(
                _still_running(int(other_proc.pid)),
                "Stop killed an unrelated process",
            )
            self.assertNotIn(rid, {str(rec.get("run_id") or "") for rec in list_active()})
            stored = get_run(rid) or {}
            self.assertEqual(stored.get("status"), "cancelled", stored)
        finally:
            if other_proc is not None and other_proc.poll() is None:
                other_proc.kill()
                try:
                    other_proc.wait(timeout=2)
                except Exception:
                    pass
            if child_pid and _still_running(child_pid):
                try:
                    os.kill(child_pid, 15)
                except OSError:
                    pass
            if other_id:
                finish_run(other_id)
            set_current_ids(run_id="", chat_id="")
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(marks, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
