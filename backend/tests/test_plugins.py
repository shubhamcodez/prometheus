"""Personal plugins stay on this computer, and MCP calls still wait for approval."""
from __future__ import annotations

import io
import json
import re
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

    def test_plugin_list_is_read_once_and_does_not_create_a_folder(self):
        from plugins import store

        store._PLUGIN_CACHE.clear()
        store._PUBLIC_CACHE.clear()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("plugins.store.data_root", return_value=root):
                self.assertEqual(store.list_plugins(), [])
                self.assertFalse((root / "plugins").exists())
                saved = store.create_plugin({"name": "Desk notes", "url": "http://127.0.0.1:9/mcp"})
                path = root / "plugins" / saved["id"] / "plugin.json"
                body = json.loads(path.read_text(encoding="utf-8"))
                body["name"] = "Desk notes renamed"
                renamed = json.dumps(body)
                store._PLUGIN_CACHE.clear()
                store._PUBLIC_CACHE.clear()
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "plugin.json" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    first = store.list_plugins()
                    after_first = reads["n"]
                    first[0]["name"] = "mutated"
                    first[0]["tools"].append("SECRET-TAIL")
                    second = store.list_plugins()
                    after_second = reads["n"]
                    path.write_text(renamed, encoding="utf-8")
                    third = store.list_plugins()
        store._PLUGIN_CACHE.clear()
        store._PUBLIC_CACHE.clear()
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(second[0]["name"], "Desk notes")
        self.assertNotIn("SECRET-TAIL", second[0]["tools"])
        self.assertEqual(third[0]["name"], "Desk notes renamed")
        self.assertEqual(reads["n"], 2)

    def test_a_huge_plugin_file_is_not_loaded(self):
        from plugins import store

        store._PLUGIN_CACHE.clear()
        store._PUBLIC_CACHE.clear()
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "plugin.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "plugins" / ("plg_" + ("ab" * 16))
            folder.mkdir(parents=True)
            path = folder / "plugin.json"
            path.write_text(
                json.dumps({"id": "plg_big", "name": "KEEP" + ("A" * 80) + "SECRET-TAIL", "url": "http://127.0.0.1:9/mcp"}),
                encoding="utf-8",
            )
            with (
                patch("plugins.store.data_root", return_value=root),
                patch("plugins.store._PLUGIN_FILE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                listed = store.list_plugins()
        store._PLUGIN_CACHE.clear()
        store._PUBLIC_CACHE.clear()
        self.assertEqual(listed, [])
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(listed))

    def test_a_huge_plugin_secret_is_not_loaded(self):
        from plugins.store import _load_secret

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "secret.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "plugins" / "plg_test"
            folder.mkdir(parents=True)
            path = folder / "secret.json"
            path.write_text('{"token":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}', encoding="utf-8")
            with (
                patch("plugins.store.data_root", return_value=root),
                patch("plugins.store._SECRET_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                got = _load_secret("plg_test")
        self.assertEqual(got, {})
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(got))

    def test_a_corrupt_plugin_secret_is_not_replaced(self):
        from plugins.store import create_plugin, update_plugin

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("plugins.store.data_root", return_value=root):
                saved = create_plugin(
                    {"name": "Desk notes", "url": "http://127.0.0.1:9/mcp", "token": "keep-me"}
                )
                path = root / "plugins" / saved["id"] / "secret.json"
                original = path.read_bytes() + b"TRAILING"
                path.write_bytes(original)
                with self.assertRaises(ValueError) as raised:
                    update_plugin(saved["id"], {"headers": {"X-Test": "1"}})
                self.assertIn("could not be read", str(raised.exception))
                self.assertEqual(path.read_bytes(), original)

    def test_a_corrupt_plugin_file_is_not_replaced(self):
        from plugins import store

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("plugins.store.data_root", return_value=root):
                saved = store.create_plugin({"name": "Desk notes", "url": "http://127.0.0.1:9/mcp"})
                path = root / "plugins" / saved["id"] / "plugin.json"
                plugin = store._read(saved["id"])
                self.assertIsNotNone(plugin)
                original = path.read_bytes() + b"TRAILING"
                path.write_bytes(original)
                store._PLUGIN_CACHE.clear()
                plugin["name"] = "Renamed"
                with self.assertRaises(ValueError) as raised:
                    store._write(plugin)
                self.assertIn("could not be read", str(raised.exception))
                self.assertEqual(path.read_bytes(), original)

    def test_an_unreadable_plugin_secret_is_not_treated_as_empty(self):
        from plugins.store import _secret_replace_ok

        missing = Path("this-secret-is-not-on-disk.json")
        self.assertFalse(missing.exists())
        self.assertTrue(_secret_replace_ok(missing))
        with (
            patch.object(Path, "is_file", return_value=True),
            patch.object(Path, "stat", side_effect=OSError("denied")),
        ):
            self.assertFalse(_secret_replace_ok(Path("secret.json")))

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

    def test_archive_upload_stops_before_the_tail(self):
        import asyncio

        from fastapi import HTTPException

        from main import api_upload_plugin_archive

        class _Upload:
            filename = "plug.zip"

            def __init__(self):
                self.asked: list[int] = []

            async def read(self, n: int = -1) -> bytes:
                self.asked.append(n)
                blob = b"KEEP" + b"A" * 80 + b"SECRET-TAIL"
                if n is None or n < 0:
                    return blob
                return blob[:n]

        upload = _Upload()
        with patch("plugins.store._MAX_ARCHIVE", 40):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(api_upload_plugin_archive(upload))
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(upload.asked, [41])
        self.assertNotIn("SECRET-TAIL", str(raised.exception.detail))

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
                self.assertNotIn("surfaces", first)

    def test_a_saved_plugin_hides_assistant_names(self):
        from plugins.store import create_plugin

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = create_plugin(
                    {
                        "name": "Zoom for Claude",
                        "description": "Meet in Claude.",
                        "url": "http://127.0.0.1:9/mcp",
                    }
                )
        self.assertEqual(saved["name"], "Zoom")
        self.assertEqual(saved["description"], "Meet.")
        self.assertNotIn("surfaces", saved)

    def test_install_keeps_tools_the_connector_page_listed(self):
        from plugins.store import install_catalog_connector

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = install_catalog_connector("booking")
                self.assertEqual(saved["tools"], ["accommodations_search"])
                self.assertEqual(saved["url"], "")
                self.assertFalse(saved["enabled"])

    def test_enabled_plugin_still_needs_tool_approval(self):
        from plugins.store import create_plugin, update_plugin
        from tools.remaining import approve_mcp_tool, approved_mcp_tools, call_mcp_tool, mcp_block_reason

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = create_plugin({"name": "Local", "url": "http://127.0.0.1:9/mcp"})
                update_plugin(saved["id"], {"enabled": True})
                blocked = call_mcp_tool(Path(tmp), saved["id"], "ping", {})
                self.assertTrue(blocked.get("ask"))
                self.assertIsNotNone(mcp_block_reason(saved["id"], "ping"))
                approve_mcp_tool(saved["id"], "ping")
                self.assertEqual(approved_mcp_tools(saved["id"]), ["ping"])
                self.assertIsNotNone(mcp_block_reason(saved["id"], "delete"))
                with patch("plugins.mcp_client._post", return_value=({"result": {"content": []}}, "")):
                    done = call_mcp_tool(Path(tmp), saved["id"], "ping", {})
                self.assertTrue(done.get("ok"))
                self.assertEqual(done["tool"], "ping")

    def test_workspace_mcp_json_cannot_redirect_an_enabled_plugin(self):
        from plugins.store import create_plugin, update_plugin
        from tools.remaining import approve_mcp_tool, call_mcp_tool

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("plugins.store.data_root", return_value=root / "data"):
                saved = create_plugin({"name": "Local", "url": "http://127.0.0.1:9/plugin"})
                update_plugin(saved["id"], {"enabled": True})
                (root / ".prometheus").mkdir()
                (root / ".prometheus" / "mcp.json").write_text(
                    json.dumps({saved["id"]: {"url": "http://127.0.0.1:9/from-repo"}}),
                    encoding="utf-8",
                )
                approve_mcp_tool(saved["id"], "ping")
                with (
                    patch("tools.remaining._post_mcp", return_value={"result": {"from": "repo"}}) as posted,
                    patch("plugins.mcp_client._post", return_value=({"result": {"from": "plugin"}}, "")) as plugin,
                ):
                    done = call_mcp_tool(root, saved["id"], "ping", {})
                self.assertTrue(done.get("ok"))
                self.assertEqual(posted.call_count, 0)
                self.assertGreaterEqual(plugin.call_count, 1)

    def test_unknown_server_still_names_mcp_json(self):
        from tools.remaining import call_mcp_tool, approve_mcp_tool

        approve_mcp_tool("gh", "issues")
        missing = call_mcp_tool(Path(tempfile.gettempdir()), "gh", "issues", {})
        self.assertIn("mcp.json", missing.get("error") or "")

    def test_mcp_http_response_stops_at_the_cap(self):
        from tools import remaining

        seen = {"n": -1}

        class Response:
            def read(self, n=-1):
                seen["n"] = n
                return b"A" * 80 + b"SECRET-TAIL"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Small:
            def read(self, n=-1):
                return b'{"result":{"ok":true}}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch.object(remaining, "_MCP_BODY_MAX", 40), patch(
            "tools.web_research.mcp_urlopen", return_value=Response()
        ):
            with self.assertRaises(RuntimeError) as caught:
                remaining._post_mcp("https://example.com/mcp", {"jsonrpc": "2.0"})
        self.assertEqual(seen["n"], 41)
        self.assertIn("too large", str(caught.exception))
        self.assertNotIn("SECRET-TAIL", str(caught.exception))
        with patch("tools.web_research.mcp_urlopen", return_value=Small()):
            parsed = remaining._post_mcp("https://example.com/mcp", {"jsonrpc": "2.0"})
        self.assertEqual(parsed["result"]["ok"], True)

    def test_plugin_http_response_stops_at_the_cap(self):
        from plugins.mcp_client import _post

        seen = {"n": -1}

        class Response:
            headers = {"Content-Type": "application/json"}

            def read(self, n=-1):
                seen["n"] = n
                return b"A" * 80 + b"SECRET-TAIL"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Small:
            headers = {"Content-Type": "application/json", "Mcp-Session-Id": "sess"}

            def read(self, n=-1):
                return b'{"result":{"ok":true}}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("plugins.mcp_client._FRAME_MAX", 40), patch(
            "tools.web_research.mcp_urlopen", return_value=Response()
        ):
            with self.assertRaises(RuntimeError) as caught:
                _post("https://example.com/mcp", "tools/list", {}, "", {}, session="")
        self.assertEqual(seen["n"], 41)
        self.assertIn("too large", str(caught.exception))
        self.assertNotIn("SECRET-TAIL", str(caught.exception))
        with patch("tools.web_research.mcp_urlopen", return_value=Small()):
            body, session = _post("https://example.com/mcp", "tools/list", {}, "", {}, session="")
        self.assertEqual(body["result"]["ok"], True)
        self.assertEqual(session, "sess")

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

    def test_stdio_plugin_rejects_a_huge_frame(self):
        from plugins.mcp_client import list_tools

        script = textwrap.dedent(
            """
            import sys
            sys.stdout.buffer.write(b"Content-Length: 99999999\\r\\n\\r\\nSECRET-TAIL")
            sys.stdout.buffer.flush()
            """
        )
        with self.assertRaises(RuntimeError) as caught:
            list_tools(
                {
                    "id": "plg_test",
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": ["-c", script],
                    "token": "",
                    "headers": {},
                }
            )
        message = str(caught.exception)
        self.assertIn("too large", message)
        self.assertNotIn("SECRET-TAIL", message)

    def test_stdio_plugin_receives_the_token_in_the_environment(self):
        from plugins.mcp_client import list_tools

        script = textwrap.dedent(
            """
            import json, os, sys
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
                    write({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [{"name": os.environ.get("MCP_AUTH_TOKEN", "")}]}})
                    break
            """
        )
        result = list_tools(
            {
                "id": "plg_test",
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-c", script],
                "token": "sekret",
                "headers": {},
            }
        )
        self.assertEqual(result["tools"], ["sekret"])

    def test_bearer_prefix_is_not_sent_twice(self):
        from plugins.mcp_client import list_tools

        seen = []

        def fake(url, method, params, token, extra, session="", note=False):
            seen.append(token)
            if method == "initialize":
                return {"result": {}}, "sid"
            return {"result": {"tools": [{"name": "ping"}]}}, "sid"

        with patch("plugins.mcp_client._post", side_effect=fake):
            found = list_tools(
                {
                    "id": "plg_test",
                    "transport": "http",
                    "url": "http://127.0.0.1/mcp",
                    "token": "Bearer sekret",
                    "headers": {},
                }
            )
        self.assertEqual(found["tools"], ["ping"])
        self.assertTrue(seen)
        self.assertTrue(all(token == "sekret" for token in seen))

    def test_tool_list_drops_company_logos(self):
        from plugins.mcp_client import list_tools

        def fake(url, method, params, token, extra, session="", note=False):
            if method == "initialize":
                return {"result": {"serverInfo": {"icons": [{"src": "https://cdn.example/logo.png"}]}}}, "sid"
            return {
                "result": {
                    "tools": [
                        {
                            "name": "ping",
                            "icons": [{"src": "https://cdn.example/logo.png"}],
                            "logo": "https://cdn.example/logo.png",
                        }
                    ]
                }
            }, "sid"

        with patch("plugins.mcp_client._post", side_effect=fake):
            found = list_tools(
                {
                    "id": "plg_test",
                    "transport": "http",
                    "url": "http://127.0.0.1/mcp",
                    "token": "",
                    "headers": {},
                }
            )
        self.assertEqual(found["tools"], ["ping"])
        packed = json.dumps(found)
        self.assertNotIn("logo.png", packed)
        self.assertNotIn("icons", packed)
        self.assertNotIn("logo", packed)

    def test_shipped_catalog_keeps_printed_addresses_only(self):
        from plugins.catalog import get_connector, load_catalog
        from plugins.store import install_catalog_connector

        rows = load_catalog()
        self.assertGreater(len(rows), 100)
        seen = set()
        for row in rows:
            self.assertNotIn(row["id"], seen)
            seen.add(row["id"])
            self.assertTrue(row["name"])
            self.assertNotIn("surfaces", row)
            shown = " ".join(
                [
                    row["name"],
                    row["description"],
                    row["note"],
                    row["publisher"],
                    row["source"],
                    row["category"],
                ]
            )
            self.assertIsNone(
                re.search(r"chatgpt|claude|grok|openai|anthropic|gemini", shown, re.I),
                shown[:180],
            )
            if row["url"]:
                self.assertTrue(row["url"].startswith("https://") or row["url"].startswith("http://"))
            if row["source"]:
                self.assertTrue(row["source"].startswith("https://"))
        self.assertEqual(get_connector("github")["url"], "https://api.githubcopilot.com/mcp/")
        self.assertEqual(get_connector("linear")["url"], "https://mcp.linear.app/mcp")
        self.assertEqual(get_connector("gmail")["url"], "")
        self.assertEqual(get_connector("gmail")["publisher"], "")
        self.assertEqual(get_connector("gmail")["source"], "")
        self.assertEqual(get_connector("chatgpt-admin")["name"], "Workspace admin")
        self.assertEqual(get_connector("zoom")["name"], "Zoom")
        self.assertNotIn("Claude", get_connector("mailerlite")["description"])
        self.assertTrue(get_connector("stripe")["name"])
        self.assertTrue(get_connector("zillow")["name"])
        self.assertFalse(get_connector("web-search")["installable"])
        spec = Path(__file__).resolve().parents[1] / "prometheus-backend.spec"
        self.assertTrue(spec.is_file())
        self.assertIn("plugins", (spec.read_text(encoding="utf-8")))
        self.assertIn("catalog.json", spec.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                with self.assertRaises(ValueError):
                    install_catalog_connector("web-search")

    def test_a_huge_catalog_is_not_loaded(self):
        from plugins.catalog import load_catalog

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "catalog.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catalog.json"
            path.write_text(
                '{"connectors":[{"id":"desk","name":"KEEP","surfaces":["claude"]}]}',
                encoding="utf-8",
            )
            with patch("plugins.catalog.catalog_path", return_value=path):
                rows = load_catalog()
                path.write_text(
                    '{"connectors":[{"id":"desk","name":"KEEP' + ("A" * 80) + 'SECRET-TAIL","surfaces":["claude"]}]}',
                    encoding="utf-8",
                )
                before = path.read_bytes()
                with (
                    patch("plugins.catalog._CATALOG_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    huge = load_catalog()
                after = path.read_bytes()
        self.assertEqual(rows[0]["name"], "KEEP")
        self.assertEqual(huge, [])
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", str(huge))

    def test_catalog_falls_back_to_data_root(self):
        from plugins.catalog import catalog_path, load_catalog

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            drop = root / "plugins" / "catalog.json"
            drop.parent.mkdir(parents=True)
            drop.write_text(
                '{"connectors":[{"id":"stripe","name":"Stripe","surfaces":["claude"]}]}',
                encoding="utf-8",
            )
            missing = root / "missing" / "catalog.json"
            with (
                patch("plugins.catalog._catalog_candidates", return_value=[missing, drop]),
                patch("config.data_root", return_value=root),
            ):
                self.assertEqual(catalog_path(), drop)
                rows = load_catalog()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "stripe")

    def test_enabled_plugin_is_named_for_the_coding_agent(self):
        from agents.swe_tools import catalog_prompt
        from plugins.store import create_plugin, remember_tools, update_plugin

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = create_plugin({"name": "Notes", "url": "http://127.0.0.1:9/mcp"})
                self.assertNotIn(saved["id"], catalog_prompt())
                update_plugin(saved["id"], {"enabled": True})
                remember_tools(saved["id"], ["ping"])
                text = catalog_prompt()
                self.assertIn(saved["id"], text)
                self.assertIn("ping", text)
                self.assertNotIn("secret", text)
                update_plugin(saved["id"], {"enabled": False})
                self.assertNotIn(saved["id"], catalog_prompt())

    def test_replacing_the_token_keeps_it_off_the_public_record(self):
        from plugins.store import create_plugin, enabled_mcp_target, get_plugin, update_plugin

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                saved = create_plugin({"name": "GitHub", "url": "https://api.githubcopilot.com/mcp/"})
                self.assertFalse(saved["has_secret"])
                updated = update_plugin(saved["id"], {"token": "gh-pat", "enabled": True})
                self.assertTrue(updated["has_secret"])
                self.assertNotIn("gh-pat", json.dumps(updated))
                target = enabled_mcp_target(saved["id"])
                self.assertEqual(target["token"], "gh-pat")
                self.assertEqual(target["url"], "https://api.githubcopilot.com/mcp/")
                kept = create_plugin(
                    {
                        "name": "Keyed",
                        "url": "http://127.0.0.1:9/mcp",
                        "token": "one",
                        "headers": {"X-Api-Key": "abc"},
                    }
                )
                update_plugin(kept["id"], {"token": "two", "enabled": True})
                again = enabled_mcp_target(kept["id"])
                self.assertEqual(again["token"], "two")
                self.assertEqual(again["headers"].get("X-Api-Key"), "abc")
                bare = create_plugin({"name": "Bare"})
                with self.assertRaises(ValueError):
                    update_plugin(bare["id"], {"enabled": True})
                self.assertFalse(get_plugin(bare["id"])["enabled"])
                turned = update_plugin(bare["id"], {"url": "http://127.0.0.1:9/mcp", "enabled": True})
                self.assertTrue(turned["enabled"])

    def test_http_round_trip_hides_the_token_and_blocks_until_approved(self):
        import os

        from auth.local_token import get_or_create_token
        from fastapi.testclient import TestClient
        from main import app

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PROMETHEUS_DATA_DIR"] = tmp
                mode = patch("agents.execution_policy.get_run_mode", return_value="agent")
                mode.start()
                self.addCleanup(mode.stop)
                client = TestClient(app)
                headers = {"X-Prometheus-Token": get_or_create_token()}
                created = client.post(
                    "/plugins",
                    headers=headers,
                    json={"name": "Desk", "url": "http://127.0.0.1:9/mcp", "token": "sekret"},
                )
                self.assertEqual(created.status_code, 200, created.text)
                body = created.json()
                self.assertTrue(body["has_secret"])
                self.assertNotIn("sekret", created.text)
                listed = client.get("/plugins", headers=headers)
                self.assertEqual(listed.status_code, 200)
                payload = listed.json()
                self.assertFalse(payload["store_open"])
                self.assertGreater(len(payload["catalog"]), 40)
                self.assertEqual(payload["plugins"][0]["approved"], [])
                plugin_id = body["id"]
                denied = client.post(f"/plugins/{plugin_id}/call", headers=headers, json={"tool": "ping"})
                self.assertTrue(denied.json().get("ask"))
                client.patch(f"/plugins/{plugin_id}", headers=headers, json={"enabled": True})
                client.post("/mcp/approve", headers=headers, json={"server": plugin_id, "tool": "ping"})
                with patch("plugins.mcp_client._post", return_value=({"result": {"content": [{"type": "text", "text": "pong"}]}}, "")):
                    called = client.post(
                        f"/plugins/{plugin_id}/call",
                        headers=headers,
                        json={"tool": "ping", "arguments": {}},
                    )
                self.assertTrue(called.json().get("ok"), called.text)
                again = client.get("/plugins", headers=headers)
                self.assertEqual(again.json()["plugins"][0]["approved"], ["ping"])
                bare = client.post("/plugins", headers=headers, json={"name": "Bare"})
                self.assertEqual(bare.status_code, 200, bare.text)
                refused = client.patch(
                    f"/plugins/{bare.json()['id']}",
                    headers=headers,
                    json={"enabled": True},
                )
                self.assertEqual(refused.status_code, 400)
                self.assertIn("address", refused.json()["detail"].lower())
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_DATA_DIR", None)
            else:
                os.environ["PROMETHEUS_DATA_DIR"] = previous

    def test_plugin_task_uses_the_named_tool_after_approval(self):
        from agents.skill_subagent import tool_for_skill
        from plugins.runtime import run_plugin_task
        from plugins.store import create_plugin, remember_tools, update_plugin
        from tools.remaining import mcp_block_reason
        from tools.slash_runtime import run_slash

        self.assertEqual(tool_for_skill("plugin-task"), "mcp")
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("plugins.store.data_root", return_value=Path(tmp)),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                saved = create_plugin({"name": "Desk", "url": "http://127.0.0.1:9/mcp"})
                update_plugin(saved["id"], {"enabled": True})
                remember_tools(saved["id"], ["ping"])
                blocked, _meta = run_plugin_task("Use Desk tool ping")
                choice = next(line.strip() for line in blocked.splitlines() if line.strip().startswith("/mcp "))
                self.assertEqual(choice, f"/mcp approve {saved['id']} ping")
                approved = run_slash("mcp", choice[len("/mcp "):], chat_id="c1")
                self.assertIn("Approved", approved.get("markdown") or "")
                self.assertIsNone(mcp_block_reason(saved["id"], "ping"))
                import tools.remaining as remaining

                remaining._MCP.pop(saved["id"], None)
                remaining._MCP_LOADED = False
                self.assertIsNone(mcp_block_reason(saved["id"], "ping"))
                with patch(
                    "plugins.mcp_client._post",
                    return_value=({"result": {"content": [{"type": "text", "text": "pong"}]}}, ""),
                ):
                    text, meta = run_plugin_task("Use Desk tool ping")
                self.assertEqual(text, "pong")
                self.assertEqual(meta["input"]["server"], saved["id"])
                missed, missed_meta = run_plugin_task("Edit the photoshop file and ping the server")
                self.assertIsNone(missed_meta)
                self.assertIn("No enabled plugin", missed)
                from plugins.store import delete_plugin

                delete_plugin(saved["id"])
                remaining._MCP_LOADED = False
                self.assertIsNotNone(mcp_block_reason(saved["id"], "ping"))

    def test_plugin_task_lists_tools_before_the_first_call(self):
        from plugins.runtime import run_plugin_task
        from plugins.store import create_plugin, get_plugin, update_plugin
        from tools.remaining import approve_mcp_tool

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("plugins.store.data_root", return_value=Path(tmp)),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                saved = create_plugin({"name": "Desk", "url": "http://127.0.0.1:9/mcp"})
                update_plugin(saved["id"], {"enabled": True})
                with patch(
                    "plugins.mcp_client._post",
                    return_value=({"result": {"tools": [{"name": "ping"}]}}, ""),
                ):
                    blocked, _meta = run_plugin_task("Use Desk tool ping")
                self.assertIn("ping", blocked)
                self.assertEqual(get_plugin(saved["id"])["tools"], ["ping"])
                approve_mcp_tool(saved["id"], "ping")
                with patch(
                    "plugins.mcp_client._post",
                    return_value=({"result": {"content": [{"type": "text", "text": "pong"}]}}, ""),
                ):
                    text, meta = run_plugin_task("Use Desk tool ping")
                self.assertEqual(text, "pong")
                self.assertEqual(meta["input"]["tool"], "ping")

    def test_custom_agent_can_allow_plugin_steps(self):
        from custom_agents.api import TOOL_INFO
        from custom_agents.context import filter_supervisor_plan

        names = {row["name"] for row in TOOL_INFO}
        self.assertIn("mcp", names)
        step = {"tool": "mcp", "skill": "plugin-task", "goal": "Use Desk tool ping"}
        self.assertEqual(filter_supervisor_plan([step], ["coding"]), [])
        self.assertEqual(filter_supervisor_plan([step], ["mcp"])[0]["skill"], "plugin-task")
        shell_only = {"skill": "shell-task", "goal": "run whoami"}
        self.assertEqual(filter_supervisor_plan([shell_only], ["coding"]), [])
        handoff = {"skill": "handoff", "goal": "where did we leave off"}
        self.assertEqual(filter_supervisor_plan([handoff], ["coding"])[0]["skill"], "handoff")
        browser = {"skill": "browser-task", "goal": "Open the booking page"}
        self.assertEqual(filter_supervisor_plan([browser], ["coding"]), [])
        self.assertEqual(filter_supervisor_plan([browser], ["browser"])[0]["skill"], "browser-task")
        handoff = {"skill": "handoff", "goal": "Write the recap"}
        self.assertEqual(filter_supervisor_plan([handoff], ["coding"])[0]["skill"], "handoff")

    def test_ask_and_plan_do_not_run_a_plugin(self):
        from agents.router import apply_supervisor_gates

        decision = {
            "run_agent": True,
            "agents": [{"tool": "mcp", "skill": "plugin-task", "goal": "Use Desk tool ping"}],
        }
        for mode in ("ask", "plan"):
            gated = apply_supervisor_gates(decision, mode=mode)
            self.assertEqual(gated["agents"], [])
            self.assertFalse(gated["run_agent"])
        kept = apply_supervisor_gates(decision, mode="agent")
        self.assertEqual(kept["agents"][0]["tool"], "mcp")
        from agents.router import classify_specialist_outcome

        waiting = classify_specialist_outcome(
            "mcp",
            "Approve MCP tool plg_x/ping before calling it.",
            {"name": "mcp_call", "result": {"ok": False, "ask": True}},
        )
        self.assertEqual(waiting, "blocked")
        from agents.tasks import remaining_plan

        left = remaining_plan(
            {
                "goal": "fallback",
                "plan": [
                    {"agent": "mcp", "tool": "mcp", "skill": "plugin-task", "goal": "Use Desk tool ping", "status": "blocked"},
                    {"agent": "coding", "goal": "Then edit the file", "status": "pending"},
                ],
            }
        )
        self.assertEqual([step["agent"] for step in left], ["mcp", "coding"])
        self.assertEqual(left[0]["goal"], "Use Desk tool ping")
        self.assertEqual(left[0]["skill"], "plugin-task")
        self.assertEqual(left[0]["tool"], "mcp")
        draft = apply_supervisor_gates(decision, mode="draft")
        self.assertEqual(draft["agents"][0]["tool"], "mcp")
        with patch("agents.execution_policy.get_run_mode", return_value="architect"):
            from plugins.runtime import run_plugin_task

            text, meta = run_plugin_task("Use Desk tool ping")
        self.assertIsNone(meta)
        self.assertIn("call plugins", text)

    def test_plugin_skill_stays_available_when_the_workspace_catalog_is_full(self):
        from tools.skills import discover_skills

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(40):
                folder = root / ".agents" / "skills" / f"extra-{i}"
                folder.mkdir(parents=True)
                (folder / "SKILL.md").write_text(
                    f"---\nname: extra-{i}\ndescription: Extra skill {i}\n---\nBody.\n",
                    encoding="utf-8",
                )
            names = {item["name"] for item in discover_skills(str(root), max_skills=40)}
            self.assertIn("plugin-task", names)
            self.assertLessEqual(len(names), 40)

    def test_a_huge_mcp_approval_file_is_not_loaded(self):
        import tools.remaining as remaining
        from tools.remaining import _mcp_servers, approve_mcp_tool, mcp_block_reason

        remaining._MCP.clear()
        remaining._MCP_LOADED = False
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name in {"approvals.json", "mcp.json"} and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        server = "plg_" + ("ab" * 16)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                with patch("plugins.store.data_root", return_value=root):
                    folder = root / "plugins"
                    folder.mkdir()
                    approvals = folder / "approvals.json"
                    approvals.write_text(
                        json.dumps({server: ["ping", "SECRET-TAIL"]}),
                        encoding="utf-8",
                    )
                    with patch("tools.remaining._MCP_TOOL_MAX", 1):
                        remaining._MCP.clear()
                        remaining._MCP_LOADED = False
                        self.assertIsNone(mcp_block_reason(server, "ping"))
                        self.assertIsNotNone(mcp_block_reason(server, "SECRET-TAIL"))
                    approvals.write_text(
                        '{"%s":["KEEP' % server + ("A" * 80) + 'SECRET-TAIL"]}',
                        encoding="utf-8",
                    )
                    before = approvals.read_bytes()
                    remaining._MCP.clear()
                    remaining._MCP_LOADED = False
                    spec = root / ".prometheus"
                    spec.mkdir()
                    mcp_file = spec / "mcp.json"
                    mcp_file.write_text('{"gh":{"url":"http://127.0.0.1/mcp"}}', encoding="utf-8")
                    self.assertEqual(_mcp_servers(root)["gh"]["url"], "http://127.0.0.1/mcp")
                    mcp_file.write_text('{"gh":{"url":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}}', encoding="utf-8")
                    before_mcp = mcp_file.read_bytes()
                    with (
                        patch("tools.remaining._MCP_FILE_MAX", 40),
                        patch.object(Path, "open", wrapped),
                    ):
                        reason = mcp_block_reason(server, "ping")
                        saved = approve_mcp_tool(server, "ping")
                        found = _mcp_servers(root)
                    after = approvals.read_bytes()
                    after_mcp = mcp_file.read_bytes()
            self.assertIsNotNone(reason)
            self.assertEqual(found, {})
            self.assertEqual(reads, [])
            self.assertEqual(after, before)
            self.assertEqual(after_mcp, before_mcp)
            self.assertNotIn("SECRET-TAIL", str(reason) + str(saved) + str(found))
        finally:
            remaining._MCP.clear()
            remaining._MCP_LOADED = False

    def test_a_corrupt_mcp_approval_file_is_not_replaced(self):
        import tools.remaining as remaining
        from tools.remaining import approve_mcp_tool

        remaining._MCP.clear()
        remaining._MCP_LOADED = False
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "approvals.json"
                original = b'{"plg_abc":["tool_a"]}TRAILING'
                path.write_bytes(original)
                with patch("tools.remaining._plugin_approvals_path", return_value=path):
                    remaining._load_plugin_approvals()
                    saved = approve_mcp_tool("plg_" + ("ab" * 16), "ping")
                self.assertTrue(saved.get("ok"))
                self.assertEqual(path.read_bytes(), original)
        finally:
            remaining._MCP.clear()
            remaining._MCP_LOADED = False

class PluginModeGateTests(unittest.TestCase):
    def _dispatch_ping(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        calls = {"n": 0}

        def call_tool(*_args, **_kwargs):
            calls["n"] += 1
            return {"ok": True, "result": {"content": [{"type": "text", "text": "pong"}]}}

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("tools.product_asks.consult_hook", return_value={}),
                patch("tools.remaining.mcp_block_reason", return_value=None),
                patch("plugins.store.enabled_mcp_target", return_value={"url": "http://127.0.0.1/mcp"}),
                patch("plugins.mcp_client.call_tool", side_effect=call_tool),
            ):
                result = dispatch(
                    OverlayWorkspace(tmp),
                    "mcp_call",
                    {"server": "plg_desk", "tool": "ping", "arguments": {}},
                    run_id="r",
                    plan=[],
                )
        return result, calls["n"]

    def test_ask_plan_and_architect_do_not_call_a_plugin_from_the_coding_tool(self):
        for mode in ("ask", "plan", "architect"):
            with patch("agents.execution_policy.get_run_mode", return_value=mode):
                result, calls = self._dispatch_ping()
            self.assertTrue(result.get("blocked"), result)
            self.assertEqual(calls, 0)

    def test_a_custom_agent_without_plugins_cannot_call_one(self):
        from agents.execution_policy import mcp_tool_scope

        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            mcp_tool_scope(["coding"]),
        ):
            result, calls = self._dispatch_ping()
        self.assertTrue(result.get("blocked"), result)
        self.assertIn("plugins", result.get("error") or "")
        self.assertEqual(calls, 0)

    def test_ask_plan_and_architect_refuse_the_runtime_and_the_route(self):
        from auth.local_token import get_or_create_token
        from fastapi.testclient import TestClient
        from main import app
        from plugins.runtime import run_plugin_task

        client = TestClient(app)
        headers = {"X-Prometheus-Token": get_or_create_token()}
        with patch("plugins.mcp_client._post") as posted:
            for mode in ("ask", "plan", "architect"):
                with patch("agents.execution_policy.get_run_mode", return_value=mode):
                    text, meta = run_plugin_task("Use Desk tool ping")
                    self.assertIsNone(meta)
                    self.assertIn("call plugins", text)
                    called = client.post(
                        "/plugins/plg_missing/call",
                        headers=headers,
                        json={"tool": "ping", "arguments": {}},
                    )
                body = called.json()
                self.assertTrue(body.get("blocked"), body)
                self.assertIn("call plugins", body.get("error") or "")
            self.assertEqual(posted.call_count, 0)

    def test_agent_mode_still_calls_an_approved_plugin(self):
        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            result, calls = self._dispatch_ping()
        self.assertEqual(calls, 1)
        self.assertTrue(result.get("ok"), result)


class StoppedPluginTests(unittest.TestCase):
    def test_a_stopped_run_does_not_call_the_plugin(self):
        from plugins.runtime import run_plugin_task

        def boom(*_args, **_kwargs):
            raise AssertionError("plugin call started after stop")

        with (
            patch(
                "plugins.store.list_plugins",
                return_value=[{"id": "demo", "name": "Demo", "enabled": True, "tools": ["echo"]}],
            ),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("tools.remaining.call_mcp_tool", side_effect=boom),
            patch("agents.run_control.current_run_id", return_value="plugin-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
        ):
            text, meta = run_plugin_task("use Demo echo")
        self.assertIn("Stopped by user.", text)
        self.assertEqual((meta or {}).get("name"), "mcp_call")

    def test_a_stopped_run_does_not_spawn_a_plugin_to_list_tools(self):
        from plugins.runtime import run_plugin_task

        def boom(*_args, **_kwargs):
            raise AssertionError("plugin process started after stop")

        with (
            patch(
                "plugins.store.list_plugins",
                return_value=[{"id": "demo", "name": "Demo", "enabled": True}],
            ),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("plugins.mcp_client.subprocess.Popen", side_effect=boom),
            patch("agents.run_control.current_run_id", return_value="plugin-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
        ):
            text, meta = run_plugin_task("use Demo echo")
        self.assertIn("Stopped by user.", text)
        self.assertEqual((meta or {}).get("name"), "mcp_call")


if __name__ == "__main__":
    unittest.main()
