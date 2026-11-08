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

    def test_rules_are_reused_until_the_file_changes(self):
        from tools.agentignore import path_denied, rules_for

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ignore = root / ".agentignore"
            ignore.write_text("secret.txt\n", encoding="utf-8")
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == ".agentignore":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with (
                patch("tools.agentignore.global_ignore_file", return_value=root / "missing-global"),
                patch.object(Path, "read_text", wrapped),
            ):
                rules_for(root)
                rules_for(root)
                self.assertEqual(reads["n"], 1)
                self.assertTrue(path_denied("secret.txt", root=root))
                ignore.write_text("other.txt\nextra\n", encoding="utf-8")
                self.assertFalse(path_denied("secret.txt", root=root))
                self.assertTrue(path_denied("other.txt", root=root))
                self.assertEqual(reads["n"], 2)

    def test_an_oversized_ignore_file_denies_without_reading(self):
        from tools.agentignore import path_denied, rules_for
        from tools.file_grep import search_python_scan

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ignore = root / ".agentignore"
            ignore.write_text("secret.txt\n" + ("A" * 80) + "\nSECRET-TAIL\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text("hello needle\n", encoding="utf-8")
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == ".agentignore":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with (
                patch("tools.agentignore.global_ignore_file", return_value=root / "missing-global"),
                patch("tools.agentignore._IGNORE_MAX", 40),
                patch.object(Path, "read_text", wrapped),
            ):
                rules = rules_for(root)
                self.assertTrue(path_denied("src/app.py", rules))
                self.assertTrue(path_denied(".env", rules))
                matches, _truncated = search_python_scan(root, "needle", max_results=10)
            self.assertEqual(reads["n"], 0)
            self.assertEqual(matches, [])
            self.assertNotIn("SECRET-TAIL", str(rules))

    def test_python_scan_checks_ignore_rules_once(self):
        from tools.agentignore import rules_for
        from tools.file_grep import search_python_scan

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".agentignore").write_text("skip.txt\n", encoding="utf-8")
            (root / "skip.txt").write_text("hello needle\n", encoding="utf-8")
            (root / "keep.txt").write_text("hello needle\n", encoding="utf-8")
            (root / "also.txt").write_text("hello needle\n", encoding="utf-8")
            calls = {"n": 0}

            def counting(folder=None):
                calls["n"] += 1
                return rules_for(folder)

            with (
                patch("tools.agentignore.global_ignore_file", return_value=root / "missing-global"),
                patch("tools.agentignore.rules_for", side_effect=counting),
            ):
                matches, _truncated = search_python_scan(root, "needle", max_results=10)
        names = {Path(hit["path"]).name for hit in matches}
        self.assertEqual(calls["n"], 1)
        self.assertIn("keep.txt", names)
        self.assertIn("also.txt", names)
        self.assertNotIn("skip.txt", names)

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
                (root / "bin.dat").write_bytes(b"\x00" + b"SECRET" * 1000)
                binary = workspace_io.read_file("bin.dat")
            self.assertFalse(secret["ok"])
            self.assertNotIn("sk-test", str(secret))
            self.assertFalse(huge["ok"])
            self.assertNotIn("xxx", str(huge.get("error")))
            self.assertEqual(ok.get("content").replace("\r\n", "\n"), "hello\n")
            self.assertEqual(ok.get("file"), "ok.txt")
            self.assertFalse(binary["ok"])
            self.assertNotIn("SECRET", str(binary))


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

    def test_a_stopped_run_does_not_start_the_next_server_install(self):
        from tools.lsp_detect import install_missing

        seen = {"n": 0}

        def stop():
            seen["n"] += 1
            # The first look is the entry check. The next look is the spawn.
            return "Stopped by user." if seen["n"] > 1 else None

        def which(name: str):
            return "go" if name == "go" else None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "go.mod").write_text("module example.com/app\n\ngo 1.22\n", encoding="utf-8")
            with (
                patch.dict(os.environ, {"PROMETHEUS_LSP_INSTALL": "1"}, clear=False),
                patch("tools.lsp_detect.shutil.which", side_effect=which),
                patch("agents.run_control.active_stop_reason", side_effect=stop),
                patch("tools.win_subprocess.run_hidden", side_effect=AssertionError("install started after stop")),
            ):
                rows = install_missing(root)
        self.assertGreaterEqual(seen["n"], 2)
        self.assertTrue(any("Stopped by user." in str(row.get("install_error") or "") for row in rows))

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
