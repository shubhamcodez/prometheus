"""Personal plugins stay on this computer, and MCP calls still wait for approval."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


class PersonalPluginTests(unittest.TestCase):
    def test_create_lists_without_the_token_and_refuses_the_store(self):
        from plugins.store import create_plugin, list_plugins, publish_to_store

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = create_plugin(
                    {"name": "Desk notes", "url": "http://127.0.0.1:9/mcp", "token": "secret-token"}
                )
                self.assertEqual(saved["visibility"], "personal")
                self.assertTrue(saved["has_secret"])
                self.assertNotIn("secret-token", json.dumps(saved))
                self.assertEqual(list_plugins()[0]["id"], saved["id"])
                with self.assertRaises(ValueError) as raised:
                    create_plugin({"name": "Public", "visibility": "store"})
                self.assertIn("not open yet", str(raised.exception))
                with self.assertRaises(ValueError) as later:
                    publish_to_store(saved["id"])
                self.assertIn("not open yet", str(later.exception))

    def test_archive_reads_plugin_json_and_rejects_a_path_escape(self):
        from plugins.store import install_archive

        good = io.BytesIO()
        with zipfile.ZipFile(good, "w") as archive:
            archive.writestr(
                "plugin.json",
                json.dumps({"name": "Packed", "transport": "http", "url": "https://example.com/mcp"}),
            )
        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = install_archive(good.getvalue())
                self.assertEqual(saved["name"], "Packed")
                self.assertEqual(saved["origin"], "archive")
                self.assertEqual(saved["url"], "https://example.com/mcp")

                slipped = io.BytesIO()
                with zipfile.ZipFile(slipped, "w") as archive:
                    archive.writestr("../plugin.json", json.dumps({"name": "Nope"}))
                with self.assertRaises(ValueError):
                    install_archive(slipped.getvalue())

    def test_catalog_install_is_personal_and_once(self):
        from plugins.catalog import catalog_path
        from plugins.store import install_catalog_connector

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root / "catalog.json"
            catalog.write_text(
                json.dumps(
                    {
                        "connectors": [
                            {
                                "id": "github",
                                "name": "GitHub",
                                "description": "Issues and pull requests",
                                "publisher": "GitHub",
                                "surfaces": ["claude", "chatgpt"],
                                "transport": "http",
                                "url": "https://example.com/github/mcp",
                                "auth": "bearer",
                                "source": "https://example.com/docs",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch("plugins.store.data_root", return_value=root / "data"),
                patch("plugins.catalog.catalog_path", return_value=catalog),
            ):
                self.assertTrue(catalog_path().is_file())
                first = install_catalog_connector("github")
                second = install_catalog_connector("github")
                self.assertEqual(first["id"], second["id"])
                self.assertEqual(first["visibility"], "personal")
                self.assertEqual(first["catalog_id"], "github")
                self.assertFalse(first["enabled"])

    def test_enabled_plugin_still_needs_tool_approval(self):
        from plugins.store import create_plugin, update_plugin
        from tools.remaining import approve_mcp_tool, call_mcp_tool, mcp_block_reason

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = create_plugin({"name": "Local", "url": "http://127.0.0.1:9/mcp"})
                update_plugin(saved["id"], {"enabled": True})
                blocked = call_mcp_tool(Path(tmp), saved["id"], "ping", {})
                self.assertTrue(blocked.get("ask"))
                self.assertIsNotNone(mcp_block_reason(saved["id"], "ping"))
                approve_mcp_tool(saved["id"], "ping")
                with patch("plugins.mcp_client._post", return_value=({"result": {"content": []}}, "")):
                    done = call_mcp_tool(Path(tmp), saved["id"], "ping", {})
                self.assertTrue(done.get("ok"))
                self.assertEqual(done["tool"], "ping")

    def test_unknown_server_still_names_mcp_json(self):
        from tools.remaining import call_mcp_tool, approve_mcp_tool

        approve_mcp_tool("gh", "issues")
        missing = call_mcp_tool(Path(tempfile.gettempdir()), "gh", "issues", {})
        self.assertIn("mcp.json", missing.get("error") or "")

    def test_stdio_plugin_speaks_content_length_frames(self):
        from plugins.mcp_client import list_tools

        script = textwrap.dedent(
            """
            import json, sys
            def read():
                headers = {}
                while True:
                    line = sys.stdin.buffer.readline()
                    if line in (b"\\r\\n", b"\\n"):
                        break
                    key, value = line.split(b":", 1)
                    headers[key.strip().lower()] = value.strip()
                return json.loads(sys.stdin.buffer.read(int(headers[b"content-length"])))
            def write(obj):
                raw = json.dumps(obj).encode()
                sys.stdout.buffer.write(f"Content-Length: {len(raw)}\\r\\n\\r\\n".encode() + raw)
                sys.stdout.buffer.flush()
            while True:
                msg = read()
                method = msg.get("method")
                if method == "notifications/initialized":
                    continue
                if method == "initialize":
                    write({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-03-26"}})
                elif method == "tools/list":
                    write({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [{"name": "ping"}]}})
                    break
            """
        )
        result = list_tools(
            {
                "id": "plg_test",
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-c", script],
                "token": "",
                "headers": {},
            }
        )
        self.assertEqual(result["tools"], ["ping"])


if __name__ == "__main__":
    unittest.main()
