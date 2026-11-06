"""QA-31: packaged terminal sessions died because OpenConsole.exe was not bundled."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tools import pty_host


class _FakeHost:
    def __init__(self, code):
        self.code = code
        self.closed = False

    def poll(self):
        return self.code

    def close(self):
        self.closed = True


class ConsoleHostTests(unittest.TestCase):
    def _fake_winpty(self, td, files):
        for name in files:
            (Path(td) / name).write_bytes(b"x")
        mod = types.ModuleType("winpty")
        mod.__file__ = str(Path(td) / "__init__.py")
        return mod

    def test_missing_openconsole_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            mod = self._fake_winpty(td, ["conpty.dll"])
            with mock.patch.dict(sys.modules, {"winpty": mod}):
                with self.assertRaises(RuntimeError):
                    pty_host._winpty_console_host_ok()

    def test_complete_bundle_passes(self):
        with tempfile.TemporaryDirectory() as td:
            mod = self._fake_winpty(td, ["conpty.dll", "OpenConsole.exe"])
            with mock.patch.dict(sys.modules, {"winpty": mod}):
                pty_host._winpty_console_host_ok()

    def test_dead_shell_falls_back_to_ctypes(self):
        dead = _FakeHost(1)
        alive = _FakeHost(None)
        with mock.patch.object(pty_host, "_winpty_console_host_ok"), \
             mock.patch.object(pty_host, "_WinptyHost", return_value=dead), \
             mock.patch.object(pty_host, "_ConPtyHost", return_value=alive):
            res = pty_host._open_conpty(["x"], cwd=".", cols=80, rows=24, env=None)
        self.assertTrue(res.ok)
        self.assertEqual(res.backend, "conpty_ctypes")
        self.assertTrue(dead.closed)

    def test_spec_bundles_openconsole(self):
        spec = (Path(__file__).resolve().parents[1] / "prometheus-backend.spec").read_text(encoding="utf-8")
        self.assertIn("OpenConsole.exe", spec)
        self.assertIn("binaries=binaries", spec)


if __name__ == "__main__":
    unittest.main()