"""Path and schedule guards found in the v0.1.5 audit."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


NB = {
    "nbformat": 4,
    "nbformat_minor": 5,
    "metadata": {},
    "cells": [{"cell_type": "code", "metadata": {}, "source": "print(1)\n", "outputs": []}],
}


class PathGuardTests(unittest.TestCase):
    def test_an_extra_root_read_cannot_leave_the_folder(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            extra = parent / "extra"
            extra.mkdir()
            secret = parent / "secret.txt"
            secret.write_text("TOP-SECRET", encoding="utf-8")
            proj = parent / "proj"
            proj.mkdir()
            (proj / ".prometheus").mkdir()
            (proj / ".prometheus" / "extra-roots").write_text(f"lib={extra}\n", encoding="utf-8")
            result = dispatch(
                OverlayWorkspace(proj),
                "read_file",
                {"path": "lib:../secret.txt"},
                run_id="r",
                plan=[],
            )
        self.assertFalse(result.get("ok"))
        self.assertNotIn("TOP-SECRET", str(result.get("content") or ""))

    def test_a_notebook_edit_cannot_leave_the_workspace(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            outside = parent / "out.ipynb"
            outside.write_text(json.dumps(NB), encoding="utf-8")
            proj = parent / "proj"
            proj.mkdir()
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
            ):
                result = dispatch(
                    OverlayWorkspace(proj),
                    "edit_notebook",
                    {"path": "../out.ipynb", "index": 0, "source": "print(2)\n"},
                    run_id="r",
                    plan=[],
                )
            body = outside.read_text(encoding="utf-8")
        self.assertFalse(result.get("ok"))
        self.assertNotIn("print(2)", body)

    def test_a_test_path_cannot_leave_the_workspace(self):
        from tools.diagnostics import discover_test_command

        with tempfile.TemporaryDirectory() as tmp:
            cmd = discover_test_command(Path(tmp), "../outside_tests")
        self.assertNotIn("../outside_tests", cmd)

    def test_a_scheduled_custom_agent_drops_desktop_browser_and_mcp(self):
        from agents.orchestrator_schedule import _fire_one

        seen = {}

        class Graph:
            async def ainvoke(self, state):
                seen["tools"] = state.get("custom_agent_tools")
                return {"reply": "ok"}

        async def fire():
            with (
                patch("agents.router.create_router_graph", return_value=Graph()),
                patch("config.get_llm_api_key", return_value=""),
                patch("config.get_llm_provider", return_value="openai"),
                patch("memory.chat_log.append_chat_log"),
                patch(
                    "custom_agents.store.get_agent",
                    return_value={"id": "a", "tools": ["coding", "desktop", "mcp"]},
                ),
                patch("custom_agents.context.build_agent_system_prompt", return_value=""),
            ):
                await _fire_one(
                    {
                        "chat_id": "",
                        "task": "check the build",
                        "custom_agent_id": "a",
                        "custom_agent_tools": ["coding", "desktop", "browser", "mcp", "send", "delete"],
                    }
                )

        asyncio.run(fire())
        self.assertEqual(seen["tools"], ["coding"])


if __name__ == "__main__":
    unittest.main()
