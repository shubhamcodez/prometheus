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

    def test_a_scheduled_custom_agent_drops_write_tools_including_shell_coding(self):
        from agents.orchestrator_schedule import _fire_one

        seen = {}

        class Graph:
            async def ainvoke(self, state, config=None):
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
                    return_value={"id": "a", "tools": ["coding", "shell", "desktop", "mcp", "finance"]},
                ),
                patch("custom_agents.context.build_agent_system_prompt", return_value=""),
            ):
                await _fire_one(
                    {
                        "chat_id": "",
                        "task": "check the build",
                        "custom_agent_id": "a",
                        "custom_agent_tools": [
                            "coding",
                            "shell",
                            "desktop",
                            "browser",
                            "mcp",
                            "send",
                            "delete",
                            "finance",
                        ],
                    }
                )

        asyncio.run(fire())
        self.assertEqual(seen["tools"], ["finance"])

    def test_a_scheduled_fire_waits_until_the_agent_scope_is_ready(self):
        from agents.orchestrator_schedule import _fire_one

        calls = {"n": 0}

        def graph():
            calls["n"] += 1
            raise AssertionError("the router should not run")

        async def fire():
            with (
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch(
                    "custom_agents.store.get_agent",
                    return_value={"id": "a", "scope_ready": False, "tools": ["coding"], "name": "Inbox"},
                ),
                patch("agents.router.create_router_graph", side_effect=graph),
            ):
                await _fire_one(
                    {"id": "s1", "chat_id": "c", "task": "check the inbox", "custom_agent_id": "a"}
                )

        asyncio.run(fire())
        self.assertEqual(calls["n"], 0)

    def test_walks_do_not_enter_a_linked_directory(self):
        import os
        import shutil
        import subprocess

        from agents.run_control import _checkpoint_folders
        from tools.coding_harness import _walk
        from tools.file_grep import search_python_scan
        from tools.overlay_workspace import OverlayWorkspace
        from tools.remaining import fan_worktrees
        from tools.skills import iter_skill_markdown
        from tools.workspace_io import _iter_files, copy_tree

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            outside = Path(td) / "outside"
            root.mkdir()
            outside.mkdir()
            (outside / "secret.txt").write_text("SECRET-LINK\n", encoding="utf-8")
            (root / "keep.txt").write_text("keep\n", encoding="utf-8")
            os.symlink(str(outside), root / "linkdir", target_is_directory=True)
            if os.name == "nt":
                subprocess.check_call(["cmd", "/c", "mklink", "/J", str(root / "junc"), str(outside)])
            workspace = OverlayWorkspace(str(root))
            listed = workspace.list_rel_paths()
            self.assertIn("keep.txt", listed)
            self.assertFalse(any("secret.txt" in name for name in listed))
            copied = Path(td) / "copied"
            workspace.materialize(copied)
            names = [path.name for path in copied.rglob("*")]
            self.assertIn("keep.txt", names)
            self.assertNotIn("secret.txt", names)
            self.assertFalse((copied / "linkdir").exists())
            self.assertFalse((copied / "junc").exists())
            tree_copy = Path(td) / "tree-copy"
            copy_tree(root, tree_copy)
            tree_names = [path.name for path in tree_copy.rglob("*")]
            self.assertIn("keep.txt", tree_names)
            self.assertNotIn("secret.txt", tree_names)
            self.assertFalse((tree_copy / "linkdir").exists())
            self.assertFalse((tree_copy / "junc").exists())
            copies = fan_worktrees(root, 1, ["linkdir/secret.txt", "junc/secret.txt", "keep.txt"])
            self.addCleanup(lambda: [shutil.rmtree(path, ignore_errors=True) for path in copies])
            copied_names = [path.name for path in Path(copies[0]).rglob("*")]
            self.assertIn("keep.txt", copied_names)
            self.assertNotIn("secret.txt", copied_names)
            (outside / "SKILL.md").write_text("SECRET-LINK\n", encoding="utf-8")
            (root / "real").mkdir()
            (root / "real" / "SKILL.md").write_text("keep skill\n", encoding="utf-8")
            skills = [path.name for path in iter_skill_markdown(root)]
            self.assertEqual(skills, ["SKILL.md"])
            self.assertEqual(iter_skill_markdown(root)[0].read_text(encoding="utf-8"), "keep skill\n")
            folders = [path.name for path in _checkpoint_folders(root, None)]
            self.assertNotIn("linkdir", folders)
            self.assertNotIn("junc", folders)
            self.assertIn("real", folders)
            walked = _walk(root)
            self.assertFalse(any(name.endswith("secret.txt") for name in walked))
            files = [
                f"{rel}/{name}" if rel else name
                for rel, names in _iter_files(root, skip_hidden=False)
                for name in names
            ]
            self.assertNotIn("secret.txt", [Path(item).name for item in files if "link" in item or "junc" in item])
            self.assertIn("keep.txt", files)
            found, _truncated = search_python_scan(root, "SECRET-LINK", max_results=10)
            self.assertEqual(found, [])

    def test_other_walkers_do_not_return_the_outside_file(self):
        import os
        import subprocess
        import unittest as ut

        from tools.agents_init import _scan
        from tools.code_index import list_source_files
        from tools.diagnostics import _collect_test_files
        from tools.office_check import _iter_office
        from tools.product_wave2 import find_ai_comments
        from tools.project_repository import build_repository_snapshot
        from tools.remaining import _workspace_snapshot
        from tools.test_worker import _suite_from_files
        from tools.workspace_io import tree_stamp

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            outside = Path(td) / "outside"
            root.mkdir()
            outside.mkdir()
            (outside / "leak.py").write_text("def leak():\n    return 'SECRET-OUT'\n", encoding="utf-8")
            (outside / "notes.docx").write_bytes(b"PK")
            (outside / "test_leak.py").write_text("raise RuntimeError('left the root')\n", encoding="utf-8")
            (outside / "ai.py").write_text("# AI! edit this\n", encoding="utf-8")
            (root / "keep.py").write_text("def keep():\n    return 1\n", encoding="utf-8")
            os.symlink(str(outside), root / "linkdir", target_is_directory=True)
            if os.name == "nt":
                subprocess.check_call(["cmd", "/c", "mklink", "/J", str(root / "junc"), str(outside)])
            with patch("tools.file_grep.rg_path", return_value=None):
                names = " ".join(list_source_files(root))
            self.assertIn("keep.py", names)
            self.assertNotIn("leak.py", names)
            self.assertNotIn("test_leak.py", names)
            info = _scan(root)
            self.assertFalse(any("leak" in item or "test_leak" in item for item in info["tests"]))
            suite = _suite_from_files(ut.TestLoader(), str(root), "test_*.py")
            self.assertEqual(suite.countTestCases(), 0)
            (root / "__init__.py").write_text("", encoding="utf-8")
            (root / "test_ok.py").write_text(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_a(self):\n"
                "        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            from tools.test_worker import _load_suite

            loaded = _load_suite(ut.TestLoader(), str(root), ".", "test_*.py")
            self.assertEqual(loaded.countTestCases(), 1)
            collected = [path.name for path in _collect_test_files(root)]
            self.assertIn("test_ok.py", collected)
            self.assertNotIn("test_leak.py", collected)
            self.assertEqual(_iter_office(root), [])
            self.assertEqual(find_ai_comments(root), [])
            snap = build_repository_snapshot(str(root))
            self.assertNotIn("SECRET-OUT", snap)
            self.assertNotIn("leak.py", snap)
            watched = _workspace_snapshot(root)
            self.assertNotIn("leak.py", " ".join(watched))
            with patch("tools.workspace_io._root", return_value=root):
                stamp = tree_stamp()
            self.assertTrue(stamp.get("ok"))
            self.assertEqual(stamp["count"], 4)


if __name__ == "__main__":
    unittest.main()
