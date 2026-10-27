"""Ask mode can read the open folder without the coding agent."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from tools.workspace_io import _clear_ws_caches
from tools.workspace_read import (
    coding_workspace_note,
    files_in_tree_order,
    try_workspace_file_read,
    workspace_read_kind,
)


class TreeOrderTests(unittest.TestCase):
    def test_folders_come_before_sibling_files(self) -> None:
        ordered = files_in_tree_order(["readme.md", "src/a.py", "src/", "src/b.py"])
        self.assertEqual(ordered, ["src/a.py", "src/b.py", "readme.md"])

    def test_names_sort_like_the_file_tree(self) -> None:
        ordered = files_in_tree_order(
            ["10-deployment.pdf", "1-intro-ml.pdf", "2-linear.pdf", "1-explore-data.pdf"]
        )
        self.assertEqual(ordered[0], "1-explore-data.pdf")
        self.assertEqual(ordered[1], "1-intro-ml.pdf")


class WorkspaceReadTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_ws_caches()

    def test_a_plain_question_is_not_a_file_read(self) -> None:
        self.assertEqual(workspace_read_kind("hi"), "")
        self.assertIsNone(try_workspace_file_read("hi"))

    def test_an_edit_stays_with_the_coding_agent(self) -> None:
        self.assertEqual(workspace_read_kind("read first file and fix the typo"), "")

    def test_read_first_file_uses_tree_order_and_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "b.txt").write_text("second file", encoding="utf-8")
            (root / "a.txt").write_text("alpha body", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "z.py").write_text("print(1)\n", encoding="utf-8")
            _clear_ws_caches()
            with (
                patch("config.get_workspace_root", return_value=str(root)),
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
            ):
                block, tool = try_workspace_file_read("read first file")
        self.assertEqual(tool["result"], "src/z.py")
        self.assertIn("Selected files: src/z.py", block)
        self.assertIn("print(1)", block)
        self.assertIn("Also in this folder:", block)
        self.assertIn("a.txt", block)
        self.assertNotIn("alpha body", block)
        self.assertNotIn("second file", block)

    def test_named_pdf_text_is_extracted(self) -> None:
        import pymupdf

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text((72, 72), "Hello from the lecture")
            doc.save(root / "1-explore-data.pdf")
            doc.close()
            (root / "notes.txt").write_text("not this one", encoding="utf-8")
            _clear_ws_caches()
            with (
                patch("config.get_workspace_root", return_value=str(root)),
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
            ):
                block, tool = try_workspace_file_read("read 1-explore-data.pdf")
        self.assertEqual(tool["result"], "1-explore-data.pdf")
        self.assertIn("Hello from the lecture", block)
        self.assertNotIn("not this one", block)

    def test_missing_folder_says_so(self) -> None:
        with patch("config.get_workspace_root", return_value=""):
            block, tool = try_workspace_file_read("read first file")
        self.assertEqual(tool["result"], "no folder")
        self.assertIn("No project folder is linked", block)

    def test_snapshot_note_keeps_the_index(self) -> None:
        note = coding_workspace_note(
            "# Imported project repository\n"
            "**Tree root label:** `ML`\n\n"
            "_(Sandbox Python cannot open files on disk.)_\n\n"
            "## Repository tree (recursive index)\n\n"
            "ML/\n\n"
            "ML/1-explore-data.pdf | 10 bytes | [binary]\n\n"
            "## File excerpts\n\n"
            "full body that should stay out"
        )
        self.assertIn("1-explore-data.pdf", note)
        self.assertIn("ML", note)
        self.assertIn("Ask mode still reads", note)
        self.assertNotIn("cannot open files on disk", note)
        self.assertNotIn("full body", note)

    def test_whats_in_file_1_reads_every_numbered_pdf(self) -> None:
        import pymupdf

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, sentence in (
                ("1-explore-data.pdf", "Explore the columns before training"),
                ("1-intro-ml.pdf", "Introduction to supervised learning"),
                ("10-deployment.pdf", "Ship the model last"),
                ("2-linear.pdf", "Linear models come next"),
            ):
                doc = pymupdf.open()
                page = doc.new_page()
                page.insert_text((72, 72), sentence)
                doc.save(root / name)
                doc.close()
            _clear_ws_caches()
            with (
                patch("config.get_workspace_root", return_value=str(root)),
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
            ):
                self.assertEqual(workspace_read_kind("what's in file 1?"), "numbered")
                block, tool = try_workspace_file_read("what's in file 1?")
        self.assertEqual(tool["result"], "1-explore-data.pdf, 1-intro-ml.pdf")
        self.assertIn("Explore the columns before training", block)
        self.assertIn("Introduction to supervised learning", block)
        self.assertNotIn("Ship the model last", block)
        self.assertNotIn("Linear models come next", block)
        self.assertIn("Do not say reading is blocked", block)

    def test_a_content_question_without_a_file_is_not_a_read(self) -> None:
        self.assertEqual(workspace_read_kind("what's the weather"), "")
        self.assertEqual(workspace_read_kind("what's in file 1 and fix the typo"), "")

    def test_file_number_falls_back_to_tree_position(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("alpha body", encoding="utf-8")
            (root / "b.txt").write_text("beta body", encoding="utf-8")
            _clear_ws_caches()
            with (
                patch("config.get_workspace_root", return_value=str(root)),
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
            ):
                block, tool = try_workspace_file_read("what's in file 1?")
        self.assertEqual(tool["result"], "a.txt")
        self.assertIn("alpha body", block)
        self.assertNotIn("beta body", block)

    def test_extracted_text_survives_the_dynamic_budget(self) -> None:
        from memory.prompt_assembly import assemble_turn_context

        padding = "INDEX LINE about the folder\n" * 140
        tool = (
            "LINKED FOLDER (read from disk on this turn).\n"
            + padding
            + "Extracted text of `1-explore-data.pdf`:\nExplore the columns before training"
        )
        pack = assemble_turn_context(
            user_message="what's in file 1?",
            memory_context="remembered fact " * 4000,
            tool_system=tool,
        )
        self.assertIn("Explore the columns before training", pack.system)

    def test_coding_mode_reads_in_chat(self) -> None:
        from agents.supervisor import compute_supervisor_decision

        read = compute_supervisor_decision("k", "xai", "read first file", coding_mode=True)
        self.assertFalse(read["run_agent"])
        self.assertEqual(read["agents"], [])
        numbered = compute_supervisor_decision("k", "xai", "what's in file 1?", coding_mode=True)
        self.assertFalse(numbered["run_agent"])
        self.assertEqual(numbered["agents"], [])
        edit = compute_supervisor_decision(
            "k", "xai", "read first file and fix the typo", coding_mode=True
        )
        self.assertTrue(edit["run_agent"])
        self.assertEqual(edit["agents"][0]["agent"], "coding")

    def test_chat_tools_include_the_read(self) -> None:
        from tools.runner import run_tools_for_turn

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("alpha body", encoding="utf-8")
            _clear_ws_caches()
            with (
                patch("config.get_workspace_root", return_value=str(root)),
                patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
            ):
                block, tool = run_tools_for_turn("read first file")
        self.assertIn("alpha body", block)
        self.assertEqual(tool["name"], "workspace_read")
        self.assertEqual(tool["result"], "a.txt")
