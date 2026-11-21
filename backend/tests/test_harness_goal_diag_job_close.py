"""Diagnostics job handles still open when ``_close_job`` raises.

``_close_job_handle``, worker assign failure, and the test-runner assign
failure and its finish close call ``_close_job`` with no direct
``CloseHandle``. A fake process and a fake job handle keep every case off a
real shell, a real ConPTY, and a real test runner.
"""
from __future__ import annotations

import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch


def _need_jobs(test: unittest.TestCase) -> None:
    if sys.platform != "win32":
        test.skipTest("job objects are Windows-only")
    from tools.code_exec import _kernel32

    if _kernel32 is None:
        test.skipTest("job objects are Windows-only")


class _Text:
    def __init__(self, name: str, order: list[str]) -> None:
        self.name = name
        self._order = order

    def read(self, _n: int = -1) -> str:
        return ""

    def write(self, data: str) -> int:
        self._order.append("write-" + self.name)
        return len(data)

    def flush(self) -> None:
        self._order.append("flush-" + self.name)

    def close(self) -> None:
        self._order.append("close-" + self.name)


class _Proc:
    """Process stand-in. It is not a live process."""

    def __init__(self, order: list[str], *, alive: bool) -> None:
        self.stdin = _Text("stdin", order)
        self.stdout = _Text("stdout", order)
        self.stderr = _Text("stderr", order)
        self.returncode = None if alive else 0
        self._alive = alive
        self._order = order
        self._handle = None

    def poll(self):
        self._order.append("poll")
        if self._alive:
            return None
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self._order.append("kill")
        self._alive = False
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


def _jump_clock():
    ticks = iter((0.0, 100.0))

    def monotonic() -> float:
        try:
            return next(ticks)
        except StopIteration:
            return 100.0

    def sleep(_sec: float) -> None:
        raise AssertionError("diagnostics loop slept")

    return monotonic, sleep


class DiagJobCloseTests(unittest.TestCase):
    def _bind(self, order, closed, close_job, *, job, assign: bool, popen):
        def close_handle(held: object) -> None:
            order.append("CloseHandle")
            closed.append(held)

        def wrapped(held: object) -> None:
            close_job(held, order)

        monotonic, sleep = _jump_clock()
        stack = ExitStack()
        stack.enter_context(patch("tools.code_exec._open_kill_job", return_value=job))
        stack.enter_context(patch("tools.code_exec._assign_job", return_value=assign))
        stack.enter_context(patch("tools.code_exec._close_job", side_effect=wrapped))
        stack.enter_context(patch("tools.code_exec._kernel32.CloseHandle", side_effect=close_handle))
        stack.enter_context(patch("tools.win_subprocess.popen_hidden", side_effect=popen))
        stack.enter_context(patch("subprocess.Popen", side_effect=_refuse_popen))
        stack.enter_context(patch("tools.diagnostics.time.monotonic", side_effect=monotonic))
        stack.enter_context(patch("tools.diagnostics.time.sleep", side_effect=sleep))
        return stack

    def _hold_worker(self, proc, job):
        import tools.diagnostics as diagnostics

        with diagnostics._WORKER_LOCK:
            saved = (diagnostics._WORKER, diagnostics._WORKER_JOB, diagnostics._TEST_RUN_ID)
            diagnostics._WORKER = proc
            diagnostics._WORKER_JOB = job
            diagnostics._TEST_RUN_ID = None
        return saved

    def _restore_worker(self, saved) -> None:
        import tools.diagnostics as diagnostics

        with diagnostics._WORKER_LOCK:
            diagnostics._WORKER, diagnostics._WORKER_JOB, diagnostics._TEST_RUN_ID = saved

    def _worker(self, close_job, call, *, alive: bool, assign: bool, hold_job: bool, popen=_refuse_popen):
        _need_jobs(self)
        import tools.diagnostics as diagnostics

        order: list[str] = []
        closed: list[object] = []
        job = object()
        proc = _Proc(order, alive=alive)
        raised: Exception | None = None
        result = None
        saved = self._hold_worker(proc, job if hold_job else None)
        try:
            with self._bind(order, closed, close_job, job=job, assign=assign, popen=popen):
                try:
                    result = call(diagnostics, proc)
                except Exception as exc:
                    raised = exc
            with diagnostics._WORKER_LOCK:
                left = diagnostics._WORKER_JOB
        finally:
            self._restore_worker(saved)
        return {
            "raised": raised,
            "order": order,
            "closed": closed,
            "job": job,
            "result": result,
            "worker_job": left,
        }

    def _runner(self, close_job, *, alive: bool, assign: bool):
        _need_jobs(self)
        import tools.diagnostics as diagnostics

        order: list[str] = []
        closed: list[object] = []
        job = object()
        proc = _Proc(order, alive=alive)
        spawned: list[str] = []
        raised: Exception | None = None
        result = None

        def popen(*_args, **_kwargs):
            spawned.append("popen")
            return proc

        saved = self._hold_worker(None, None)
        try:
            with self._bind(order, closed, close_job, job=job, assign=assign, popen=popen):
                try:
                    result = diagnostics._run_command(Path("."), ["harness-not-a-test"], 5)
                except Exception as exc:
                    raised = exc
        finally:
            self._restore_worker(saved)
        return {
            "raised": raised,
            "order": order,
            "closed": closed,
            "job": job,
            "result": result,
            "spawned": spawned,
        }

    def _assert_raised(self, name: str, got: dict, order: list[str]) -> None:
        self.assertIsInstance(
            got["raised"],
            RuntimeError,
            f"{name}: {type(got['raised']).__name__}: {got['raised']}; order={got['order']}",
        )
        self.assertIn("job close failed", str(got["raised"]))
        self.assertEqual(
            got["closed"],
            [got["job"]],
            f"{name}: closed={got['closed']}; order={got['order']}",
        )
        self.assertEqual(got["order"], order, f"{name}: order={got['order']}")
        self.assertEqual(got["order"].count("CloseHandle"), 1)
        self.assertEqual(got["order"].count("close-job"), 1)
        self.assertNotIn("kill", got["order"])
        self.assertNotIn("close-stdout", got["order"])
        self.assertNotIn("close-stderr", got["order"])

    def test_raised_close_still_closes_the_original_job(self):
        # These sites called _close_job and then dropped the only reference
        # when that helper raised before CloseHandle. Close the original job
        # once. The error still leaves before a kill or a pipe close.
        def kill(diag, _proc):
            diag._kill_test_worker()

        def shutdown(diag, _proc):
            diag.shutdown_test_worker()

        def ensure(diag, _proc):
            return diag._ensure_test_worker()

        def arm(diag, proc):
            diag._arm_worker_job(proc)

        sites = (
            (
                "worker-kill",
                lambda: self._worker(_fail_close, kill, alive=True, assign=False, hold_job=True),
                ["close-job", "CloseHandle"],
            ),
            (
                "worker-shutdown",
                lambda: self._worker(_fail_close, shutdown, alive=True, assign=False, hold_job=True),
                ["close-job", "CloseHandle"],
            ),
            (
                "worker-ensure",
                lambda: self._worker(
                    _fail_close,
                    ensure,
                    alive=False,
                    assign=False,
                    hold_job=True,
                    popen=_refuse_popen,
                ),
                ["poll", "close-job", "CloseHandle"],
            ),
            (
                "worker-assign",
                lambda: self._worker(_fail_close, arm, alive=True, assign=False, hold_job=False),
                ["close-job", "CloseHandle"],
            ),
            # runner-* uses spawn_limited: a raising _close_job still CloseHandles
            # once, then the child is reaped (kill/pipes) so the handle cannot leak.
            (
                "runner-assign",
                lambda: self._runner(_fail_close, alive=False, assign=False),
                ["close-job", "CloseHandle", "kill", "wait", "close-stdout", "close-stderr", "close-stdin"],
            ),
            (
                "runner-exit",
                lambda: self._runner(_fail_close, alive=False, assign=True),
                ["poll", "close-job", "CloseHandle", "close-stdout", "close-stderr", "close-stdin"],
            ),
            (
                "runner-timeout",
                lambda: self._runner(_fail_close, alive=True, assign=True),
                ["poll", "close-job", "CloseHandle", "kill", "wait", "close-stdout", "close-stderr", "close-stdin"],
            ),
        )
        for name, run, order in sites:
            with self.subTest(site=name):
                got = run()
                if name.startswith("runner-"):
                    # spawn_limited re-raises after CloseHandle + child teardown.
                    self.assertIsInstance(
                        got["raised"],
                        RuntimeError,
                        f"{name}: {type(got['raised']).__name__}: {got['raised']}; order={got['order']}",
                    )
                    self.assertIn("job close failed", str(got["raised"]))
                    self.assertEqual(got["order"], order, f"{name}: order={got['order']}")
                    self.assertEqual(got["order"].count("CloseHandle"), 1)
                    self.assertEqual(got["order"].count("close-job"), 1)
                    self.assertEqual(got["spawned"], ["popen"], got)
                else:
                    self._assert_raised(name, got, order)
                if name == "worker-assign":
                    self.assertIsNone(got["worker_job"], got)

    def test_returned_close_closes_once_before_the_pipes(self):
        # A returned _close_job is the one close. The fallback must not
        # CloseHandle again. A kill still follows the job, and pipes stay after that.
        def kill(diag, _proc):
            diag._kill_test_worker()

        def arm(diag, proc):
            diag._arm_worker_job(proc)

        with self.subTest(site="worker-kill"):
            got = self._worker(_ok_close, kill, alive=True, assign=False, hold_job=True)
            self.assertIsNone(got["raised"], f"{got['raised']}; order={got['order']}")
            self.assertEqual(got["closed"], [got["job"]])
            self.assertEqual(got["order"].count("CloseHandle"), 1)
            self.assertEqual(got["order"].count("close-job"), 1)
            self.assertLess(got["order"].index("CloseHandle"), got["order"].index("kill"))
            self.assertLess(got["order"].index("kill"), got["order"].index("close-stdin"))
            self.assertEqual(
                got["order"],
                [
                    "close-job",
                    "CloseHandle",
                    "poll",
                    "kill",
                    "wait",
                    "close-stdin",
                    "close-stdout",
                    "close-stderr",
                ],
            )

        with self.subTest(site="worker-assign"):
            got = self._worker(_ok_close, arm, alive=True, assign=False, hold_job=False)
            self.assertIsNone(got["raised"], f"{got['raised']}; order={got['order']}")
            self.assertEqual(got["closed"], [got["job"]])
            self.assertEqual(got["order"].count("CloseHandle"), 1)
            self.assertEqual(got["order"].count("close-job"), 1)
            self.assertNotIn("kill", got["order"])
            self.assertIsNone(got["worker_job"])
            self.assertEqual(got["order"], ["close-job", "CloseHandle"])

        with self.subTest(site="runner-assign"):
            got = self._runner(_ok_close, alive=False, assign=False)
            self.assertIsNone(got["raised"], f"{got['raised']}; order={got['order']}")
            self.assertEqual(got["closed"], [got["job"]])
            self.assertEqual(got["order"].count("CloseHandle"), 1)
            self.assertEqual(got["order"].count("close-job"), 1)
            self.assertLess(got["order"].index("CloseHandle"), got["order"].index("kill"))
            self.assertEqual(got["spawned"], ["popen"])
            self.assertFalse(got["result"].get("ok"), got["result"])
            self.assertEqual(got["result"].get("containment"), "blocked")
            self.assertEqual(
                got["order"],
                [
                    "close-job",
                    "CloseHandle",
                    "kill",
                    "wait",
                    "close-stdout",
                    "close-stderr",
                    "close-stdin",
                ],
            )

        with self.subTest(site="runner-exit"):
            got = self._runner(_ok_close, alive=False, assign=True)
            self.assertIsNone(got["raised"], f"{got['raised']}; order={got['order']}")
            self.assertEqual(got["closed"], [got["job"]])
            self.assertEqual(got["order"].count("CloseHandle"), 1)
            self.assertEqual(got["order"].count("close-job"), 1)
            self.assertNotIn("kill", got["order"])
            self.assertLess(got["order"].index("CloseHandle"), got["order"].index("close-stdout"))
            self.assertTrue(got["result"].get("ok"), got["result"])
            self.assertEqual(got["result"].get("containment"), "job")
            self.assertEqual(
                got["order"],
                [
                    "poll",
                    "close-job",
                    "CloseHandle",
                    "close-stdout",
                    "close-stderr",
                    "close-stdin",
                ],
            )

        with self.subTest(site="runner-timeout"):
            got = self._runner(_ok_close, alive=True, assign=True)
            self.assertIsNone(got["raised"], f"{got['raised']}; order={got['order']}")
            self.assertEqual(got["closed"], [got["job"]])
            self.assertEqual(got["order"].count("CloseHandle"), 1)
            self.assertEqual(got["order"].count("close-job"), 1)
            self.assertLess(got["order"].index("CloseHandle"), got["order"].index("kill"))
            self.assertLess(got["order"].index("kill"), got["order"].index("close-stdout"))
            self.assertFalse(got["result"].get("ok"), got["result"])
            self.assertEqual(got["result"].get("error"), "timeout")
            self.assertIn("[timeout]", got["result"].get("stderr") or "")
            self.assertEqual(got["result"].get("containment"), "job")
            self.assertEqual(
                got["order"],
                [
                    "poll",
                    "close-job",
                    "CloseHandle",
                    "kill",
                    "wait",
                    "close-stdout",
                    "close-stderr",
                    "close-stdin",
                ],
            )
