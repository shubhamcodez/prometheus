"""`.agentignore` must block reads and shell, including a custom rule."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class AgentIgnoreTests(unittest.TestCase):
    def test_defaults_block_secrets_and_allow_source(self):
        from tools.agentignore import path_denied, rules_for

        rules = rules_for(None)
        self.assertTrue(path_denied(".env", rules))
        self.assertTrue(path_denied("config/.env.local", rules))
        self.assertTrue(path_denied("certs/server.pem", rules))
        self.assertTrue(path_denied(".ssh/id_rsa", rules))
        self.assertTrue(path_denied("pkg/secrets/token.txt", rules))
        self.assertFalse(path_denied("src/app.py", rules))

    def test_repo_rule_and_negation(self):
        from tools.agentignore import path_denied, rules_for

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".agentignore").write_text("private/**\n!private/ok.txt\n", encoding="utf-8")
            with patch("tools.agentignore.global_ignore_file", return_value=root / "missing-global"):
                rules = rules_for(root)
            self.assertTrue(path_denied("private/note.txt", rules))
            self.assertFalse(path_denied("private/ok.txt", rules))

    def test_shell_cannot_name_a_secret(self):
        from tools.agentignore import command_deny_reason

        self.assertIsNotNone(command_deny_reason("Get-Content .env"))
        self.assertIsNotNone(command_deny_reason('type ".\\secrets\\token.txt"'))
        self.assertIsNotNone(command_deny_reason("cat ~/.ssh/id_rsa"))
        self.assertIsNone(command_deny_reason("python -c \"print(1)\""))

    def test_read_file_refuses_secret_and_huge_file(self):
        from tools import workspace_io

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".env").write_text("OPENAI_API_KEY=sk-test\n", encoding="utf-8")
            (root / "big.txt").write_text("x" * 120_000, encoding="utf-8")
            (root / "ok.txt").write_text("hello\n", encoding="utf-8")
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)):
                workspace_io._clear_ws_caches()
                secret = workspace_io.read_file(".env")
                huge = workspace_io.read_file("big.txt")
                ok = workspace_io.read_file("ok.txt")
            self.assertFalse(secret["ok"])
            self.assertNotIn("sk-test", str(secret))
            self.assertFalse(huge["ok"])
            self.assertNotIn("xxx", str(huge.get("error")))
            self.assertEqual(ok.get("content").replace("\r\n", "\n"), "hello\n")
            self.assertEqual(ok.get("file"), "ok.txt")


class LspDetectTests(unittest.TestCase):
    def test_markers_name_the_server_without_installing(self):
        from tools.lsp_detect import detect_servers

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Cargo.toml").write_text("[package]\nname = 'x'\nversion = '0.0.1'\n", encoding="utf-8")
            (root / "package.json").write_text("{}", encoding="utf-8")
            found = {row["language"]: row for row in detect_servers(root)}
        self.assertIn("rust", found)
        self.assertIn("javascript", found)
        self.assertEqual(found["rust"]["binary"], "rust-analyzer")
        self.assertIn("install", found["javascript"])

    def test_missing_language_server_is_installed(self):
        from tools.lsp_detect import install_missing

        def which(name: str):
            return "go" if name == "go" else None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "go.mod").write_text("module example.com/app\n\ngo 1.22\n", encoding="utf-8")
            proc = type("Proc", (), {"returncode": 0})()
            with (
                patch.dict(os.environ, {"PROMETHEUS_LSP_INSTALL": ""}, clear=False),
                patch("tools.lsp_detect.shutil.which", side_effect=which),
                patch("tools.win_subprocess.run_hidden", return_value=proc) as ran,
            ):
                os.environ.pop("PROMETHEUS_LSP_INSTALL", None)
                install_missing(root)
            self.assertEqual(ran.call_args.args[0][:2], ["go", "install"])
            with (
                patch.dict(os.environ, {"PROMETHEUS_LSP_INSTALL": "0"}, clear=False),
                patch("tools.lsp_detect.shutil.which", side_effect=which),
                patch("tools.win_subprocess.run_hidden", return_value=proc) as skipped,
            ):
                install_missing(root)
            skipped.assert_not_called()

    def test_go_diagnostics_name_gopls_and_definition_uses_gopls(self):
        from tools.diagnostics import lsp_check_python
        from tools.lsp_client import goto_definition
        from tools.overlay_workspace import OverlayWorkspace

        def which(name: str):
            if name == "gopls":
                return "gopls"
            return None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "go.mod").write_text("module example.com/app\n\ngo 1.22\n", encoding="utf-8")
            (root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (root / "lib.go").write_text("package app\n\nfunc greet() int { return 1 }\n", encoding="utf-8")
            with (
                patch.dict(os.environ, {"PROMETHEUS_LSP_INSTALL": "0"}, clear=False),
                patch("tools.lsp_detect.shutil.which", return_value=None),
            ):
                missing = lsp_check_python(OverlayWorkspace(root), ["lib.go"])
            messages = [str(row.get("message") or "") for row in missing.get("diagnostics") or []]
            self.assertTrue(any("gopls is not installed for go" in message for message in messages))
            self.assertTrue(any("go install" in message for message in messages))
            captured: dict = {}

            class FakeClient:
                def __init__(self, cmd, root, timeout_sec=4.0):
                    captured["cmd"] = list(cmd)
                    self.diagnostics = {
                        "file:///lib.go": [
                            {
                                "range": {"start": {"line": 2, "character": 1}},
                                "severity": 1,
                                "message": "undefined: greet",
                            }
                        ]
                    }

                def initialize(self):
                    return None

                def did_open(self, rel, text, language_id="python"):
                    captured["language"] = language_id

                def wait_diagnostics(self, expected, timeout=None):
                    return None

                def close(self):
                    return None

                def _request(self, method, params, wait=3.0):
                    captured["method"] = method
                    return {"uri": "file:///lib.go", "range": {"start": {"line": 2, "character": 5}}}

            with (
                patch.dict(os.environ, {"PROMETHEUS_LSP_INSTALL": "0"}, clear=False),
                patch("tools.lsp_detect.shutil.which", side_effect=which),
                patch("tools.lsp_client.LspClient", FakeClient),
            ):
                notes = lsp_check_python(OverlayWorkspace(root), ["lib.go"])
                found = goto_definition(root, "lib.go", 3, 6)
            self.assertFalse(notes.get("ok"))
            self.assertTrue(any("undefined: greet" in str(row.get("message")) for row in notes.get("diagnostics") or []))
            self.assertEqual(captured.get("language"), "go")
        self.assertEqual(captured.get("cmd"), ["gopls"])
        self.assertEqual(captured.get("language"), "go")
        self.assertEqual(captured.get("method"), "textDocument/definition")
        self.assertTrue(found.get("ok"))


if __name__ == "__main__":
    unittest.main()
