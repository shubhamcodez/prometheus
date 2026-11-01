"""Shareable local canvases: durable store, share token, agent write."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class CanvasStoreTests(unittest.TestCase):
    def test_create_share_and_revoke(self):
        from tools import canvas_store as cs

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.canvas_store.data_root", return_value=Path(td)):
                created = cs.create_canvas(
                    title="Demo",
                    kind="html",
                    body="<h1>Hello</h1>",
                    chat_id="c1",
                )
                self.assertTrue(created["ok"], created)
                cid = created["canvas"]["id"]
                listed = cs.list_canvases(chat_id="c1")
                self.assertEqual(len(listed["canvases"]), 1)
                shared = cs.mint_share_token(cid)
                self.assertTrue(shared["ok"], shared)
                token = shared["token"]
                self.assertTrue(shared["path"].endswith(token))
                got = cs.get_by_share_token(token)
                self.assertTrue(got["ok"], got)
                self.assertIn("Hello", got["canvas"]["body"])
                status, media, html = cs.share_page_html(token)
                self.assertEqual(status, 200)
                self.assertIn("text/html", media)
                self.assertIn("Hello", html)
                cs.revoke_share_token(cid)
                missing = cs.get_by_share_token(token)
                self.assertFalse(missing["ok"])

    def test_agent_write_and_update(self):
        from tools import canvas_store as cs

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.canvas_store.data_root", return_value=Path(td)):
                first = cs.write_canvas_from_agent(
                    title="Flow",
                    body="graph TD; A-->B",
                    kind="mermaid",
                    chat_id="chat-a",
                )
                self.assertTrue(first["ok"], first)
                self.assertTrue(str(first.get("uri") or "").startswith("canvas://"))
                cid = first["id"]
                second = cs.write_canvas_from_agent(
                    title="Flow",
                    body="graph TD; A-->C",
                    kind="mermaid",
                    chat_id="chat-a",
                    canvas_id=cid,
                )
                self.assertTrue(second["ok"], second)
                loaded = cs.get_canvas(cid)
                self.assertIn("A-->C", loaded["canvas"]["body"])

    def test_oversized_body_is_refused(self):
        from tools import canvas_store as cs

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.canvas_store.data_root", return_value=Path(td)):
                out = cs.create_canvas(title="Big", body="x" * (cs._BODY_MAX + 10))
                self.assertFalse(out["ok"])


class CanvasSlashAndToolTests(unittest.TestCase):
    def test_slash_new_and_share(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            with patch("tools.canvas_store.data_root", return_value=Path(td)):
                created = run_slash("canvas", "new Board", chat_id="c9")
                self.assertTrue(created.get("ok"), created)
                self.assertEqual(created.get("kind"), "canvas")
                cid = created.get("canvas_id")
                shared = run_slash("canvas", f"share {cid}", chat_id="c9")
                self.assertTrue(shared.get("ok"), shared)
                self.assertIn("/canvas/share/", shared.get("markdown") or "")

    def test_swe_write_canvas_tool(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("tools.canvas_store.data_root", return_value=root / "data"):
                with patch("agents.run_control.current_chat_id", return_value="chat-z"):
                    out = dispatch(
                        OverlayWorkspace(str(root)),
                        "write_canvas",
                        {"title": "Box", "kind": "html", "body": "<p>ok</p>"},
                        run_id="r1",
                        plan=[],
                    )
                self.assertTrue(out.get("ok"), out)
                self.assertTrue(str(out.get("uri") or "").startswith("canvas://"))

    def test_share_route_skips_api_token(self):
        from tools.product_asks import route_skips_api_token

        self.assertTrue(route_skips_api_token("/canvas/share/abc123", "GET"))
        self.assertFalse(route_skips_api_token("/canvases", "GET"))


if __name__ == "__main__":
    unittest.main()
