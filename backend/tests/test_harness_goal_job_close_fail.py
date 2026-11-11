"""A failed pipe-host job close must kill the process before the pipes close.

The original job handle is still closed when ``_close_job`` raises.
"""
from __future__ import annotations

import threading
import unittest
from unittest.mock import patch


class FailedJobCloseOrderTests(unittest.TestCase):
    def test_failed_job_close_kills_before_the_pipes(self):
        # stop_shell_session calls close. _release_job calls _close_job. When
        # that close raises, stop falls through to _kill_proc. The recorded
        # order is the job-close attempt, then the process kill, then the
        # stdin, stdout, and stderr closes. A fake process keeps this off a
        # real shell.
        from tools.shell_runner import _SESSIONS, _ShellSession, stop_shell_session

        order: list[str] = []
        read_done = threading.Event()
        job = object()
        held_job: list[object] = []

        class _Stream:
            def __init__(self, name: str) -> None:
                self.name = name

            def readline(self, limit: int = -1) -> bytes:
                read_done.set()
                return b""

            def close(self) -> None:
                order.append("close-" + self.name)

        class _Proc:
            def __init__(self) -> None:
                self.stdin = _Stream("stdin")
                self.stdout = _Stream("stdout")
                self.stderr = _Stream("stderr")
                self.returncode = None

            def poll(self):
                order.append("poll")
                return None

            def kill(self) -> None:
                order.append("kill")
                self.returncode = 1

            def wait(self, timeout: float | None = None):
                order.append("wait")
                return self.returncode

        sid = "harness-252-job-close"
        stopped: dict = {}
        _SESSIONS.pop(sid, None)
        try:
            session = _ShellSession(_Proc(), "powershell", job)
            self.assertTrue(read_done.wait(timeout=2), "pipe reader did not finish")
            _SESSIONS[sid] = session

            def fail_close(held: object) -> None:
                order.append("close-job")
                held_job.append(held)
                raise RuntimeError("job close failed")

            with patch("tools.code_exec._close_job", side_effect=fail_close):
                stopped = stop_shell_session(sid)
        finally:
            _SESSIONS.pop(sid, None)

        self.assertEqual(held_job, [job])
        self.assertTrue(stopped.get("ok"), stopped)
        self.assertEqual(
            order,
            [
                "close-job",
                "kill",
                "close-stdin",
                "close-stdout",
                "close-stderr",
                "wait",
            ],
        )

    def test_failed_job_close_still_closes_the_handle(self):
        # _release_job used to drop self._job before _close_job. When that
        # call raises, CloseHandle never runs and a later close cannot retry.
        # The patched close raises before CloseHandle. The original handle is
        # still closed once, and the kill is still recorded before the pipes.
        # A fake process and a fake job handle keep this off a real shell.
        from tools.shell_runner import _SESSIONS, _ShellSession, stop_shell_session

        order: list[str] = []
        read_done = threading.Event()
        job = object()
        closed: list[object] = []

        class _Stream:
            def __init__(self, name: str) -> None:
                self.name = name

            def readline(self, limit: int = -1) -> bytes:
                read_done.set()
                return b""

            def close(self) -> None:
                order.append("close-" + self.name)

        class _Proc:
            def __init__(self) -> None:
                self.stdin = _Stream("stdin")
                self.stdout = _Stream("stdout")
                self.stderr = _Stream("stderr")
                self.returncode = None

            def poll(self):
                order.append("poll")
                return None

            def kill(self) -> None:
                order.append("kill")
                self.returncode = 1

            def wait(self, timeout: float | None = None):
                order.append("wait")
                return self.returncode

        sid = "harness-253-job-handle"
        stopped: dict = {}
        _SESSIONS.pop(sid, None)
        try:
            session = _ShellSession(_Proc(), "powershell", job)
            self.assertTrue(read_done.wait(timeout=2), "pipe reader did not finish")
            _SESSIONS[sid] = session

            def fail_close(held: object) -> None:
                order.append("close-job")
                self.assertIs(held, job)
                raise RuntimeError("job close failed")

            def close_handle(held: object) -> None:
                order.append("CloseHandle")
                closed.append(held)

            with (
                patch("tools.code_exec._close_job", side_effect=fail_close),
                patch("tools.code_exec._kernel32.CloseHandle", side_effect=close_handle),
            ):
                stopped = stop_shell_session(sid)
        finally:
            _SESSIONS.pop(sid, None)

        self.assertEqual(closed, [job])
        self.assertIsNone(session._job)
        self.assertTrue(stopped.get("ok"), stopped)
        self.assertEqual(
            order,
            [
                "close-job",
                "CloseHandle",
                "kill",
                "close-stdin",
                "close-stdout",
                "close-stderr",
                "wait",
            ],
        )


if __name__ == "__main__":
    unittest.main()
