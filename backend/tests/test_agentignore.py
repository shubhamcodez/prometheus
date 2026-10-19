"""`.agentignore` must block reads and shell, including a custom rule."""
from __future__ import annotations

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


if __name__ == "__main__":
    unittest.main()
