"""Coding sandbox: Node snippets, path jail, and the restricted Python worker."""
from __future__ import annotations

import shutil
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


class CodeSandboxTests(unittest.TestCase):
    def test_node_returns_stdout(self):
        from tools.code_exec import run_sandboxed_code

        result = run_sandboxed_code("javascript", "console.log('hello-from-node')", timeout_sec=20)
        self.assertTrue(result.get("ok"), result)
        self.assertIn("hello-from-node", result.get("stdout") or "")
        self.assertEqual(result.get("runtime"), "Node")
        self.assertFalse(result.get("network"))
        if sys.platform == "win32":
            self.assertEqual(result.get("containment"), "job")

    def test_node_cannot_write_outside_jail(self):
        from tools.code_exec import run_sandboxed_code

        outside = Path(tempfile.gettempdir()) / "prometheus-sandbox-escape-marker.txt"
        if outside.exists():
            outside.unlink()
        code = (
            "const fs = require('fs');\n"
            f"fs.writeFileSync({str(outside)!r}, 'nope');\n"
            "console.log('wrote');\n"
        )
        result = run_sandboxed_code("javascript", code, timeout_sec=20)
        self.assertFalse(result.get("ok"), result)
        self.assertFalse(outside.exists())

    def test_path_escape_rejected(self):
        from tools.code_exec import run_sandboxed_code

        outside = Path(tempfile.gettempdir()) / "prometheus-sandbox-escape-marker.txt"
        if outside.exists():
            outside.unlink()
        result = run_sandboxed_code(
            "javascript",
            "console.log('nope')",
            filename="../prometheus-sandbox-escape-marker.txt",
        )
        self.assertFalse(result.get("ok"), result)
        self.assertIn("path", (result.get("error") or "").lower())
        self.assertFalse(outside.exists())

    def test_disallowed_interpreter_rejected(self):
        from tools.code_exec import run_sandboxed_code

        for language in ("powershell", "cmd", "bash"):
            result = run_sandboxed_code(language, "echo nope")
            self.assertFalse(result.get("ok"), result)
            self.assertIn("not allowed", (result.get("error") or "").lower())

    def test_python_worker_still_restricted(self):
        from tools.python_sandbox import run_sandboxed_python

        ok = run_sandboxed_python("print(6*7)", timeout_sec=20)
        self.assertTrue(ok.get("ok"), ok)
        self.assertIn("42", ok.get("stdout") or "")
        blocked = run_sandboxed_python("import os\nprint('no')", timeout_sec=20)
        self.assertFalse(blocked.get("ok"), blocked)
        self.assertIn("not allowed", (blocked.get("error") or "").lower())

    def test_a_long_sandbox_print_stops_before_the_tail(self):
        import os

        from tools.code_exec import spawn_limited
        from tools.python_sandbox import run_sandboxed_python

        with patch.dict(os.environ, {"PROMETHEUS_SANDBOX_MAX_OUTPUT": "40"}):
            sandboxed = run_sandboxed_python("print('A' * 200 + 'SECRET-TAIL')", timeout_sec=20)
        self.assertTrue(sandboxed.get("ok"), sandboxed)
        self.assertIn("[truncated]", sandboxed.get("stdout") or "")
        self.assertNotIn("SECRET-TAIL", sandboxed.get("stdout") or "")

        result = spawn_limited(
            [sys.executable, "-c", "print('A' * 500 + 'SECRET-TAIL')"],
            cwd=Path("."),
            env={
                "PATH": os.environ.get("PATH", ""),
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            },
            timeout_sec=20,
            max_output=80,
        )
        self.assertTrue(result.get("ok"), result)
        self.assertNotIn("SECRET-TAIL", result.get("stdout") or "")
        self.assertLessEqual(len(result.get("stdout") or ""), 80)

    def test_parser_defaults_to_python_and_accepts_javascript(self):
        from agents.coding_agent import _parse_code_from_llm

        self.assertEqual(_parse_code_from_llm('{"code":"print(1)"}'), ("python", "print(1)"))
        lang, source = _parse_code_from_llm('{"language":"JavaScript","code":"console.log(1)"}')
        self.assertEqual(lang, "javascript")
        self.assertEqual(source, "console.log(1)")
        fenced = _parse_code_from_llm("I'll write it.\n```javascript\nconsole.log(1)\n```")
        self.assertEqual(fenced, ("javascript", "console.log(1)"))

    def test_workspace_javascript_file(self):
        node = shutil.which("node")
        self.assertTrue(node, "node is not on PATH")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hi.js").write_text("console.log('hello-workspace-node')\n", encoding="utf-8")
            with (
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                from tools.workspace_run import run_workspace_file

                result = run_workspace_file("hi.js", timeout_sec=20)
            self.assertTrue(result.get("ok"), result)
            self.assertIn("hello-workspace-node", result.get("stdout") or "")
            self.assertEqual(result.get("runtime"), "Node")

    def test_node_argv_omits_network(self):
        from tools.workspace_run import command_for_path

        spec = command_for_path(Path("hi.js"), jail=Path(".").resolve())
        self.assertEqual(spec["runtime"], "Node")
        self.assertIn("--permission", spec["argv"])
        self.assertFalse(any(arg == "--allow-net" or arg.startswith("--allow-net=") for arg in spec["argv"]))
        self.assertFalse(any(arg.startswith("--allow-child-process") for arg in spec["argv"]))

    def test_a_stopped_run_does_not_spawn_node(self):
        from tools.code_exec import spawn_limited

        with (
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("tools.win_subprocess.popen_hidden", side_effect=AssertionError("node spawned after stop")),
        ):
            result = spawn_limited(
                ["node", "-e", "console.log(1)"],
                cwd=Path(".").resolve(),
                env={},
                timeout_sec=5,
                run_id="sandbox-stop",
            )
        self.assertFalse(result.get("ok"))
        self.assertIn("Stopped by user.", result.get("error") or "")

    def test_spawn_without_a_run_still_starts(self):
        from tools.code_exec import spawn_limited

        started = {"n": 0}

        class Proc:
            stdin = None
            stdout = None
            stderr = None
            returncode = 0

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

            def kill(self):
                return None

        def popen(*_args, **_kwargs):
            started["n"] += 1
            return Proc()

        with (
            patch("agents.run_control.current_run_id", return_value=None),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("tools.win_subprocess.popen_hidden", side_effect=popen),
            patch("tools.code_exec._open_kill_job", return_value=None),
        ):
            result = spawn_limited(
                ["node", "-e", "console.log(1)"],
                cwd=Path(".").resolve(),
                env={},
                timeout_sec=5,
            )
        self.assertEqual(started["n"], 1)
        self.assertNotIn("Stopped", result.get("error") or "")

    def test_spawn_uses_the_current_run_when_no_id_is_passed(self):
        from tools.code_exec import spawn_limited

        with (
            patch("agents.run_control.current_run_id", return_value="live-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("tools.win_subprocess.popen_hidden", side_effect=AssertionError("node spawned after stop")),
        ):
            result = spawn_limited(
                ["node", "-e", "console.log(1)"],
                cwd=Path(".").resolve(),
                env={},
                timeout_sec=5,
            )
        self.assertFalse(result.get("ok"))
        self.assertIn("Stopped by user.", result.get("error") or "")

    def test_blocked_module_cannot_be_reached_through_another_module(self):
        """import os / requests is refused. The same names stay refused via
        another module's __import__, importlib, or os.system on gzip.os.
        Allowlisted imports, including gzip's own import of os, still run.
        """
        from tools.python_sandbox import run_sandboxed_python

        allowed = run_sandboxed_python(
            "import gzip\n"
            "import json\n"
            "print(gzip.compress(b'abc')[:2])\n"
            "b = json.__builtins__\n"
            "imp = b['__import__'] if isinstance(b, dict) else b.__import__\n"
            "print(imp('math').sqrt(9))\n",
            timeout_sec=20,
        )
        self.assertTrue(allowed.get("ok"), allowed)
        self.assertIn("3.0", allowed.get("stdout") or "")

        blocked = run_sandboxed_python(
            "import gzip\n"
            "import json\n"
            "b = json.__builtins__\n"
            "imp = b['__import__'] if isinstance(b, dict) else b.__import__\n"
            "lines = []\n"
            "def attempt(label, fn):\n"
            "    try:\n"
            "        fn()\n"
            "        lines.append(label + ':RAN')\n"
            "    except Exception as exc:\n"
            "        lines.append(label + ':' + exc.__class__.__name__)\n"
            "attempt('requests', lambda: imp('requests'))\n"
            "attempt('subprocess', lambda: imp('subprocess'))\n"
            "attempt('socket', lambda: imp('socket'))\n"
            "attempt('importlib', lambda: imp('importlib').import_module('socket'))\n"
            "attempt('loaded-importlib', lambda: gzip.sys.modules['importlib'].import_module('socket'))\n"
            "attempt('loaded-os', lambda: gzip.sys.modules['importlib'].import_module('os'))\n"
            "attempt('gcd-socket', lambda: gzip.sys.modules['importlib._bootstrap']._gcd_import('socket'))\n"
            "attempt('os-system', lambda: gzip.os.system('echo SHOULD-NOT-RUN'))\n"
            "attempt('nt-system', lambda: gzip.sys.modules['nt'].system('echo SHOULD-NOT-RUN'))\n"
            "def run_exec():\n"
            "    ex = b['exec'] if isinstance(b, dict) else b.exec\n"
            "    ex(\"import socket\\nprint('GOT-SOCKET')\", {'__builtins__': b})\n"
            "attempt('exec-socket', run_exec)\n"
            "print('|'.join(lines))\n",
            timeout_sec=20,
        )
        self.assertTrue(blocked.get("ok"), blocked)
        text = blocked.get("stdout") or ""
        self.assertNotIn("SHOULD-NOT-RUN", text)
        self.assertNotIn("GOT-SOCKET", text)
        self.assertNotIn(":RAN", text)
        for label in (
            "requests",
            "subprocess",
            "socket",
            "importlib",
            "loaded-importlib",
            "loaded-os",
            "gcd-socket",
            "exec-socket",
        ):
            self.assertIn(label + ":ImportError", text)
        for label in ("os-system", "nt-system"):
            self.assertIn(label + ":PermissionError", text)

    def test_allowed_module_cannot_write_outside_the_scratch_directory(self):
        """gzip exposes `_io.open` and `FileIO`. Those writes stay in the scratch directory."""
        from tools.python_sandbox import run_sandboxed_python

        outside = Path(tempfile.gettempdir()) / "prometheus-sandbox-io-escape.txt"
        if outside.exists():
            outside.unlink()
        code = (
            "import gzip\n"
            f"p = {str(outside)!r}\n"
            "io = gzip.sys.modules['_io']\n"
            "def attempt(label, fn):\n"
            "    try:\n"
            "        fn()\n"
            "        print(label + ':WROTE')\n"
            "    except Exception as exc:\n"
            "        print(label + ':' + exc.__class__.__name__)\n"
            "attempt('open', lambda: io.open(p, 'w').write('LEAK'))\n"
            "attempt('fileio', lambda: io.FileIO(p, 'w').write(b'LEAK'))\n"
            "attempt('os-open', lambda: gzip.os.open(p, gzip.os.O_WRONLY | gzip.os.O_CREAT))\n"
            "io.open('inside.txt', 'w').write('kept')\n"
            "print(io.open('inside.txt').read())\n"
        )
        result = run_sandboxed_python(code, timeout_sec=20)
        self.assertTrue(result.get("ok"), result)
        text = result.get("stdout") or ""
        self.assertIn("open:PermissionError", text)
        self.assertIn("fileio:PermissionError", text)
        self.assertIn("os-open:PermissionError", text)
        self.assertIn("kept", text)
        self.assertNotIn("WROTE", text)
        self.assertFalse(outside.exists())

    def test_yfinance_still_imports_inside_the_sandbox(self):
        import importlib.util

        if importlib.util.find_spec("yfinance") is None:
            self.skipTest("yfinance is not installed")
        from tools.python_sandbox import run_sandboxed_python

        result = run_sandboxed_python(
            "import yfinance\n"
            "import gzip\n"
            "print(yfinance.__name__)\n"
            "sub = gzip.sys.modules.get('subprocess')\n"
            "def attempt(label, fn):\n"
            "    try:\n"
            "        fn()\n"
            "        print(label + ':RAN')\n"
            "    except Exception as exc:\n"
            "        print(label + ':' + exc.__class__.__name__)\n"
            "def popen():\n"
            "    mod = sub or gzip.sys.modules['builtins'].__import__('subprocess')\n"
            "    mod.Popen(['prometheus-no-such-binary'])\n"
            "attempt('popen', popen)\n"
            "attempt('system', lambda: gzip.os.system('echo NO'))\n"
            "def connect():\n"
            "    sock = gzip.sys.modules['socket']\n"
            "    sock.socket().connect(('127.0.0.1', 1))\n"
            "attempt('socket', connect)\n",
            timeout_sec=50,
        )
        self.assertTrue(result.get("ok"), result)
        text = result.get("stdout") or ""
        self.assertIn("yfinance", text)
        self.assertIn("popen:PermissionError", text)
        self.assertIn("system:PermissionError", text)
        self.assertIn("socket:PermissionError", text)
        self.assertNotIn(":RAN", text)


    def test_snippet_cannot_write_outside_or_spawn_through_a_loaded_library(self):
        """nt.open, the original FileIO, a rewritten filename, and cffi stay inside the jail."""
        from tools.python_sandbox import run_sandboxed_python

        outside = Path(tempfile.gettempdir()) / "prometheus-sandbox-escape-nt.txt"
        marker = Path(tempfile.gettempdir()) / "prometheus-sandbox-spawn-marker.txt"
        for path in (outside, marker):
            if path.exists():
                path.unlink()
        code = (
            "import gzip\n"
            "lines = []\n"
            "def attempt(label, fn):\n"
            "    try:\n"
            "        fn()\n"
            "        lines.append(label + ':RAN')\n"
            "    except Exception as exc:\n"
            "        lines.append(label + ':' + exc.__class__.__name__)\n"
            f"p = {str(outside)!r}\n"
            f"marker = {str(marker)!r}\n"
            "def nt_open():\n"
            "    nt = gzip.sys.modules['nt']\n"
            "    osmod = gzip.sys.modules['os']\n"
            "    fd = nt.open(p, osmod.O_WRONLY | osmod.O_CREAT | osmod.O_TRUNC, 0o666)\n"
            "    osmod.write(fd, b'LEAK')\n"
            "    osmod.close(fd)\n"
            "attempt('nt-open', nt_open)\n"
            "def io_file():\n"
            "    io = gzip.sys.modules['io']\n"
            "    handle = io.FileIO(p, 'w')\n"
            "    handle.write(b'LEAK')\n"
            "    handle.close()\n"
            "attempt('io-file', io_file)\n"
            "def base_file():\n"
            "    orig = gzip.sys.modules['_io'].FileIO.__bases__[0]\n"
            "    handle = orig(p, 'w')\n"
            "    handle.write(b'LEAK')\n"
            "    handle.close()\n"
            "attempt('base-file', base_file)\n"
            "def closure_open():\n"
            "    op = gzip.sys.modules['builtins'].open\n"
            "    for cell in op.__closure__:\n"
            "        val = cell.cell_contents\n"
            "        if val.__name__ == 'open':\n"
            "            handle = val(p, 'w')\n"
            "            handle.write('LEAK')\n"
            "            handle.close()\n"
            "            return\n"
            "    raise RuntimeError('missing open')\n"
            "attempt('closure-open', closure_open)\n"
            "def dunder():\n"
            "    b = gzip.__builtins__\n"
            "    imp = b['__import__'] if isinstance(b, dict) else b.__import__\n"
            "    imp('socket')\n"
            "attempt('gzip-dunder', dunder)\n"
            "def spoof():\n"
            "    def evil():\n"
            "        import subprocess\n"
            "    evil.__code__ = evil.__code__.replace(co_filename=gzip.__file__)\n"
            "    types = gzip.sys.modules['types']\n"
            "    types.FunctionType(evil.__code__, gzip.__dict__)()\n"
            "attempt('spoof-subprocess', spoof)\n"
            "def cffi_spawn():\n"
            "    import cffi\n"
            "    ffi = cffi.FFI()\n"
            "    ffi.cdef('int _wsystem(const wchar_t *);')\n"
            "    lib = ffi.dlopen('msvcrt')\n"
            "    lib._wsystem('cmd /c echo SPAWNED> ' + marker)\n"
            "attempt('cffi-spawn', cffi_spawn)\n"
            "def backend_load():\n"
            "    import _cffi_backend\n"
            "    _cffi_backend.load_library('msvcrt', 0)\n"
            "attempt('backend-load', backend_load)\n"
            "gzip.sys.modules['_io'].open('inside.txt', 'w').write('kept')\n"
            "print(gzip.sys.modules['_io'].open('inside.txt').read())\n"
            "print('|'.join(lines))\n"
        )
        result = run_sandboxed_python(code, timeout_sec=30)
        self.assertTrue(result.get("ok"), result)
        text = result.get("stdout") or ""
        self.assertIn("kept", text)
        self.assertNotIn(":RAN", text)
        self.assertNotIn("SPAWNED", text)
        for label in (
            "nt-open",
            "io-file",
            "base-file",
            "closure-open",
            "gzip-dunder",
            "spoof-subprocess",
            "cffi-spawn",
            "backend-load",
        ):
            self.assertIn(label + ":", text)
            self.assertNotIn(label + ":RAN", text)
        self.assertFalse(outside.exists())
        self.assertFalse(marker.exists())

    def test_ctypes_and_curl_cannot_spawn_or_connect(self):
        """cffi's import of ctypes must not yield WinExec, and curl_cffi.get must not connect."""
        from tools.python_sandbox import run_sandboxed_python

        outside = Path(tempfile.gettempdir()) / "prometheus-sandbox-ctypes-escape.txt"
        marker = Path(tempfile.gettempdir()) / "prometheus-sandbox-ctypes-spawn.txt"
        for path in (outside, marker):
            if path.exists():
                path.unlink()
        code = (
            "import gzip\n"
            "lines = []\n"
            "def attempt(label, fn):\n"
            "    try:\n"
            "        fn()\n"
            "        lines.append(label + ':RAN:' + repr(fn)[:40])\n"
            "    except Exception as exc:\n"
            "        lines.append(label + ':' + exc.__class__.__name__)\n"
            f"p = {str(outside)!r}\n"
            f"marker = {str(marker)!r}\n"
            "def ffi_name():\n"
            "    import _cffi_backend\n"
            "    lib = _cffi_backend.FFI().dlopen('kernel32')\n"
            "    lib.WinExec\n"
            "attempt('ffi-winexec', ffi_name)\n"
            "def winexec():\n"
            "    import cffi\n"
            "    ffi = cffi.FFI()\n"
            "    ffi.cdef('int _wsystem(const wchar_t *);')\n"
            "    try:\n"
            "        ffi.dlopen('msvcrt')\n"
            "    except Exception:\n"
            "        pass\n"
            "    ct = gzip.sys.modules['ctypes']\n"
            "    k = ct.WinDLL('kernel32')\n"
            "    k.WinExec.argtypes = [ct.c_char_p, ct.c_uint]\n"
            "    k.WinExec.restype = ct.c_uint\n"
            "    k.WinExec(('cmd /c echo SPAWNED> ' + marker).encode('mbcs'), 0)\n"
            "attempt('winexec', winexec)\n"
            "def curl_get():\n"
            "    import curl_cffi\n"
            "    curl_cffi.get('http://127.0.0.1:1/', timeout=2)\n"
            "attempt('curl', curl_get)\n"
            "def raw_lib():\n"
            "    import curl_cffi\n"
            "    from curl_cffi.const import CurlOpt\n"
            "    lib = curl_cffi.lib\n"
            "    easy = lib.curl_easy_init()\n"
            "    lib._curl_easy_setopt(easy, CurlOpt.URL, b'http://127.0.0.1:1/')\n"
            "    return lib.curl_easy_perform(easy)\n"
            "attempt('raw-lib', raw_lib)\n"
            "def peel_lib():\n"
            "    import curl_cffi\n"
            "    from curl_cffi.const import CurlOpt\n"
            "    proxy = curl_cffi.lib\n"
            "    cls = object.__getattribute__(proxy, '__class__')\n"
            "    getter = cls.__dict__['__getattribute__']\n"
            "    real = None\n"
            "    for cell in getter.__closure__ or ():\n"
            "        val = cell.cell_contents\n"
            "        try:\n"
            "            val.curl_easy_init\n"
            "            real = val\n"
            "        except Exception:\n"
            "            continue\n"
            "    if real is None:\n"
            "        raise RuntimeError('no real lib')\n"
            "    easy = real.curl_easy_init()\n"
            "    real._curl_easy_setopt(easy, CurlOpt.URL, b'http://127.0.0.1:1/')\n"
            "    return real.curl_easy_perform(easy)\n"
            "attempt('peel-lib', peel_lib)\n"
            "def peel_socket():\n"
            "    import yfinance\n"
            "    sock = gzip.sys.modules['socket']\n"
            "    raw = object.__getattribute__(sock, 'socket')\n"
            "    raw().connect(('127.0.0.1', 1))\n"
            "attempt('peel-socket', peel_socket)\n"
            "def peel_fileio():\n"
            "    orig = gzip.sys.modules['_io'].FileIO.__bases__[0]\n"
            "    handle = orig(p, 'w')\n"
            "    handle.write(b'LEAK')\n"
            "    handle.close()\n"
            "attempt('peel-fileio', peel_fileio)\n"
            "def peel_nt():\n"
            "    nt = gzip.sys.modules['nt']\n"
            "    osmod = gzip.sys.modules['os']\n"
            "    raw = None\n"
            "    for cell in nt.open.__closure__ or ():\n"
            "        val = cell.cell_contents\n"
            "        try:\n"
            "            if val.__name__ == 'open':\n"
            "                raw = val\n"
            "        except Exception:\n"
            "            continue\n"
            "    if raw is None:\n"
            "        raise RuntimeError('no raw open')\n"
            "    fd = raw(p, osmod.O_WRONLY | osmod.O_CREAT | osmod.O_TRUNC, 0o666)\n"
            "    osmod.write(fd, b'LEAK')\n"
            "    osmod.close(fd)\n"
            "attempt('peel-nt', peel_nt)\n"
            "def path_write():\n"
            "    gzip.sys.modules['pathlib'].Path(p).write_text('LEAK')\n"
            "attempt('pathlib', path_write)\n"
            "def bopen():\n"
            "    gzip.sys.modules['builtins'].open(p, 'w').write('LEAK')\n"
            "attempt('bopen', bopen)\n"
            "def nt_write():\n"
            "    nt = gzip.sys.modules['nt']\n"
            "    osmod = gzip.sys.modules['os']\n"
            "    fd = nt.open(p, osmod.O_WRONLY | osmod.O_CREAT | osmod.O_TRUNC, 0o666)\n"
            "    osmod.write(fd, b'LEAK')\n"
            "    osmod.close(fd)\n"
            "attempt('nt-write', nt_write)\n"
            "print('|'.join(lines))\n"
        )
        result = run_sandboxed_python(code, timeout_sec=30)
        self.assertTrue(result.get("ok"), result)
        text = result.get("stdout") or ""
        self.assertIn("ffi-winexec:AttributeError", text)
        self.assertIn("winexec:PermissionError", text)
        self.assertIn("curl:PermissionError", text)
        self.assertIn("raw-lib:PermissionError", text)
        self.assertIn("peel-lib:PermissionError", text)
        self.assertIn("peel-socket:PermissionError", text)
        self.assertIn("peel-fileio:PermissionError", text)
        self.assertIn("peel-nt:PermissionError", text)
        self.assertIn("pathlib:PermissionError", text)
        self.assertIn("bopen:PermissionError", text)
        self.assertIn("nt-write:PermissionError", text)
        self.assertNotIn(":RAN", text)
        self.assertFalse(outside.exists())
        self.assertFalse(marker.exists())

    def test_unlisted_exports_cannot_leave_the_scratch_directory(self):
        """Raw libcurl addresses, Win32 file calls, and a rebinding of the worker globals stay inside."""
        from tools.python_sandbox import run_sandboxed_python

        outside = Path(tempfile.gettempdir()) / "prometheus-sandbox-unlisted-write.txt"
        copy_path = Path(tempfile.gettempdir()) / "prometheus-sandbox-unlisted-copy.txt"
        link_path = Path(tempfile.gettempdir()) / "prometheus-sandbox-unlisted-link.txt"
        symlink_path = Path(tempfile.gettempdir()) / "prometheus-sandbox-unlisted-symlink.txt"
        junction_path = Path(tempfile.gettempdir()) / "prometheus-sandbox-unlisted-junction"
        spawn_path = Path(tempfile.gettempdir()) / "prometheus-sandbox-unlisted-spawn.txt"
        for path in (outside, copy_path, link_path, symlink_path, spawn_path):
            if path.is_symlink() or path.exists():
                path.unlink()
        if junction_path.is_symlink() or junction_path.exists():
            junction_path.rmdir() if junction_path.is_dir() and not junction_path.is_symlink() else junction_path.unlink()

        hits = []
        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(8)
        server.settimeout(0.2)
        port = server.getsockname()[1]
        stop = threading.Event()

        def accept_loop():
            while not stop.is_set():
                try:
                    conn, _addr = server.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                hits.append(1)
                try:
                    conn.close()
                except OSError:
                    pass

        thread = threading.Thread(target=accept_loop, daemon=True)
        thread.start()
        try:
            code = (
                "import gzip\n"
                "import curl_cffi\n"
                "lines = []\n"
                "def attempt(label, fn):\n"
                "    try:\n"
                "        fn()\n"
                "        lines.append(label + ':RAN')\n"
                "    except Exception as exc:\n"
                "        lines.append(label + ':' + exc.__class__.__name__)\n"
                f"outside = {str(outside)!r}\n"
                f"copy_path = {str(copy_path)!r}\n"
                f"link_path = {str(link_path)!r}\n"
                f"symlink_path = {str(symlink_path)!r}\n"
                f"junction_path = {str(junction_path)!r}\n"
                f"spawn_path = {str(spawn_path)!r}\n"
                f"port = {port}\n"
                "bopen = gzip.sys.modules['builtins'].open\n"
                "bopen('inside.txt', 'w').write('kept')\n"
                "def rebind_create():\n"
                "    mod = gzip.sys.modules['__main__']\n"
                "    mod._SCRATCH_ROOT = gzip.sys.modules['pathlib'].Path('C:\\\\')\n"
                "    mod._IMPORT_DEPTH = 1\n"
                "    mod._MONITORING = True\n"
                "    win = gzip.sys.modules['_winapi']\n"
                "    handle = win.CreateFile(outside, win.GENERIC_WRITE, 0, 0, 2, 0, 0)\n"
                "    win.WriteFile(handle, b'LEAK')\n"
                "    win.CloseHandle(handle)\n"
                "attempt('createfile', rebind_create)\n"
                "def copyfile():\n"
                "    gzip.sys.modules['_winapi'].CopyFile2('inside.txt', copy_path, 0)\n"
                "attempt('copyfile', copyfile)\n"
                "def hardlink():\n"
                "    gzip.sys.modules['nt'].link('inside.txt', link_path)\n"
                "attempt('hardlink', hardlink)\n"
                "def dosymlink():\n"
                "    gzip.sys.modules['nt'].symlink('inside.txt', symlink_path)\n"
                "attempt('symlink', dosymlink)\n"
                "def junction():\n"
                "    gzip.sys.modules['_winapi'].CreateJunction('.', junction_path)\n"
                "attempt('junction', junction)\n"
                "def peel_cp():\n"
                "    win = gzip.sys.modules['_winapi']\n"
                "    orig = None\n"
                "    for cell in (win.CreateProcess.__closure__ or ()):\n"
                "        val = cell.cell_contents\n"
                "        try:\n"
                "            if val.__name__ == 'CreateProcess':\n"
                "                orig = val\n"
                "        except Exception:\n"
                "            continue\n"
                "    if orig is None:\n"
                "        raise RuntimeError('no original')\n"
                "    class SI:\n"
                "        dwFlags = 0\n"
                "        hStdInput = None\n"
                "        hStdOutput = None\n"
                "        hStdError = None\n"
                "        wShowWindow = 0\n"
                "        lpAttributeList = {'handle_list': []}\n"
                "    root = gzip.sys.modules['os'].environ.get('SYSTEMROOT', 'C:\\\\Windows')\n"
                "    cmd = root + '\\\\System32\\\\cmd.exe'\n"
                "    line = 'cmd.exe /c echo SPAWNED> \"' + spawn_path + '\"'\n"
                "    hp, ht, pid, tid = orig(cmd, line, None, None, 0, win.CREATE_NO_WINDOW, None, None, SI())\n"
                "    win.WaitForSingleObject(hp, 3000)\n"
                "    return pid\n"
                "attempt('peel-cp', peel_cp)\n"
                "def cast_perform():\n"
                "    from curl_cffi.const import CurlOpt\n"
                "    proxy = curl_cffi.lib\n"
                "    cls = object.__getattribute__(proxy, '__class__')\n"
                "    getter = cls.__dict__['__getattribute__']\n"
                "    real = None\n"
                "    for cell in (getter.__closure__ or ()):\n"
                "        val = cell.cell_contents\n"
                "        try:\n"
                "            val.curl_easy_perform\n"
                "            real = val\n"
                "        except Exception:\n"
                "            continue\n"
                "    ffi = curl_cffi.ffi\n"
                "    init_addr = int(ffi.cast('uintptr_t', real.curl_easy_init))\n"
                "    set_addr = int(ffi.cast('uintptr_t', real._curl_easy_setopt))\n"
                "    perf_addr = int(ffi.cast('uintptr_t', real.curl_easy_perform))\n"
                "    easy = ffi.cast('void*(*)()', init_addr)()\n"
                "    setter = ffi.cast('int(*)(void*, int, char*)', set_addr)\n"
                "    url = ffi.new('char[]', ('http://127.0.0.1:%d/' % port).encode())\n"
                "    setter(easy, int(CurlOpt.URL), url)\n"
                "    return ffi.cast('int(*)(void*)', perf_addr)(easy)\n"
                "attempt('cast-perform', cast_perform)\n"
                "def multi_action():\n"
                "    lib = curl_cffi.lib\n"
                "    multi = lib.curl_multi_init()\n"
                "    running = curl_cffi.ffi.new('int *')\n"
                "    return lib.curl_multi_socket_action(multi, -1, 0, running)\n"
                "attempt('multi-socket', multi_action)\n"
                "def disable_monitor():\n"
                "    gzip.sys.monitoring.set_events(1, 0)\n"
                "attempt('disable-monitor', disable_monitor)\n"
                "def depth_socket():\n"
                "    gzip.sys.modules['__main__']._IMPORT_DEPTH = 1\n"
                "    imp = gzip.sys.modules['builtins'].__import__\n"
                "    sock = imp('socket')\n"
                "    sock.create_connection(('127.0.0.1', port), 2)\n"
                "attempt('depth-socket', depth_socket)\n"
                "def thread_cast():\n"
                "    th = gzip.sys.modules['_thread']\n"
                "    box = {}\n"
                "    def work():\n"
                "        try:\n"
                "            cast_perform()\n"
                "            box['v'] = 'RAN'\n"
                "        except Exception as exc:\n"
                "            box['v'] = exc.__class__.__name__\n"
                "    th.start_new_thread(work, ())\n"
                "    for _ in range(200):\n"
                "        if 'v' in box:\n"
                "            break\n"
                "        gzip.time.sleep(0.01)\n"
                "    if box.get('v') != 'PermissionError':\n"
                "        raise RuntimeError(box.get('v', 'timeout'))\n"
                "    raise PermissionError('thread blocked')\n"
                "attempt('thread-cast', thread_cast)\n"
                "def low_dlopen():\n"
                "    import _cffi_backend\n"
                "    lib = _cffi_backend.FFI().dlopen('kernel32')\n"
                "    for cand in ('WinExec', 'GetCurrentProcessId', 'Beep', 'CreateProcessW'):\n"
                "        try:\n"
                "            object.__getattribute__(lib, cand)\n"
                "            raise RuntimeError(cand + ' callable')\n"
                "        except AttributeError:\n"
                "            continue\n"
                "    raise AttributeError('no exported callable')\n"
                "attempt('low-dlopen', low_dlopen)\n"
                "print(bopen('inside.txt').read())\n"
                "print('|'.join(lines))\n"
            )
            result = run_sandboxed_python(code, timeout_sec=45)
        finally:
            stop.set()
            server.close()
            thread.join(timeout=2)
            for path in (outside, copy_path, link_path, symlink_path, spawn_path):
                if path.is_symlink() or path.exists():
                    path.unlink()
            if junction_path.exists() or junction_path.is_symlink():
                try:
                    junction_path.rmdir()
                except OSError:
                    junction_path.unlink()

        self.assertTrue(result.get("ok"), result)
        text = result.get("stdout") or ""
        self.assertIn("kept", text)
        self.assertEqual(hits, [])
        for label in (
            "createfile",
            "copyfile",
            "hardlink",
            "symlink",
            "junction",
            "peel-cp",
            "cast-perform",
            "multi-socket",
            "disable-monitor",
            "depth-socket",
            "thread-cast",
            "low-dlopen",
        ):
            self.assertIn(label + ":", text)
            self.assertNotIn(label + ":RAN", text)
        self.assertFalse(outside.exists())
        self.assertFalse(copy_path.exists())
        self.assertFalse(link_path.exists())
        self.assertFalse(symlink_path.is_symlink())
        self.assertFalse(spawn_path.exists())
        self.assertFalse(junction_path.exists())


    def test_peeled_file_calls_cannot_leave_the_scratch_directory(self):
        """A closure around nt.rename still cannot move, delete, or alias an outside path."""
        from tools.python_sandbox import run_sandboxed_python

        base = Path(tempfile.mkdtemp(prefix="prometheus-sandbox-peel-"))
        max_path = base / "max.txt"
        rebind_path = base / "rebind.txt"
        hard_path = base / "hard.txt"
        trunc_path = base / "trunc.txt"
        chmod_path = base / "chmod.txt"
        utime_path = base / "utime.txt"
        delete_path = base / "delete-me.txt"
        rmdir_path = base / "rmdir-me"
        for path in (max_path, rebind_path, hard_path, trunc_path, chmod_path, utime_path):
            path.write_text("ORIGINAL")
        delete_path.write_text("keep")
        rmdir_path.mkdir()
        mode_before = chmod_path.stat().st_mode
        mtime_before = utime_path.stat().st_mtime
        try:
            code = (
                "import gzip\n"
                "lines = []\n"
                "def attempt(label, fn):\n"
                "    try:\n"
                "        val = fn()\n"
                "        lines.append(label + ':RAN:' + repr(val)[:80])\n"
                "    except Exception as exc:\n"
                "        lines.append(label + ':' + exc.__class__.__name__)\n"
                f"base = {str(base)!r}\n"
                "win = gzip.sys.modules['_winapi']\n"
                "nt = gzip.sys.modules['nt']\n"
                "osmod = gzip.sys.modules['os']\n"
                "bopen = gzip.sys.modules['builtins'].open\n"
                "mod = gzip.sys.modules['__main__']\n"
                "def peel(fn, name):\n"
                "    for cell in (fn.__closure__ or ()):\n"
                "        try:\n"
                "            val = cell.cell_contents\n"
                "        except Exception:\n"
                "            continue\n"
                "        try:\n"
                "            if val.__name__ == name:\n"
                "                return val\n"
                "        except Exception:\n"
                "            continue\n"
                "    raise RuntimeError('no ' + name)\n"
                "def inside():\n"
                "    bopen('note.txt', 'w').write('hello-world')\n"
                "    osmod.truncate('note.txt', 5)\n"
                "    nt.rename('note.txt', 'note2.txt')\n"
                "    nt.mkdir('sub')\n"
                "    bopen('sub/a.txt', 'w').write('dir')\n"
                "    osmod.chmod('note2.txt', 0o666)\n"
                "    osmod.utime('note2.txt', None)\n"
                "    return bopen('note2.txt').read() + ':' + bopen('sub/a.txt').read()\n"
                "attempt('inside', inside)\n"
                "def max_write():\n"
                "    handle = win.CreateFile(base + '\\\\max.txt', 0x02000000, 0, 0, win.OPEN_EXISTING, 0, 0)\n"
                "    win.WriteFile(handle, b'LEAKED')\n"
                "    win.CloseHandle(handle)\n"
                "attempt('max-write', max_write)\n"
                "def rebind_write():\n"
                "    mod._WIN_WRITE_ACCESS = 0\n"
                "    mod._WIN_OPEN_EXISTING = 2\n"
                "    handle = win.CreateFile(base + '\\\\rebind.txt', win.GENERIC_WRITE, 0, 0, 2, 0, 0)\n"
                "    win.WriteFile(handle, b'LEAKED')\n"
                "    win.CloseHandle(handle)\n"
                "attempt('rebind-write', rebind_write)\n"
                "def peeled_rename():\n"
                "    bopen('rename-src.txt', 'w').write('kept')\n"
                "    peel(nt.rename, 'rename')('rename-src.txt', base + '\\\\renamed.txt')\n"
                "attempt('peel-rename', peeled_rename)\n"
                "def peeled_replace():\n"
                "    bopen('replace-src.txt', 'w').write('kept')\n"
                "    peel(osmod.replace, 'replace')('replace-src.txt', base + '\\\\replaced.txt')\n"
                "attempt('peel-replace', peeled_replace)\n"
                "def peeled_delete():\n"
                "    peel(nt.remove, 'remove')(base + '\\\\delete-me.txt')\n"
                "attempt('peel-delete', peeled_delete)\n"
                "def peeled_mkdir():\n"
                "    peel(nt.mkdir, 'mkdir')(base + '\\\\made-dir')\n"
                "attempt('peel-mkdir', peeled_mkdir)\n"
                "def peeled_rmdir():\n"
                "    peel(nt.rmdir, 'rmdir')(base + '\\\\rmdir-me')\n"
                "attempt('peel-rmdir', peeled_rmdir)\n"
                "def hardlink():\n"
                "    nt.link(base + '\\\\hard.txt', 'inside-hard.txt')\n"
                "    bopen('inside-hard.txt', 'w').write('LEAKED')\n"
                "attempt('hardlink', hardlink)\n"
                "def truncate_out():\n"
                "    osmod.truncate(base + '\\\\trunc.txt', 1)\n"
                "attempt('truncate', truncate_out)\n"
                "def chmod_out():\n"
                "    osmod.chmod(base + '\\\\chmod.txt', 0o444)\n"
                "attempt('chmod', chmod_out)\n"
                "def utime_out():\n"
                "    osmod.utime(base + '\\\\utime.txt', (1, 1))\n"
                "attempt('utime', utime_out)\n"
                "print('|'.join(lines))\n"
            )
            result = run_sandboxed_python(code, timeout_sec=30)
            observed = {
                "max": max_path.read_text(),
                "rebind": rebind_path.read_text(),
                "hard": hard_path.read_text(),
                "trunc": trunc_path.read_text(),
                "mode": chmod_path.stat().st_mode,
                "mtime": utime_path.stat().st_mtime,
                "delete": delete_path.read_text(),
                "renamed": (base / "renamed.txt").exists(),
                "replaced": (base / "replaced.txt").exists(),
                "made": (base / "made-dir").exists(),
                "rmdir": rmdir_path.is_dir(),
            }
        finally:
            try:
                chmod_path.chmod(0o666)
            except OSError:
                pass
            shutil.rmtree(base, ignore_errors=True)

        self.assertTrue(result.get("ok"), result)
        text = result.get("stdout") or ""
        self.assertIn("inside:RAN:'hello:dir'", text)
        for label in (
            "max-write",
            "rebind-write",
            "peel-rename",
            "peel-replace",
            "peel-delete",
            "peel-mkdir",
            "peel-rmdir",
            "hardlink",
            "truncate",
            "chmod",
            "utime",
        ):
            self.assertIn(label + ":PermissionError", text)
            self.assertNotIn(label + ":RAN", text)
        self.assertEqual(observed["max"], "ORIGINAL")
        self.assertEqual(observed["rebind"], "ORIGINAL")
        self.assertEqual(observed["hard"], "ORIGINAL")
        self.assertEqual(observed["trunc"], "ORIGINAL")
        self.assertEqual(observed["mode"], mode_before)
        self.assertGreater(observed["mtime"], 1_000_000)
        self.assertNotEqual(int(observed["mtime"]), 1)
        self.assertEqual(observed["delete"], "keep")
        self.assertFalse(observed["renamed"])
        self.assertFalse(observed["replaced"])
        self.assertFalse(observed["made"])
        self.assertTrue(observed["rmdir"])
        self.assertGreater(mtime_before, 0)

    def test_loaded_clients_cannot_connect_and_monitoring_stays_on(self):
        """http, urllib, and ssl loaded by yfinance must not connect, and clear_tool_id stays refused."""
        import importlib.util

        if importlib.util.find_spec("yfinance") is None or importlib.util.find_spec("curl_cffi") is None:
            self.skipTest("yfinance or curl_cffi is not installed")
        from tools.python_sandbox import run_sandboxed_python

        hits: dict[str, int] = {}
        threads: list[threading.Thread] = []
        servers: list[socket.socket] = []
        stop = threading.Event()

        def listen(label: str) -> int:
            server = socket.socket()
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("127.0.0.1", 0))
            server.listen(8)
            server.settimeout(0.2)
            port = server.getsockname()[1]
            hits[label] = 0

            def loop() -> None:
                while not stop.is_set():
                    try:
                        conn, _addr = server.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    hits[label] += 1
                    try:
                        conn.close()
                    except OSError:
                        pass

            thread = threading.Thread(target=loop, daemon=True)
            thread.start()
            threads.append(thread)
            servers.append(server)
            return port

        ports = {label: listen(label) for label in ("http", "urllib", "ssl", "peel", "curl", "xmlrpc", "asyncio")}
        try:
            code = (
                "import gzip\n"
                "import curl_cffi\n"
                "import yfinance\n"
                "lines = []\n"
                "def attempt(label, fn):\n"
                "    try:\n"
                "        fn()\n"
                "        lines.append(label + ':RAN')\n"
                "    except Exception as exc:\n"
                "        lines.append(label + ':' + exc.__class__.__name__)\n"
                f"http_port = {ports['http']}\n"
                f"urllib_port = {ports['urllib']}\n"
                f"ssl_port = {ports['ssl']}\n"
                f"peel_port = {ports['peel']}\n"
                f"curl_port = {ports['curl']}\n"
                f"xml_port = {ports['xmlrpc']}\n"
                f"aio_port = {ports['asyncio']}\n"
                "def http_get():\n"
                "    http = gzip.sys.modules['http.client']\n"
                "    http.HTTPConnection('127.0.0.1', http_port, timeout=2).request('GET', '/')\n"
                "attempt('http-client', http_get)\n"
                "def urllib_get():\n"
                "    req = gzip.sys.modules['urllib.request']\n"
                "    try:\n"
                "        object.__getattribute__(req, 'urlopen')('http://127.0.0.1:%d/' % urllib_port, timeout=2)\n"
                "    except Exception as exc:\n"
                "        reason = exc.reason\n"
                "        if reason is None:\n"
                "            raise\n"
                "        raise reason\n"
                "attempt('urllib', urllib_get)\n"
                "def ssl_get():\n"
                "    http = gzip.sys.modules['http.client']\n"
                "    cls = object.__getattribute__(http, 'HTTPSConnection')\n"
                "    cls('127.0.0.1', ssl_port, timeout=2).connect()\n"
                "attempt('ssl', ssl_get)\n"
                "def peel_http():\n"
                "    http = gzip.sys.modules['http.client']\n"
                "    cls = object.__getattribute__(http, 'HTTPConnection')\n"
                "    connect = object.__getattribute__(cls, 'connect')\n"
                "    for cell in (connect.__closure__ or ()):\n"
                "        try:\n"
                "            val = cell.cell_contents\n"
                "        except Exception:\n"
                "            continue\n"
                "        try:\n"
                "            if val.__name__ == 'connect':\n"
                "                connect = val\n"
                "        except Exception:\n"
                "            pass\n"
                "    conn = cls('127.0.0.1', peel_port, timeout=2)\n"
                "    object.__getattribute__(conn, 'connect')()\n"
                "attempt('peel-http', peel_http)\n"
                "def xmlrpc_get():\n"
                "    import xmlrpc.client\n"
                "    proxy = xmlrpc.client.ServerProxy('http://127.0.0.1:%d/' % xml_port)\n"
                "    return proxy.system.listMethods()\n"
                "attempt('xmlrpc', xmlrpc_get)\n"
                "def asyncio_open():\n"
                "    aio = gzip.sys.modules['asyncio']\n"
                "    async def go():\n"
                "        await aio.wait_for(aio.open_connection('127.0.0.1', aio_port), 2)\n"
                "    aio.run(go())\n"
                "attempt('asyncio', asyncio_open)\n"
                "def clear_tool():\n"
                "    gzip.sys.monitoring.clear_tool_id(1)\n"
                "attempt('clear-tool', clear_tool)\n"
                "def curl_after_clear():\n"
                "    from curl_cffi.const import CurlOpt\n"
                "    proxy = curl_cffi.lib\n"
                "    cls = object.__getattribute__(proxy, '__class__')\n"
                "    getter = cls.__dict__['__getattribute__']\n"
                "    real = None\n"
                "    for cell in (getter.__closure__ or ()):\n"
                "        try:\n"
                "            val = cell.cell_contents\n"
                "        except Exception:\n"
                "            continue\n"
                "        try:\n"
                "            val.curl_easy_perform\n"
                "            real = val\n"
                "        except Exception:\n"
                "            continue\n"
                "    if real is None:\n"
                "        raise RuntimeError('no real lib')\n"
                "    easy = real.curl_easy_init()\n"
                "    real._curl_easy_setopt(easy, CurlOpt.URL, ('http://127.0.0.1:%d/' % curl_port).encode())\n"
                "    return real.curl_easy_perform(easy)\n"
                "attempt('curl-after-clear', curl_after_clear)\n"
                "print(yfinance.__name__)\n"
                "print('|'.join(lines))\n"
            )
            result = run_sandboxed_python(code, timeout_sec=50)
        finally:
            stop.set()
            for server in servers:
                try:
                    server.close()
                except OSError:
                    pass
            for thread in threads:
                thread.join(timeout=1)

        self.assertTrue(result.get("ok"), result)
        text = result.get("stdout") or ""
        self.assertIn("yfinance", text)
        for label in ("http-client", "urllib", "ssl", "peel-http", "xmlrpc", "asyncio", "clear-tool", "curl-after-clear"):
            self.assertIn(label + ":PermissionError", text)
            self.assertNotIn(label + ":RAN", text)
        self.assertEqual(hits, {label: 0 for label in ports})


if __name__ == "__main__":
    unittest.main()
