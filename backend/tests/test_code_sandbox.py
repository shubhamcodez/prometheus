"""Coding sandbox: Node snippets, path jail, and the restricted Python worker."""
from __future__ import annotations

import shutil
import sys
import tempfile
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
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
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


if __name__ == "__main__":
    unittest.main()
