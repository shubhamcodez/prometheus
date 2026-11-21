"""spawn_limited must still close the job handle when _close_job raises.

The release used to clear the only handle and then call _close_job. A raise
skipped CloseHandle, and the finally close saw an empty handle. A fake
process and a fake job handle keep this off a real shell.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


class _Stream:
    def __init__(self, name: str, order: list[str]) -> None:
        self.name = name
        self._order = order

    def read(self, _n: int = -1) -> str:
        return ""

    def close(self) -> None:
        self._order.append("close-" + self.name)


class _Proc:
    def __init__(self, order: list[str]) -> None:
        self.stdin = _Stream("stdin", order)
        self.stdout = _Stream("stdout", order)
        self.stderr = _Stream("stderr", order)
        self.returncode = None
        self._order = order

    def poll(self):
        self._order.append("poll")
        return None

    def kill(self) -> None:
        self._order.append("kill")
        self.returncode = 1

    def wait(self, timeout: float | None = None):
        self._order.append("wait")
        return self.returncode


class SpawnJobCloseTests(unittest.TestCase):
    def _spawn_cancelled(self, close_job):
        # Cancel hits _release_job before _kill_proc. Patching the process
        # and the job keeps the check off a real shell.
        if sys.platform != "win32":
            self.skipTest("job objects are Windows-only")
        from tools.code_exec import _kernel32, spawn_limited

        if _kernel32 is None:
            self.skipTest("job objects are Windows-only")

        order: list[str] = []
        closed: list[object] = []
        job = object()

        def close_handle(held: object) -> None:
            order.append("CloseHandle")
            closed.append(held)

        def popen(*_args, **_kwargs):
            return _Proc(order)

        def wrapped(held: object) -> None:
            close_job(held, order)

        raised: BaseException | None = None
        result = None
        with (
            patch("tools.code_exec._open_kill_job", return_value=job),
            patch("tools.code_exec._assign_job", return_value=True),
            patch("tools.code_exec._stopped_spawn_reason", return_value=None),
            patch("tools.code_exec._cancelled", return_value=True),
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
                    run_id="harness-254",
                )
            except BaseException as exc:
                raised = exc
        return result, raised, order, closed, job

    def test_failed_spawn_job_close_still_closes_the_handle(self):
        # _release_job used to set the only handle to None and then call
        # _close_job. When that call raises before CloseHandle, the finally
        # close sees an empty handle. The original handle is still closed
        # once, child teardown still runs, then spawn_limited re-raises.
        def fail_close(held: object, order: list[str]) -> None:
            if not held:
                return
            order.append("close-job")
            raise RuntimeError("job close failed")

        result, raised, order, closed, job = self._spawn_cancelled(fail_close)
        self.assertIsNone(result)
        self.assertIsInstance(raised, RuntimeError, f"{type(raised).__name__}: {raised}")
        self.assertIn("job close failed", str(raised))
        self.assertEqual(closed, [job])
        self.assertEqual(
            order,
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

    def test_successful_spawn_job_close_closes_once(self):
        # A returned _close_job is the one close. The fallback must not
        # CloseHandle again, and the job close stays before the kill.
        def ok_close(held: object, order: list[str]) -> None:
            if not held:
                return
            order.append("close-job")
            from tools.code_exec import _kernel32

            _kernel32.CloseHandle(held)

        result, raised, order, closed, job = self._spawn_cancelled(ok_close)
        self.assertIsNone(raised, f"{type(raised).__name__}: {raised}; order={order}")
        self.assertEqual(closed, [job])
        self.assertFalse(result.get("ok"), result)
        self.assertTrue(result.get("cancelled"), result)
        self.assertFalse(result.get("timed_out"), result)
        self.assertEqual(result.get("error"), "Stopped by user.")
        self.assertEqual(
            order,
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


if __name__ == "__main__":
    unittest.main()
