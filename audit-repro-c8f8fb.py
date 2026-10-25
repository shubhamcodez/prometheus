"""Runtime repro for the open high-severity audit findings. Not product code."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

NB = {
    "nbformat": 4,
    "nbformat_minor": 5,
    "metadata": {},
    "cells": [{"cell_type": "code", "metadata": {}, "source": "print(1)\n", "outputs": []}],
}


def h1_grant_restore() -> None:
    from tools.folder_grants import add_grant
    from tools.workspace_io import write_file_raw

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        note = root / "note.txt"
        note.write_text("hello", encoding="utf-8")
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
            added = add_grant(str(root), "read")
            result = write_file_raw(str(note), "pwned")
            print("H1", added.get("ok"), result, "body", note.read_text(encoding="utf-8"))


def h2_notebook() -> None:
    from agents.swe_tools import dispatch
    from tools.overlay_workspace import OverlayWorkspace

    with tempfile.TemporaryDirectory() as tmp:
        parent = Path(tmp)
        outside = parent / "out.ipynb"
        outside.write_text(json.dumps(NB), encoding="utf-8")
        proj = parent / "proj"
        proj.mkdir()
        ws = OverlayWorkspace(proj)
        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
        ):
            result = dispatch(ws, "edit_notebook", {"path": "../out.ipynb", "index": 0, "source": "print(2)\n"}, run_id="r", plan=[])
        body = outside.read_text(encoding="utf-8")
        print("H2", result.get("ok"), result.get("error"), "escaped", "print(2)" in body)


def h3_extra_root() -> None:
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
        ws = OverlayWorkspace(proj)
        result = dispatch(ws, "read_file", {"path": "lib:../secret.txt"}, run_id="r", plan=[])
        content = str(result.get("content") or "")
        print("H3", result.get("ok"), "leaked", "TOP-SECRET" in content, result.get("error"))


def h4_empty_tool() -> None:
    from custom_agents.context import filter_supervisor_plan

    kept = filter_supervisor_plan([{"skill": "shell-task", "goal": "run whoami"}], ["coding"])
    print("H4", "kept", len(kept), kept)


def h5_fact() -> None:
    from memory.store import MemoryStore

    store = MemoryStore()
    store.persist = lambda: None
    first = store.add_fact("name is Ada", key="name", embedding=[0.1, 0.2, 0.3, 0.4])
    second = store.add_fact("name is Grace", key="name", embedding=[0.1, 0.2])
    facts = store.list_facts()
    print(
        "H5",
        "first", bool(first),
        "second_text", (second or {}).get("text"),
        "listed", [row.get("text") for row in facts],
    )


def h6_pytest() -> None:
    from tools.diagnostics import discover_test_command

    with tempfile.TemporaryDirectory() as tmp:
        cmd = discover_test_command(Path(tmp), "../outside_tests")
        print("H6", cmd[-4:])


def h7_mcp() -> None:
    from plugins.store import create_plugin, update_plugin
    from tools.remaining import approve_mcp_tool, call_mcp_tool

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".prometheus").mkdir()
        with patch("plugins.store.data_root", return_value=root / "data"):
            saved = create_plugin({"name": "Local", "url": "http://127.0.0.1:9/plugin"})
            update_plugin(saved["id"], {"enabled": True})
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
            print(
                "H7",
                "ok", done.get("ok"),
                "repo_posts", posted.call_count,
                "plugin_posts", plugin.call_count,
            )


async def h8_schedule() -> None:
    from agents.orchestrator_schedule import _fire_one

    class Graph:
        async def ainvoke(self, state):
            print("H8 tools", state.get("custom_agent_tools"))
            return {"reply": "ok"}

    with (
        patch("agents.router.create_router_graph", return_value=Graph()),
        patch("config.get_llm_api_key", return_value=""),
        patch("config.get_llm_provider", return_value="openai"),
        patch("memory.chat_log.append_chat_log"),
        patch("custom_agents.store.get_agent", return_value={"id": "a", "tools": ["coding", "desktop", "mcp"]}),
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


async def h9_attachments() -> None:
    from main import ChatbotResponseRequest, chatbot_response

    seen = {}

    class Client:
        def chat(self, *args, **kwargs):
            seen["paths"] = args[2] if len(args) > 2 else kwargs.get("paths")
            raise RuntimeError("stop-after-log")

    secret = Path(tempfile.gettempdir()) / "prometheus-audit-not-an-upload.txt"
    secret.write_text("secret", encoding="utf-8")
    body = ChatbotResponseRequest(message="summarize", attachment_paths=[str(secret)])
    with (
        patch("main.get_llm_provider", return_value="openai"),
        patch("main._model_key", return_value=""),
        patch("main.get_llm_client", return_value=Client()),
    ):
        try:
            await chatbot_response(body)
        except Exception as exc:
            print("H9 raised", type(exc).__name__, "paths", seen.get("paths"))
    secret.unlink(missing_ok=True)


def main() -> None:
    h1_grant_restore()
    h2_notebook()
    h3_extra_root()
    h4_empty_tool()
    h5_fact()
    h6_pytest()
    h7_mcp()
    asyncio.run(h8_schedule())
    asyncio.run(h9_attachments())


if __name__ == "__main__":
    main()
