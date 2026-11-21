"""Job handles still open when ``_close_job`` raises on the paths section 254 left.

``spawn_limited`` assign-failure and its normal-exit ``finally``, and
``start_shell_session`` when ``popen_hidden`` fails or the job cannot be
assigned, call ``_close_job`` with no direct ``CloseHandle``. A fake process
and a fake job handle keep every test off a real shell.
"""
from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


def _need_jobs(test: unittest.TestCase) -> None:
    if sys.platform != "win32":
        test.skipTest("job objects are Windows-only")
    from tools.code_exec import _kernel32

    if _kernel32 is None:
        test.skipTest("job objects are Windows-only")


class _TextStream:
    def __init__(self, name: str, order: list[str]) -> None:
        self.name = name
        self._order = order

    def read(self, _n: int = -1) -> str:
        return ""

    def close(self) -> None:
        self._order.append("close-" + self.name)


class _SpawnProc:
    def __init__(self, order: list[str]) -> None:
        self.stdin = _TextStream("stdin", order)
        self.stdout = _TextStream("stdout", order)
        self.stderr = _TextStream("stderr", order)
        self.returncode = None
        self._order = order

    def poll(self):
        self._order.append("poll")
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self._order.append("kill")
        self.returncode = 1

    def wait(self, timeout: float | None = None):
        self._order.append("wait")
        return self.returncode


class _ByteStream:
    def __init__(self, name: str, order: list[str], read_done: threading.Event) -> None:
        self.name = name
        self._order = order
        self._read_done = read_done

    def readline(self, limit: int = -1) -> bytes:
        self._read_done.set()
        return b""

    def close(self) -> None:
        self._order.append("close-" + self.name)


class _SessionProc:
    def __init__(self, order: list[str], read_done: threading.Event) -> None:
        self.stdin = _ByteStream("stdin", order, read_done)
        self.stdout = _ByteStream("stdout", order, read_done)
        self.stderr = None
        self.returncode = None
        self._order = order

    def poll(self):
        self._order.append("poll")
        return None if self.returncode is None else self.returncode

    def kill(self) -> None:
        self._order.append("kill")
        self.returncode = 1

    def wait(self, timeout: float | None = None):
        self._order.append("wait")
        return self.returncode


def _fail_close(held: object, order: list[str]) -> None:
    if not held:
        return
    order.append("close-job")
    raise RuntimeError("job close failed")


def _ok_close(held: object, order: list[str]) -> None:
    if not held:
        return
    order.append("close-job")
    from tools.code_exec import _kernel32

    _kernel32.CloseHandle(held)


def _refuse_popen(*_args, **_kwargs):
    raise AssertionError("real process refused")


class _PtyMiss:
    ok = False
    host = None
    error = "pty skipped"
    backend = ""


class SpawnAssignJobCloseTests(unittest.TestCase):
    def _spawn(self, close_job):
        _need_jobs(self)
        from tools.code_exec import spawn_limited

        order: list[str] = []
        closed: list[object] = []
        job = object()
        result = None
        raised: Exception | None = None

        def close_handle(held: object) -> None:
            order.append("CloseHandle")
            closed.append(held)

        def popen(*_args, **_kwargs):
            return _SpawnProc(order)

        def wrapped(held: object) -> None:
            close_job(held, order)

        with (
            patch("tools.code_exec._open_kill_job", return_value=job),
            patch("tools.code_exec._assign_job", return_value=False),
            patch("tools.code_exec._stopped_spawn_reason", return_value=None),
            patch("tools.code_exec._cancelled", return_value=False),
            patch("tools.win_subprocess.popen_hidden", side_effect=popen),
            patch("tools.code_exec._close_job", side_effect=wrapped),
            patch("tools.code_exec._kernel32.CloseHandle", side_effect=close_handle),
        ):
            try:
                result = spawn_limited(
                    ["harness-not-a-shell"],
                    cwd=Path("."),
                    env={},
                    timeout_sec=2,
                    run_id="harness-255-assign",
                )
            except Exception as exc:
                raised = exc
        return result, raised, order, closed, job

    def test_assign_failure_still_closes_the_handle_when_close_job_raises(self):
        # Assign keeps the process. The close used to raise before CloseHandle,
        # and the finally called the same helper, so the handle stayed open.
        result, raised, order, closed, job = self._spawn(_fail_close)
        self.assertIsNone(
            raised,
            f"{type(raised).__name__}: {raised}; closed={closed}; order={order}",
        )
        self.assertEqual(closed, [job])
        self.assertEqual(order.count("CloseHandle"), 1)
        self.assertNotIn("kill", order)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("containment"), "subprocess")
        self.assertFalse(result.get("cancelled"), result)
        self.assertFalse(result.get("timed_out"), result)
        self.assertEqual(
            order,
            [
                "close-job",
                "CloseHandle",
                "poll",
                "close-stdout",
                "close-stderr",
                "close-stdin",
            ],
        )

    def test_assign_failure_close_returns_closes_once(self):
        # A returned _close_job is the one close. The fallback and the final
        # release must not CloseHandle again.
        result, raised, order, closed, job = self._spawn(_ok_close)
        self.assertIsNone(raised, f"{type(raised).__name__}: {raised}; order={order}")
        self.assertEqual(closed, [job])
        self.assertEqual(order.count("CloseHandle"), 1)
        self.assertEqual(order.count("close-job"), 1)
        self.assertNotIn("kill", order)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("containment"), "subprocess")
        self.assertEqual(
            order,
            [
                "close-job",
                "CloseHandle",
                "poll",
                "close-stdout",
                "close-stderr",
                "close-stdin",
            ],
        )


class SpawnNormalExitJobCloseTests(unittest.TestCase):
    def _spawn(self, close_job):
        _need_jobs(self)
        from tools.code_exec import spawn_limited

        order: list[str] = []
        closed: list[object] = []
        job = object()
        result = None
        raised: Exception | None = None

        def close_handle(held: object) -> None:
            order.append("CloseHandle")
            closed.append(held)

        def popen(*_args, **_kwargs):
            return _SpawnProc(order)

        def wrapped(held: object) -> None:
            close_job(held, order)

        with (
            patch("tools.code_exec._open_kill_job", return_value=job),
            patch("tools.code_exec._assign_job", return_value=True),
            patch("tools.code_exec._stopped_spawn_reason", return_value=None),
            patch("tools.code_exec._cancelled", return_value=False),
            patch("tools.win_subprocess.popen_hidden", side_effect=popen),
            patch("tools.code_exec._close_job", side_effect=wrapped),
            patch("tools.code_exec._kernel32.CloseHandle", side_effect=close_handle),
        ):
            try:
                result = spawn_limited(
                    ["harness-not-a-shell"],
                    cwd=Path("."),
                    env={},
                    timeout_sec=2,
                    run_id="harness-255-exit",
                )
            except Exception as exc:
                raised = exc
        return result, raised, order, closed, job

    def test_normal_exit_still_closes_the_handle_when_close_job_raises(self):
        # The child has already exited. Job closes before pipes so a shell
        # grandchild cannot keep stdout open. A raising _close_job must still
        # CloseHandle once, and that error still leaves spawn_limited.
        _result, raised, order, closed, job = self._spawn(_fail_close)
        self.assertIsInstance(raised, RuntimeError, f"{type(raised).__name__}: {raised}; order={order}")
        self.assertIn("job close failed", str(raised))
        self.assertEqual(closed, [job])
        self.assertEqual(order.count("CloseHandle"), 1)
        self.assertNotIn("kill", order)
        self.assertEqual(
            order,
            [
                "poll",
                "close-job",
                "CloseHandle",
                "close-stdout",
                "close-stderr",
                "close-stdin",
            ],
        )

    def test_normal_exit_close_returns_closes_once(self):
        result, raised, order, closed, job = self._spawn(_ok_close)
        self.assertIsNone(raised, f"{type(raised).__name__}: {raised}; order={order}")
        self.assertEqual(closed, [job])
        self.assertEqual(order.count("CloseHandle"), 1)
        self.assertEqual(order.count("close-job"), 1)
        self.assertNotIn("kill", order)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("containment"), "job")
        self.assertFalse(result.get("cancelled"), result)
        self.assertFalse(result.get("timed_out"), result)
        self.assertEqual(
            order,
            [
                "poll",
                "close-job",
                "CloseHandle",
                "close-stdout",
                "close-stderr",
                "close-stdin",
            ],
        )


class SessionStartJobCloseTests(unittest.TestCase):
    def _start(self, close_job, *, popen_effect, assign_result: bool):
        _need_jobs(self)
        from tools.shell_runner import _SESSIONS, start_shell_session, stop_shell_session

        order: list[str] = []
        closed: list[object] = []
        job = object()
        read_done = threading.Event()
        before = set(_SESSIONS)
        raised: Exception | None = None
        result = None
        had_session = False
        job_left = None
        pre_order: list[str] = []
        pre_closed: list[object] = []
        post_order: list[str] = []
        post_closed: list[object] = []

        def close_handle(held: object) -> None:
            order.append("CloseHandle")
            closed.append(held)

        def wrapped(held: object) -> None:
            close_job(held, order)

        def popen(*_args, **_kwargs):
            effect = popen_effect
            if isinstance(effect, BaseException):
                raise effect
            return effect(order, read_done)

        try:
            with (
                patch.dict(os.environ, {"PROMETHEUS_FORCE_PIPE_SHELL": "1"}),
                patch("tools.shell_runner.is_shell_enabled", return_value=True),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("tools.pty_host.open_pty_host", return_value=_PtyMiss()),
                patch("subprocess.Popen", side_effect=_refuse_popen),
                patch("tools.win_subprocess.popen_hidden", side_effect=popen),
                patch("tools.code_exec._open_kill_job", return_value=job),
                patch("tools.code_exec._assign_job", return_value=assign_result),
                patch("tools.code_exec._close_job", side_effect=wrapped),
                patch("tools.code_exec._kernel32.CloseHandle", side_effect=close_handle),
            ):
                try:
                    result = start_shell_session()
                except Exception as exc:
                    raised = exc
                else:
                    sid = result.get("id") if isinstance(result, dict) else None
                    if sid and sid in _SESSIONS:
                        had_session = True
                        read_done.wait(timeout=2)
                        job_left = _SESSIONS[sid]._job
                        pre_order = list(order)
                        pre_closed = list(closed)
                        stop_shell_session(sid)
                        post_order = list(order)
                        post_closed = list(closed)
                if not pre_order and not pre_closed:
                    pre_order = list(order)
                    pre_closed = list(closed)
                    post_order = list(pre_order)
                    post_closed = list(pre_closed)
        finally:
            for key in [key for key in list(_SESSIONS) if key not in before]:
                session = _SESSIONS.get(key)
                if session is not None:
                    session._job = None
                try:
                    stop_shell_session(key)
                except Exception:
                    _SESSIONS.pop(key, None)
        return {
            "result": result,
            "raised": raised,
            "order": pre_order,
            "closed": pre_closed,
            "after_order": post_order,
            "after_closed": post_closed,
            "job": job,
            "had_session": had_session,
            "job_left": job_left,
        }

    def test_start_failure_still_closes_the_handle_when_close_job_raises(self):
        # popen_hidden fails. _close_job used to raise before CloseHandle and
        # replace the start error. The original handle is closed once, and
        # the start failure is what the caller sees. No session is stored.
        out = self._start(
            _fail_close,
            popen_effect=OSError("start failed"),
            assign_result=False,
        )
        raised = out["raised"]
        self.assertIsInstance(
            raised,
            OSError,
            f"{type(raised).__name__}: {raised}; order={out['order']}; closed={out['closed']}",
        )
        self.assertEqual(str(raised), "start failed")
        self.assertIsNone(out["result"])
        self.assertFalse(out["had_session"])
        self.assertEqual(out["closed"], [out["job"]])
        self.assertEqual(out["order"], ["close-job", "CloseHandle"])

    def test_start_failure_close_returns_closes_once(self):
        out = self._start(
            _ok_close,
            popen_effect=OSError("start failed"),
            assign_result=False,
        )
        raised = out["raised"]
        self.assertIsInstance(raised, OSError, f"{type(raised).__name__}: {raised}; order={out['order']}")
        self.assertEqual(str(raised), "start failed")
        self.assertFalse(out["had_session"])
        self.assertEqual(out["closed"], [out["job"]])
        self.assertEqual(out["order"].count("CloseHandle"), 1)
        self.assertEqual(out["order"].count("close-job"), 1)
        self.assertEqual(out["order"], ["close-job", "CloseHandle"])

    def test_session_assign_failure_still_closes_the_handle_when_close_job_raises(self):
        # The process is not in the job. A raising _close_job must still
        # CloseHandle once, then the pipe session starts with no job. Stop
        # must not CloseHandle again.
        out = self._start(
            _fail_close,
            popen_effect=_SessionProc,
            assign_result=False,
        )
        raised = out["raised"]
        self.assertIsNone(
            raised,
            f"{type(raised).__name__}: {raised}; order={out['order']}; closed={out['closed']}",
        )
        self.assertTrue(out["had_session"])
        self.assertIsNone(out["job_left"])
        self.assertTrue(out["result"].get("ok"), out["result"])
        self.assertEqual(out["result"].get("backend"), "pipe")
        self.assertFalse(out["result"].get("pty"), out["result"])
        self.assertEqual(out["closed"], [out["job"]])
        self.assertEqual(out["order"].count("CloseHandle"), 1)
        self.assertNotIn("kill", out["order"])
        self.assertEqual(out["order"][:2], ["close-job", "CloseHandle"])
        self.assertEqual(out["after_closed"], [out["job"]])
        self.assertIn("kill", out["after_order"])

    def test_session_assign_failure_close_returns_closes_once(self):
        out = self._start(
            _ok_close,
            popen_effect=_SessionProc,
            assign_result=False,
        )
        raised = out["raised"]
        self.assertIsNone(
            raised,
            f"{type(raised).__name__}: {raised}; order={out['order']}; closed={out['closed']}",
        )
        self.assertTrue(out["had_session"])
        self.assertIsNone(out["job_left"])
        self.assertTrue(out["result"].get("ok"), out["result"])
        self.assertEqual(out["result"].get("backend"), "pipe")
        self.assertEqual(out["closed"], [out["job"]])
        self.assertEqual(out["order"].count("CloseHandle"), 1)
        self.assertEqual(out["order"].count("close-job"), 1)
        self.assertNotIn("kill", out["order"])
        self.assertEqual(out["after_closed"], [out["job"]])
        self.assertEqual(out["after_order"].count("CloseHandle"), 1)
