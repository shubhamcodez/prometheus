"""Interactive PTY/ConPTY shell sessions and pipe fallback."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class PtyHostOpenTests(unittest.TestCase):
    def test_force_pipe_reports_unavailable(self):
        from tools.pty_host import open_pty_host, pty_forced_off

        with patch.dict(os.environ, {"PROMETHEUS_FORCE_PIPE_SHELL": "1"}):
            self.assertTrue(pty_forced_off())
            out = open_pty_host([sys.executable, "-c", "pass"], cwd=tempfile.gettempdir())
        self.assertFalse(out.ok)
        self.assertIn("FORCE_PIPE", (out.error or "").upper())

    def test_open_pty_or_clear_error(self):
        from tools.pty_host import open_pty_host

        with patch.dict(os.environ, {"PROMETHEUS_FORCE_PIPE_SHELL": "0"}, clear=False):
            os.environ.pop("PROMETHEUS_FORCE_PIPE_SHELL", None)
            if sys.platform == "win32":
                argv = ["powershell", "-NoLogo", "-NoProfile", "-NoExit", "-Command", ""]
            else:
                argv = [os.environ.get("SHELL") or "/bin/sh", "-i"]
            out = open_pty_host(argv, cwd=tempfile.gettempdir(), cols=60, rows=20)
        if not out.ok:
            self.assertTrue(out.error)
            return
        try:
            self.assertIn(out.backend, {"conpty", "unix_pty"})
            self.assertIsNotNone(out.host)
            out.host.write(b"\r")
            # Drain without asserting content — prompt text varies by host.
            _ = out.host.read_available(4096)
            self.assertTrue(out.host.resize(70, 22) or out.backend == "conpty")
        finally:
            out.host.close()


class ShellSessionPtyTests(unittest.TestCase):
    def test_start_prefers_pty_and_falls_back_cleanly(self):
        from tools.shell_runner import poll_shell_session, resize_shell_session, start_shell_session, stop_shell_session

        with (
            patch.dict(os.environ, {"PROMETHEUS_FORCE_PIPE_SHELL": "1", "PROMETHEUS_ENABLE_SHELL": "1"}),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
        ):
            started = start_shell_session(cols=80, rows=24)
        self.assertTrue(started.get("ok"), started)
        self.assertFalse(started.get("pty"))
        self.assertEqual(started.get("backend"), "pipe")
        self.assertTrue(started.get("fallback"))
        try:
            polled = poll_shell_session(started["id"], 0)
            self.assertTrue(polled.get("ok"), polled)
            self.assertFalse(polled.get("pty"))
            resized = resize_shell_session(started["id"], 100, 30)
            self.assertTrue(resized.get("ok"))
            self.assertFalse(resized.get("resized"))
        finally:
            stop_shell_session(started["id"])

    def test_disabled_shell_refuses_session(self):
        from tools.shell_runner import start_shell_session

        with patch.dict(os.environ, {"PROMETHEUS_ENABLE_SHELL": "0"}):
            out = start_shell_session()
        self.assertFalse(out.get("ok"))
        self.assertIn("disabled", (out.get("error") or "").lower())

    def test_pty_session_round_trip_when_available(self):
        from tools.shell_runner import (
            poll_shell_session,
            resize_shell_session,
            start_shell_session,
            stop_shell_session,
            write_shell_session,
        )

        env = {"PROMETHEUS_ENABLE_SHELL": "1"}
        os.environ.pop("PROMETHEUS_FORCE_PIPE_SHELL", None)
        with (
            patch.dict(os.environ, env, clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
        ):
            started = start_shell_session(cols=80, rows=24)
        if not started.get("ok"):
            self.skipTest(started.get("error") or "shell off")
        try:
            if not started.get("pty"):
                self.skipTest(started.get("fallback") or "no pty on this host")
            self.assertIn(started.get("backend"), {"conpty", "unix_pty"})
            resize_shell_session(started["id"], 90, 28)
            if started.get("shell") == "powershell":
                wrote = write_shell_session(started["id"], "Write-Output 'pty-ok'")
            else:
                wrote = write_shell_session(started["id"], "printf '%s\\n' pty-ok")
            self.assertTrue(wrote.get("ok"), wrote)
            self.assertTrue(wrote.get("pty"))
            # Output may land in the write response and/or the poll buffer (ANSI OK).
            import re
            import time

            blob = wrote.get("output") or ""
            after = 0
            for _ in range(40):
                polled = poll_shell_session(started["id"], after)
                self.assertTrue(polled.get("ok"), polled)
                after = polled.get("after") or after
                blob += polled.get("text") or ""
                plain = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\].*?(?:\x07|\x1b\\)", "", blob)
                if "pty-ok" in plain:
                    break
                time.sleep(0.05)
            plain = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\].*?(?:\x07|\x1b\\)", "", blob)
            self.assertIn("pty-ok", plain)
        finally:
            stop_shell_session(started["id"])


class PtyApiShapeTests(unittest.TestCase):
    def test_main_routes_import(self):
        from main import app

        paths = {getattr(route, "path", "") for route in app.routes}
        self.assertIn("/shell/session", paths)
        self.assertIn("/shell/session/{session_id}/poll", paths)
        self.assertIn("/shell/session/{session_id}/resize", paths)
        self.assertIn("/shell/session/{session_id}/raw", paths)


if __name__ == "__main__":
    unittest.main()
