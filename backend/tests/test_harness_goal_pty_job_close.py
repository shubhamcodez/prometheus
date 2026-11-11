"""ConPTY job handles still open when ``_close_job`` raises.

``_assign_kill_job`` calls ``_close_job`` and then drops the local job.
``_release_kill_job`` clears ``self._job`` and then calls ``_close_job``.
A raise before ``CloseHandle`` leaves the original handle unclosed. A bare
host, a fake process handle, and a fake job keep this off a real shell and
off a real ConPTY.
"""
from __future__ import annotations

import sys
import unittest
from unittest.mock import patch


def _need_jobs(test: unittest.TestCase) -> None:
    if sys.platform != "win32":
        test.skipTest("job objects are Windows-only")
    from tools.code_exec import _kernel32

    if _kernel32 is None:
        test.skipTest("job objects are Windows-only")


class _FakeProc:
    """Process-handle stand-in. It is not a live process."""

    def __init__(self, value: int) -> None:
        self.value = value


class _Call:
    def __init__(self, order: list[str], name: str) -> None:
        self._order = order
        self._name = name
        self.argtypes = None
        self.restype = None

    def __call__(self, *_args, **_kwargs):
        self._order.append(self._name)
        return 1


class _K32:
    def __init__(self, order: list[str]) -> None:
        self.CancelIoEx = _Call(order, "cancel-io")
        self.TerminateProcess = _Call(order, "terminate")
        self.CloseHandle = _Call(order, "close-pipe")
        self.ClosePseudoConsole = _Call(order, "close-pseudo")
        self.DeleteProcThreadAttributeList = _Call(order, "delete-attr")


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


def _bare_host():
    from tools.pty_host import _ConPtyHost

    host = _ConPtyHost.__new__(_ConPtyHost)
    host._closed = False
    host._job = None
    host._proc_handle = _FakeProc(11)
    host._thread_handle = _FakeProc(12)
    host._our_read = _FakeProc(21)
    host._our_write = _FakeProc(22)
    host._hpcon = _FakeProc(23)
    host._attr_list = None
    host._reader = None
    host._exit_code = None
    return host


class PtyJobCloseTests(unittest.TestCase):
    def _assign(self, close_job):
        _need_jobs(self)
        order: list[str] = []
        closed: list[object] = []
        job = object()
        host = _bare_host()
        raised: Exception | None = None

        def close_handle(held: object) -> None:
            order.append("CloseHandle")
            closed.append(held)

        def wrapped(held: object) -> None:
            close_job(held, order)

        with (
            patch("tools.code_exec._open_kill_job", return_value=job),
            patch("tools.code_exec._assign_job", return_value=False),
            patch("tools.code_exec._close_job", side_effect=wrapped),
            patch("tools.code_exec._kernel32.CloseHandle", side_effect=close_handle),
        ):
            try:
                host._assign_kill_job()
            except Exception as exc:
                raised = exc
        return {
            "host": host,
            "raised": raised,
            "order": order,
            "closed": closed,
            "job": job,
        }

    def _kill(self, close_job):
        _need_jobs(self)
        order: list[str] = []
        closed: list[object] = []
        job = object()
        host = _bare_host()
        host._job = job
        host._k32 = _K32(order)
        raised: Exception | None = None

        def close_handle(held: object) -> None:
            order.append("CloseHandle")
            closed.append(held)

        def wrapped(held: object) -> None:
            close_job(held, order)

        with (
            patch("tools.code_exec._close_job", side_effect=wrapped),
            patch("tools.code_exec._kernel32.CloseHandle", side_effect=close_handle),
        ):
            try:
                host.kill()
            except Exception as exc:
                raised = exc
        return {
            "host": host,
            "raised": raised,
            "order": order,
            "closed": closed,
            "job": job,
        }

    def test_raised_close_still_closes_the_original_job(self):
        # Assign failure and kill both used to skip CloseHandle when the
        # helper raised. The process is not in the job on assign failure, so
        # that path still must not kill or close pipes. Kill still stops
        # before the pipes when the helper raises; the handle is closed once.
        assign = self._assign(_fail_close)
        release = self._kill(_fail_close)
        self.assertIsInstance(
            assign["raised"],
            RuntimeError,
            f"{type(assign['raised']).__name__}: {assign['raised']}; order={assign['order']}",
        )
        self.assertIn("job close failed", str(assign["raised"]))
        self.assertEqual(
            assign["closed"],
            [assign["job"]],
            f"assign closed={assign['closed']}; order={assign['order']}",
        )
        self.assertEqual(assign["order"], ["close-job", "CloseHandle"])
        self.assertIsNone(assign["host"]._job)
        self.assertIsInstance(
            release["raised"],
            RuntimeError,
            f"{type(release['raised']).__name__}: {release['raised']}; order={release['order']}",
        )
        self.assertIn("job close failed", str(release["raised"]))
        self.assertEqual(
            release["closed"],
            [release["job"]],
            f"release closed={release['closed']}; order={release['order']}",
        )
        self.assertEqual(release["order"], ["close-job", "CloseHandle"])
        self.assertNotIn("close-pipe", release["order"])
        self.assertNotIn("terminate", release["order"])
        self.assertIsNone(release["host"]._job)

    def test_returned_close_closes_once_before_the_pipes(self):
        # A returned _close_job is the one close. Assign failure still leaves
        # the host with no job and does not kill. Kill still closes that job
        # before the pipes, and the fallback does not CloseHandle again.
        assign = self._assign(_ok_close)
        self.assertIsNone(
            assign["raised"],
            f"{type(assign['raised']).__name__}: {assign['raised']}; order={assign['order']}",
        )
        self.assertEqual(assign["closed"], [assign["job"]])
        self.assertEqual(assign["order"].count("CloseHandle"), 1)
        self.assertEqual(assign["order"].count("close-job"), 1)
        self.assertEqual(assign["order"], ["close-job", "CloseHandle"])
        self.assertIsNone(assign["host"]._job)

        release = self._kill(_ok_close)
        self.assertIsNone(
            release["raised"],
            f"{type(release['raised']).__name__}: {release['raised']}; order={release['order']}",
        )
        self.assertEqual(release["closed"], [release["job"]])
        self.assertEqual(release["order"].count("CloseHandle"), 1)
        self.assertEqual(release["order"].count("close-job"), 1)
        self.assertIsNone(release["host"]._job)
        self.assertLess(release["order"].index("CloseHandle"), release["order"].index("close-pipe"))
        self.assertLess(release["order"].index("CloseHandle"), release["order"].index("terminate"))
        self.assertEqual(
            release["order"],
            [
                "close-job",
                "CloseHandle",
                "cancel-io",
                "terminate",
                "close-pipe",
                "close-pipe",
                "close-pseudo",
                "close-pipe",
                "close-pipe",
            ],
        )
