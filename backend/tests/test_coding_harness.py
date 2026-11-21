"""Coding mode edits the open file and named PDF, Word, markdown, and PNG files."""
from __future__ import annotations

import io
import math
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


GRID = textwrap.dedent(
    '''\
    """4x4 grid. The agent starts at (0, 0) and is done at (3, 3)."""

    ACTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1))


    class GridWorld:
        def __init__(self, size=4, step_penalty=-0.04):
            self.size = size
            self.step_penalty = step_penalty
            self.goal = (size - 1, size - 1)
            self.pos = (0, 0)

        def reset(self):
            self.pos = (0, 0)
            return self.pos

        def step(self, action):
            dx, dy = ACTIONS[int(action) % 4]
            x = min(self.size - 1, max(0, self.pos[0] + dx))
            y = min(self.size - 1, max(0, self.pos[1] + dy))
            self.pos = (x, y)
            done = self.pos == self.goal
            reward = 1.0 if done else self.step_penalty
            return self.pos, reward, done
    '''
)

TRAIN = textwrap.dedent(
    '''\
    """Tabular Q-learning on GridWorld. Prints the mean return of the last trials."""
    import random
    from envs.gridworld import GridWorld


    def train(episodes=40, seed=0):
        random.seed(seed)
        env = GridWorld()
        q = {}
        alpha, gamma, epsilon = 0.4, 0.95, 0.2

        def value(state):
            return q.setdefault(state, [0.0, 0.0, 0.0, 0.0])

        returns = []
        for episode in range(episodes):
            state = env.reset()
            total = 0.0
            for _ in range(40):
                row = value(state)
                action = random.randrange(4) if random.random() < epsilon else max(range(4), key=lambda i: row[i])
                nxt, reward, done = env.step(action)
                nxt_row = value(nxt)
                row[action] += alpha * (reward + (0.0 if done else gamma * max(nxt_row)) - row[action])
                total += reward
                state = nxt
                if done:
                    break
            returns.append(total)
        return sum(returns[-10:]) / 10


    if __name__ == "__main__":
        score = train()
        print(f"mean_return {score:.3f}")
    '''
)

CART = textwrap.dedent(
    '''\
    """Cart-pole with the classic discrete force. No gym dependency."""
    import math


    class CartPole:
        def __init__(self):
            self.gravity = 9.8
            self.masscart = 1.0
            self.masspole = 0.1
            self.length = 0.5
            self.force_mag = 10.0
            self.tau = 0.02
            self.reset()

        def reset(self):
            self.state = (0.0, 0.0, 0.02, 0.0)
            return self.state

        def step(self, action):
            x, x_dot, theta, theta_dot = self.state
            force = self.force_mag if int(action) == 1 else -self.force_mag
            costheta = math.cos(theta)
            sintheta = math.sin(theta)
            total = self.masscart + self.masspole
            polemass_length = self.masspole * self.length
            temp = (force + polemass_length * theta_dot ** 2 * sintheta) / total
            thetaacc = (self.gravity * sintheta - costheta * temp) / (
                self.length * (4.0 / 3.0 - self.masspole * costheta ** 2 / total)
            )
            xacc = temp - polemass_length * thetaacc * costheta / total
            x = x + self.tau * x_dot
            x_dot = x_dot + self.tau * xacc
            theta = theta + self.tau * theta_dot
            theta_dot = theta_dot + self.tau * thetaacc
            self.state = (x, x_dot, theta, theta_dot)
            done = abs(x) > 2.4 or abs(theta) > 0.21
            return self.state, 1.0, done
    '''
)


def _assets(root: Path) -> None:
    import pymupdf
    from docx import Document
    from PIL import Image

    (root / "envs").mkdir()
    (root / "notes").mkdir()
    (root / "assets").mkdir()
    (root / "envs" / "__init__.py").write_text("", encoding="utf-8")
    (root / "envs" / "gridworld.py").write_text(GRID, encoding="utf-8")
    (root / "envs" / "cartpole.py").write_text(CART, encoding="utf-8")
    (root / "train_grid.py").write_text(TRAIN, encoding="utf-8")
    (root / "notes" / "lab.md").write_text(
        "Gridworld step penalty is -0.04. Raise it when the agent refuses to move.\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        "# RL envs\n\n`python train_grid.py` trains the grid world. `envs/cartpole.py` is the pole.\n",
        encoding="utf-8",
    )
    document = Document()
    document.add_paragraph("Step penalty is -0.04.")
    document.save(root / "notes" / "brief.docx")
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Step penalty is -0.04.")
    pdf.save(root / "notes" / "sheet.pdf")
    pdf.close()
    image = Image.new("RGBA", (64, 64), (30, 40, 80, 255))
    image.save(root / "assets" / "mark.png")


class HarnessRouteTests(unittest.TestCase):
    def test_a_greeting_stays_in_chat_and_an_edit_runs_the_harness(self) -> None:
        from agents.router import apply_supervisor_gates
        from agents.supervisor import compute_supervisor_decision

        hello = compute_supervisor_decision("k", "xai", "hi", coding_mode=True)
        self.assertFalse(hello["run_agent"])
        edit = compute_supervisor_decision(
            "k", "xai", "change the step penalty in envs/gridworld.py", coding_mode=True
        )
        self.assertTrue(edit["run_agent"])
        self.assertEqual(edit["agents"][0]["agent"], "coding")
        kept = apply_supervisor_gates(edit, mode="ask", coding_mode=True)
        self.assertEqual(kept["agents"][0]["agent"], "coding")
        dropped = apply_supervisor_gates(edit, mode="ask", coding_mode=False)
        self.assertEqual(dropped["agents"], [])

    def test_ask_mode_still_blocks_shell_during_a_harness_write(self) -> None:
        from agents.execution_policy import deny_if_blocked, harness_write_scope

        with patch("agents.execution_policy.get_run_mode", return_value="ask"):
            self.assertIsNotNone(deny_if_blocked("workspace_write"))
            with harness_write_scope(True):
                self.assertIsNone(deny_if_blocked("workspace_write"))
                self.assertIsNotNone(deny_if_blocked("shell"))


class DemoEditTests(unittest.TestCase):
    def setUp(self) -> None:
        # CI settings default to Ask; overlay commit / host_exec need Agent.
        # Tests that assert Ask behavior patch get_run_mode back to ask locally.
        self._agent_mode = patch("agents.execution_policy.get_run_mode", return_value="agent")
        self._agent_mode.start()
        self.addCleanup(self._agent_mode.stop)
        self._agent_cfg = patch("config.get_run_mode", return_value="agent")
        self._agent_cfg.start()
        self.addCleanup(self._agent_cfg.stop)

    def test_open_file_and_grep_then_edit_every_format(self) -> None:
        from agents.swe_tools import dispatch
        from tools.coding_harness import harness_context, locate_mentions
        from tools.format_edit import read_rich_text
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            message = "change the step penalty in envs/gridworld.py and in notes/lab.md"
            found = locate_mentions(message, root)
            paths = {item["path"] for item in found}
            self.assertIn("envs/gridworld.py", paths)
            self.assertTrue(any(item["snippets"] for item in found))
            context = harness_context(
                "make this file use a smaller penalty",
                {"path": "notes/lab.md", "kind": "text", "dirty": True, "text": "draft penalty"},
                root,
            )
            self.assertIn("notes/lab.md", context)
            self.assertIn("draft penalty", context)
            self.assertIn("unsaved editor buffer", context)

            from agents.execution_policy import harness_write_scope

            ws = OverlayWorkspace(str(root))
            scope = harness_write_scope(True)
            scope.__enter__()
            self.addCleanup(lambda: scope.__exit__(None, None, None))
            read_pdf = dispatch(ws, "read_file", {"path": "notes/sheet.pdf"}, run_id="r", plan=[])
            self.assertIn("-0.04", read_pdf.get("content") or "")
            patched = dispatch(
                ws,
                "apply_patch",
                {
                    "path": "envs/gridworld.py",
                    "old": "step_penalty=-0.04",
                    "new": "step_penalty=-0.01",
                },
                run_id="r",
                plan=[],
            )
            self.assertTrue(patched.get("ok"), patched)
            doc = dispatch(
                ws,
                "edit_docx",
                {"path": "notes/brief.docx", "old": "-0.04", "new": "-0.01"},
                run_id="r",
                plan=[],
            )
            self.assertTrue(doc.get("ok"), doc)
            pdf = dispatch(
                ws,
                "edit_pdf",
                {"path": "notes/sheet.pdf", "old": "-0.04", "new": "-0.01"},
                run_id="r",
                plan=[],
            )
            self.assertTrue(pdf.get("ok"), pdf)
            image = dispatch(
                ws,
                "edit_image",
                {"path": "assets/mark.png", "text": "trained"},
                run_id="r",
                plan=[],
            )
            self.assertTrue(image.get("ok"), image)
            md = dispatch(
                ws,
                "apply_patch",
                {
                    "path": "notes/lab.md",
                    "old": "-0.04",
                    "new": "-0.01",
                },
                run_id="r",
                plan=[],
            )
            self.assertTrue(md.get("ok"), md)
            ws.apply_to_root()
            self.assertIn("step_penalty=-0.01", (root / "envs" / "gridworld.py").read_text(encoding="utf-8"))
            self.assertIn("-0.01", (root / "notes" / "lab.md").read_text(encoding="utf-8"))
            self.assertIn("-0.01", read_rich_text("brief.docx", (root / "notes" / "brief.docx").read_bytes()))
            self.assertIn("-0.01", read_rich_text("sheet.pdf", (root / "notes" / "sheet.pdf").read_bytes()))
            from PIL import Image

            stamped = Image.open(io.BytesIO((root / "assets" / "mark.png").read_bytes())).convert("RGBA")
            self.assertNotEqual(stamped.getpixel((12, 12))[:3], (30, 40, 80))

            import subprocess

            ran = subprocess.run(
                [sys.executable, "train_grid.py"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertIn("mean_return", ran.stdout)

    def test_direct_edit_locates_and_writes_before_the_model(self) -> None:
        import openpyxl
        from pptx import Presentation
        from PIL import Image

        from agents.coding_agent import run_coding_agent
        from tools.coding_harness import direct_edit, parse_direct_edit
        from tools.format_edit import read_rich_text

        self.assertIsNone(parse_direct_edit("change the step penalty in envs/gridworld.py"))
        self.assertEqual(parse_direct_edit("set step_penalty to -0.01 in envs/gridworld.py")["kind"], "assign")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            deck = Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = "Step penalty is -0.04."
            deck.save(root / "notes" / "deck.pptx")
            book = openpyxl.Workbook()
            book.active["A1"] = "Step penalty is -0.04."
            book.save(root / "notes" / "table.xlsx")
            book.close()
            Image.new("RGB", (64, 64), (30, 40, 80)).save(root / "assets" / "mark.jpg", format="JPEG")

            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                reply, tool = run_coding_agent(
                    "set step_penalty to -0.01 in envs/gridworld.py",
                    api_key="",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            self.assertIn("envs/gridworld.py", reply)
            self.assertEqual(tool.get("name"), "coding_harness")
            self.assertIn("step_penalty=-0.01", (root / "envs" / "gridworld.py").read_text(encoding="utf-8"))

            opened = direct_edit(
                "change `-0.04` to `-0.01`",
                root,
                {"path": "notes/lab.md", "kind": "text", "dirty": False, "text": ""},
            )
            self.assertTrue(opened and opened.get("ok"), opened)
            self.assertEqual(opened.get("via"), "open editor")
            self.assertIn("-0.01", (root / "notes" / "lab.md").read_text(encoding="utf-8"))

            named = direct_edit(
                "change `-0.04` to `-0.01` in notes/brief.docx notes/sheet.pdf notes/deck.pptx notes/table.xlsx",
                root,
            )
            self.assertTrue(named and named.get("ok"), named)
            self.assertCountEqual(
                named.get("paths"),
                ["notes/brief.docx", "notes/sheet.pdf", "notes/deck.pptx", "notes/table.xlsx"],
            )
            for rel in named["paths"]:
                self.assertIn("-0.01", read_rich_text(rel, (root / rel).read_bytes()), rel)

            stamped = direct_edit("stamp trained on assets/mark.png and assets/mark.jpg", root)
            self.assertTrue(stamped and stamped.get("ok"), stamped)
            png = Image.open(root / "assets" / "mark.png").convert("RGBA")
            jpg = Image.open(root / "assets" / "mark.jpg").convert("RGB")
            self.assertNotEqual(png.getpixel((12, 12))[:3], (30, 40, 80))
            self.assertNotEqual(jpg.getpixel((12, 12)), (30, 40, 80))

    def test_rl_demo_copy_is_edited_and_retrained(self) -> None:
        import shutil
        import subprocess

        from tools.coding_harness import direct_edit

        demo = Path(r"D:\rl-envs")
        source = demo / "envs" / "gridworld.py"
        if not source.is_file():
            self.skipTest("D:\\rl-envs is not on this machine")
        original = source.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rl-envs"
            from tools.workspace_io import copy_tree

            copy_tree(demo, root, ignore_names=frozenset({"__pycache__"}))
            edited = direct_edit("set step_penalty to -0.01 in envs/gridworld.py", root)
            self.assertTrue(edited and edited.get("ok"), edited)
            self.assertIn("envs/gridworld.py", edited.get("paths") or [])
            self.assertIn("step_penalty=-0.01", (root / "envs" / "gridworld.py").read_text(encoding="utf-8"))
            ran = subprocess.run(
                [sys.executable, "train_grid.py"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(ran.returncode, 0, ran.stderr)
            self.assertIn("mean_return", ran.stdout)
            self.assertEqual(source.read_text(encoding="utf-8"), original)

    def test_middle_window_reads_and_saves_pdf_office_and_png(self) -> None:
        import openpyxl
        from pptx import Presentation
        from PIL import Image

        from tools import workspace_io

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            deck = Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = "Step penalty is -0.04."
            deck.save(root / "notes" / "deck.pptx")
            book = openpyxl.Workbook()
            book.active["A1"] = "Step penalty is -0.04."
            book.save(root / "notes" / "table.xlsx")
            book.close()
            Image.new("RGB", (32, 32), (30, 40, 80)).save(root / "assets" / "mark.jpg", format="JPEG")
            with patch("tools.workspace_io.get_workspace_root", return_value=str(root)), patch(
                "agents.execution_policy.get_run_mode", return_value="agent"
            ):
                workspace_io._clear_ws_caches()
                for rel in ("notes/brief.docx", "notes/sheet.pdf", "notes/deck.pptx", "notes/table.xlsx"):
                    opened = workspace_io.read_file(rel)
                    self.assertTrue(opened.get("ok"), opened)
                    self.assertEqual(opened.get("kind"), "rich")
                    self.assertIn("-0.04", opened.get("content") or "", rel)
                    saved = workspace_io.write_file(rel, "Step penalty is -0.01.")
                    self.assertTrue(saved.get("ok"), saved)
                    again = workspace_io.read_file(rel)
                    self.assertIn("-0.01", again.get("content") or "", rel)
                    self.assertNotIn("-0.04", again.get("content") or "", rel)
                image = workspace_io.read_file("assets/mark.png")
                self.assertTrue(image.get("ok"), image)
                self.assertEqual(image.get("kind"), "image")
                self.assertTrue(str(image.get("image") or "").startswith("data:image/png;base64,"))
                self.assertIn("PNG", image.get("content") or "")
                jpeg = workspace_io.read_file("assets/mark.jpg")
                self.assertTrue(str(jpeg.get("image") or "").startswith("data:image/jpeg;base64,"))

    def test_unsaved_editor_text_is_the_text_that_gets_edited(self) -> None:
        from tools.coding_harness import direct_edit
        from tools.format_edit import editor_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            edited = direct_edit(
                "set step_penalty to -0.01",
                root,
                {
                    "path": "envs/gridworld.py",
                    "kind": "text",
                    "dirty": True,
                    "text": "# from the editor\nstep_penalty=-0.02\n",
                },
            )
            self.assertTrue(edited and edited.get("ok"), edited)
            written = (root / "envs" / "gridworld.py").read_text(encoding="utf-8")
            self.assertIn("# from the editor", written)
            self.assertIn("step_penalty=-0.01", written)
            self.assertNotIn("-0.02", written)
            doc = direct_edit(
                "change `-0.02` to `-0.01`",
                root,
                {
                    "path": "notes/brief.docx",
                    "kind": "text",
                    "dirty": True,
                    "text": "Step penalty is -0.02.",
                },
            )
            self.assertTrue(doc and doc.get("ok"), doc)
            self.assertEqual(
                editor_text("brief.docx", (root / "notes" / "brief.docx").read_bytes()),
                "Step penalty is -0.01.",
            )

    def test_run_file_executes_the_overlay_and_leaves_disk_alone(self) -> None:
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            disk = (root / "envs" / "gridworld.py").read_text(encoding="utf-8")
            from agents.execution_policy import harness_write_scope

            ws = OverlayWorkspace(str(root))
            with harness_write_scope(True):
                patched = dispatch(
                    ws,
                    "apply_patch",
                    {"path": "envs/gridworld.py", "old": "step_penalty=-0.04", "new": "step_penalty=-0.01"},
                    run_id="r",
                    plan=[],
                )
            self.assertTrue(patched.get("ok"), patched)
            shown = (root / "show.py").write_text("print('disk')\n", encoding="utf-8")
            self.assertIsNotNone(shown)
            ws.write("show.py", "print('overlay-penalty')\n")
            ran = dispatch(ws, "run_file", {"path": "train_grid.py"}, run_id="r", plan=[])
            self.assertTrue(ran.get("ok"), ran)
            self.assertIn("mean_return", ran.get("stdout") or "")
            from canonical_json import canonical_json
            from tools.coding_harness import terminal_from_tool

            term = terminal_from_tool("run_file", ran)
            packed = canonical_json(term)
            self.assertLess(len(packed), 1500)
            self.assertIn("mean_return", packed)
            self.assertTrue(term.get("terminal"))
            quiet = terminal_from_tool("run_tests", {"ok": True, "tests": {"passed": True, "skipped": True, "summary": "No test suite"}})
            self.assertIsNone(quiet)
            overlay = dispatch(ws, "run_file", {"path": "show.py"}, run_id="r", plan=[])
            self.assertTrue(overlay.get("ok"), overlay)
            self.assertIn("overlay-penalty", overlay.get("stdout") or "")
            self.assertNotIn("overlay-penalty", (root / "show.py").read_text(encoding="utf-8"))
            self.assertEqual(disk, (root / "envs" / "gridworld.py").read_text(encoding="utf-8"))
            shell = dispatch(ws, "run_file", {"path": "notes/lab.md"}, run_id="r", plan=[])
            self.assertFalse(shell.get("ok"))
            self.assertIn("Shell", shell.get("error") or "")
            escaped = dispatch(ws, "run_file", {"path": "../train_grid.py"}, run_id="r", plan=[])
            self.assertFalse(escaped.get("ok"))

    def test_coding_mode_runs_a_named_script_and_then_the_edit(self) -> None:
        from agents.coding_agent import run_coding_agent
        from tools.coding_harness import scripts_to_run

        self.assertEqual(scripts_to_run("run train_grid.py"), ["train_grid.py"])
        self.assertEqual(
            scripts_to_run("set step_penalty to -0.01 in envs/gridworld.py and run train_grid.py"),
            ["train_grid.py"],
        )
        self.assertEqual(scripts_to_run("train the agent"), [])
        self.assertEqual(scripts_to_run("fix train_grid.py"), ["train_grid.py"])
        self.assertEqual(scripts_to_run("fix envs/gridworld.py"), [])
        self.assertEqual(
            scripts_to_run("run this file", {"path": "train_grid.py", "kind": "text", "text": ""}),
            ["train_grid.py"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                reply, tool = run_coding_agent(
                    "run train_grid.py",
                    api_key="",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            self.assertEqual(tool.get("name"), "coding_harness")
            self.assertIn("mean_return", reply)
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                edited, _tool = run_coding_agent(
                    "set step_penalty to -0.01 in envs/gridworld.py and run train_grid.py",
                    api_key="",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            self.assertIn("step_penalty=-0.01", (root / "envs" / "gridworld.py").read_text(encoding="utf-8"))
            self.assertIn("mean_return", edited)
            self.assertNotIn("Skipped", edited)

    def test_selection_and_other_open_tabs_enter_the_turn(self) -> None:
        from tools.coding_harness import harness_context, seed_open_buffer
        from tools.overlay_workspace import OverlayWorkspace

        active = {
            "path": "envs/gridworld.py",
            "kind": "text",
            "dirty": True,
            "text": "step_penalty=-0.04\n",
            "selection": {"start_line": 8, "end_line": 8, "text": "step_penalty=-0.04"},
            "open_tabs": [
                {"path": "train_grid.py", "kind": "text", "dirty": True, "text": "print('draft-train')\n"},
                {"path": "../secret.py", "kind": "text", "dirty": True, "text": "nope"},
                {"path": "notes/lab.md", "kind": "text", "dirty": False},
            ],
        }
        context = harness_context("fix this", active)
        self.assertIn("Selection: lines 8-8", context)
        self.assertIn("train_grid.py", context)
        self.assertIn("print('draft-train')", context)
        self.assertNotIn("secret.py", context)
        self.assertIn("notes/lab.md", context)
        caret = harness_context(
            "what is this",
            {
                "path": "envs/gridworld.py",
                "kind": "text",
                "text": "x",
                "selection": {"start_line": 3, "end_line": 3, "text": "", "empty": True},
            },
        )
        self.assertIn("Cursor: line 3", caret)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "envs").mkdir()
            (root / "envs" / "gridworld.py").write_text("disk\n", encoding="utf-8")
            (root / "train_grid.py").write_text("disk-train\n", encoding="utf-8")
            ws = OverlayWorkspace(str(root))
            seed_open_buffer(ws, active)
            self.assertIn("step_penalty=-0.04", ws.raw_text("envs/gridworld.py"))
            self.assertIn("draft-train", ws.raw_text("train_grid.py"))
            self.assertEqual((root / "train_grid.py").read_text(encoding="utf-8"), "disk-train\n")

    def test_a_failed_script_is_patched_and_rerun_until_it_works(self) -> None:
        import shutil

        from agents.coding_agent import run_coding_agent
        from tools.coding_harness import failed_run_blocks_finish, iterate_script

        self.assertEqual(failed_run_blocks_finish("fix train_grid.py", {"ok": True}), "")
        self.assertIn("run_file", failed_run_blocks_finish("fix train_grid.py", {"ok": False, "stderr": "NameError"}))
        self.assertEqual(failed_run_blocks_finish("run train_grid.py", {"ok": False, "stderr": "NameError"}), "")

        def plant(root: Path) -> None:
            path = root / "train_grid.py"
            text = path.read_text(encoding="utf-8")
            self.assertIn("GridWorld()", text)
            path.write_text(text.replace("GridWorld()", "GridWrold()", 1), encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            plant(root)
            outcome = iterate_script(root, "train_grid.py")
            self.assertGreaterEqual(len(outcome["runs"]), 2)
            self.assertFalse(outcome["runs"][0].get("ok"))
            self.assertTrue(outcome["runs"][-1].get("ok"), outcome["runs"][-1])
            self.assertIn("mean_return", outcome["runs"][-1].get("stdout") or "")
            self.assertIn("GridWorld()", (root / "train_grid.py").read_text(encoding="utf-8"))
            self.assertNotIn("GridWrold", (root / "train_grid.py").read_text(encoding="utf-8"))
            self.assertTrue(outcome["repairs"])

        demo = Path(r"D:\rl-envs")
        source = demo / "train_grid.py"
        if not source.is_file():
            return
        original = source.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rl-envs"
            from tools.workspace_io import copy_tree

            copy_tree(demo, root, ignore_names=frozenset({"__pycache__"}))
            plant(root)
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                reply, tool = run_coding_agent(
                    "fix train_grid.py",
                    api_key="",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            self.assertIn("mean_return", reply)
            self.assertIn("GridWrold", reply)
            self.assertNotIn("GridWrold", (root / "train_grid.py").read_text(encoding="utf-8"))
            runs = tool.get("runs") or []
            self.assertGreaterEqual(len(runs), 2)
            self.assertFalse(runs[0].get("ok"))
            self.assertTrue(runs[-1].get("ok"))
            self.assertEqual(source.read_text(encoding="utf-8"), original)

    def test_a_type_error_is_patched_from_the_traceback_and_rerun(self) -> None:
        import json
        import shutil

        from agents.coding_agent import run_coding_agent

        demo = Path(r"D:\rl-envs")
        source = demo / "envs" / "gridworld.py"
        trainer = demo / "train_grid.py"
        if not source.is_file() or not trainer.is_file():
            self.skipTest("D:\\rl-envs is not on this machine")
        original_env = source.read_text(encoding="utf-8")
        original_train = trainer.read_text(encoding="utf-8")
        actions: list[str] = []

        def on_step(step, thought, action, description, result, done, screenshot_base64=None):
            actions.append(str(action or ""))

        def fake_llm(api_key, provider, system, messages, **_kwargs):
            if "strict code critic" in (system or ""):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            blob = "\n".join(str(item.get("content") or "") for item in messages)
            if (
                "Tool result for run_file" in blob
                and "TypeError" in blob
                and "step_penalty +" in blob
                and "Tool result for apply_patch" not in blob
            ):
                return json.dumps(
                    {
                        "tool": "apply_patch",
                        "args": {
                            "path": "envs/gridworld.py",
                            "old": 'self.step_penalty + ""',
                            "new": "self.step_penalty",
                        },
                    }
                )
            if "call run_tests" in blob and "Tool result for run_tests" not in blob:
                return json.dumps({"tool": "run_tests", "args": {}})
            if "Tool result for apply_patch" in blob and "mean_return" not in blob:
                return json.dumps({"tool": "run_file", "args": {"path": "train_grid.py"}})
            if "mean_return" in blob or "Tool result for run_tests" in blob:
                return json.dumps({"tool": "finish", "args": {"summary": "train_grid.py prints mean_return"}})
            return json.dumps({"tool": "run_file", "args": {"path": "train_grid.py"}})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rl-envs"
            from tools.workspace_io import copy_tree

            copy_tree(demo, root, ignore_names=frozenset({"__pycache__"}))
            env = root / "envs" / "gridworld.py"
            broken = env.read_text(encoding="utf-8").replace(
                "reward = 1.0 if done else self.step_penalty",
                'reward = 1.0 if done else self.step_penalty + ""',
                1,
            )
            self.assertIn('step_penalty + ""', broken)
            env.write_text(broken, encoding="utf-8")
            with patch("agents.execution_policy.get_run_mode", return_value="ask"), patch(
                "agents.swe_loop._llm_json", side_effect=fake_llm
            ), patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}):
                reply, _tool = run_coding_agent(
                    "fix train_grid.py and envs/gridworld.py",
                    on_step=on_step,
                    api_key="test-key",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            fixed = env.read_text(encoding="utf-8")
            self.assertNotIn('step_penalty + ""', fixed)
            self.assertIn("reward = 1.0 if done else self.step_penalty", fixed)
            self.assertIn("run_file", actions)
            self.assertIn("apply_patch", actions)
            self.assertLess(actions.index("run_file"), actions.index("apply_patch"))
            self.assertIn("mean_return", reply)
            self.assertEqual(source.read_text(encoding="utf-8"), original_env)
            self.assertEqual(trainer.read_text(encoding="utf-8"), original_train)

    def test_a_syntax_diagnostic_is_read_and_patched_before_the_rerun(self) -> None:
        import json
        import shutil

        from agents.coding_agent import run_coding_agent
        from tools.coding_harness import diagnostics_block_finish

        self.assertEqual(diagnostics_block_finish({"ok": True, "errors": []}, {"ok": True, "diagnostics": []}), "")
        self.assertIn(
            "expected ':'",
            diagnostics_block_finish(
                {"ok": False, "errors": [{"path": "envs/gridworld.py", "error": "SyntaxError: expected ':'"}]},
                None,
            ),
        )

        demo = Path(r"D:\rl-envs")
        source = demo / "envs" / "gridworld.py"
        trainer = demo / "train_grid.py"
        if not source.is_file() or not trainer.is_file():
            self.skipTest("D:\\rl-envs is not on this machine")
        original_env = source.read_text(encoding="utf-8")
        original_train = trainer.read_text(encoding="utf-8")
        actions: list[str] = []

        def on_step(step, thought, action, description, result, done, screenshot_base64=None):
            actions.append(str(action or ""))

        def fake_llm(api_key, provider, system, messages, **_kwargs):
            if "strict code critic" in (system or ""):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            blob = "\n".join(str(item.get("content") or "") for item in messages).replace("\\n", "\n")
            saw_diag = "Tool result for run_file" in blob and "SyntaxError" in blob and "expected ':'" in blob
            if saw_diag and "Tool result for apply_patch" not in blob:
                for line in blob.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("def ") and stripped.endswith(")") and "step" in stripped:
                        return json.dumps(
                            {
                                "tool": "apply_patch",
                                "args": {
                                    "path": "envs/gridworld.py",
                                    "old": stripped,
                                    "new": stripped + ":",
                                },
                            }
                        )
            if "call run_tests" in blob and "Tool result for run_tests" not in blob:
                return json.dumps({"tool": "run_tests", "args": {}})
            if "diagnostics are still failing" in blob and "SyntaxError" in blob:
                for line in blob.splitlines():
                    stripped = line.strip().strip('"')
                    if stripped.startswith("def ") and not stripped.endswith(":"):
                        return json.dumps(
                            {
                                "tool": "apply_patch",
                                "args": {
                                    "path": "envs/gridworld.py",
                                    "old": stripped,
                                    "new": stripped + ":",
                                },
                            }
                        )
            if "Tool result for apply_patch" in blob and "mean_return" not in blob:
                return json.dumps({"tool": "run_file", "args": {"path": "train_grid.py"}})
            if "mean_return" in blob or "Tool result for run_tests" in blob:
                return json.dumps({"tool": "finish", "args": {"summary": "train_grid.py prints mean_return"}})
            return json.dumps({"tool": "run_file", "args": {"path": "train_grid.py"}})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rl-envs"
            from tools.workspace_io import copy_tree

            copy_tree(demo, root, ignore_names=frozenset({"__pycache__"}))
            env = root / "envs" / "gridworld.py"
            broken = env.read_text(encoding="utf-8").replace("def step(self, action):", "def step(self, action)", 1)
            self.assertIn("def step(self, action)\n", broken)
            self.assertNotIn("def step(self, action):", broken)
            env.write_text(broken, encoding="utf-8")
            with patch("agents.execution_policy.get_run_mode", return_value="ask"), patch(
                "agents.swe_loop._llm_json", side_effect=fake_llm
            ), patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}):
                reply, _tool = run_coding_agent(
                    "fix train_grid.py and envs/gridworld.py",
                    on_step=on_step,
                    api_key="test-key",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            fixed = env.read_text(encoding="utf-8")
            self.assertIn("def step(self, action):", fixed)
            self.assertIn("run_file", actions)
            self.assertIn("apply_patch", actions)
            self.assertLess(actions.index("run_file"), actions.index("apply_patch"))
            self.assertIn("mean_return", reply)
            self.assertEqual(source.read_text(encoding="utf-8"), original_env)
            self.assertEqual(trainer.read_text(encoding="utf-8"), original_train)

    def test_a_symbol_is_found_by_search_when_no_file_is_named(self) -> None:
        import shutil

        from agents.coding_agent import run_coding_agent

        def check(root: Path) -> None:
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                reply, tool = run_coding_agent(
                    "set step_penalty to -0.01",
                    api_key="",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            text = (root / "envs" / "gridworld.py").read_text(encoding="utf-8")
            self.assertIn("step_penalty=-0.01", text)
            self.assertIn("envs/gridworld.py", reply)
            self.assertIn("grep", reply)
            self.assertEqual(tool.get("name"), "coding_harness")
            readme = root / "README.md"
            if readme.is_file() and "step_penalty" in readme.read_text(encoding="utf-8"):
                self.assertIn("-0.04", readme.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _assets(root)
            check(root)

        demo = Path(r"D:\rl-envs")
        source = demo / "envs" / "gridworld.py"
        if not source.is_file():
            return
        original = source.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rl-envs"
            from tools.workspace_io import copy_tree

            copy_tree(demo, root, ignore_names=frozenset({"__pycache__"}))
            check(root)
            self.assertEqual(source.read_text(encoding="utf-8"), original)

    def test_a_repo_without_a_test_suite_is_not_a_failed_run(self) -> None:
        from tools.diagnostics import run_python_tests
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "envs").mkdir()
            (root / "envs" / "gridworld.py").write_text("step_penalty = -0.04\n", encoding="utf-8")
            with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                result = run_python_tests(OverlayWorkspace(str(root)))
            self.assertTrue(result.get("passed"), result)
            self.assertTrue(result.get("skipped"))
            self.assertIn("No test suite", result.get("summary") or "")

    def test_repo_tests_use_the_project_venv(self) -> None:
        from tools.diagnostics import run_python_tests
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_ok.py").write_text("import pytest\n\ndef test_ok():\n    assert True\n", encoding="utf-8")
            scripts = root / ".venv" / "Scripts"
            scripts.mkdir(parents=True)
            (scripts / "python.exe").write_bytes(b"")
            seen: dict[str, object] = {}

            def fake_run(dest, cmd, limit, env=None):
                seen["cmd"] = cmd
                seen["env"] = env or {}
                seen["dest"] = str(dest)
                return {"ok": True, "passed": True, "summary": "ok"}

            with (
                patch("tools.diagnostics._run_command", side_effect=fake_run),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                result = run_python_tests(OverlayWorkspace(str(root)))
            self.assertTrue(result.get("passed"), result)
            # Windows CI may mix short (RUNNER~1) and long TEMP forms.
            self.assertTrue(
                Path(seen["cmd"][0]).resolve() == (scripts / "python.exe").resolve(),
                (seen["cmd"][0], scripts / "python.exe"),
            )
            dest = Path(str(seen["dest"])).resolve()
            py_path = str(seen["env"].get("PYTHONPATH") or "")
            self.assertTrue(
                any(Path(part).resolve() == dest for part in py_path.split(os.pathsep) if part),
                (dest, py_path),
            )

    def test_a_second_tool_call_is_kept_and_the_run_is_quoted(self) -> None:
        from agents.swe_loop import _parse_tool_call, run_swe_loop

        raw = (
            '{"tool": "set_status", "args": {"title": "Fix"}}'
            '{"tool": "run_file", "args": {"path": "show.py"}}'
        )
        self.assertEqual(_parse_tool_call(raw)["tool"], "set_status")
        braced = '{"tool": "apply_patch", "args": {"old": "a { b }", "new": "c"}}'
        self.assertEqual(_parse_tool_call(braced)["args"]["old"], "a { b }")
        calls = iter(
            [
                raw,
                '{"tool": "run_file", "args": {"path": "show.py"}}',
                '{"tool": "read_file", "args": {"path": "show.py"}}',
            ]
        )

        def fake_llm(*_a, **_k):
            return next(calls)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "show.py").write_text('print("hello-from-run")\n', encoding="utf-8")
            with (
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                reply, _tool = run_swe_loop(
                    "run show.py",
                    str(root),
                    api_key="test-key",
                    max_steps=3,
                    apply_writes=False,
                )
        self.assertIn("hello-from-run", reply)
        self.assertIn("**Run:**", reply)

    def test_later_tools_in_one_reply_run_before_the_next_model_turn(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import run_swe_loop

        raw = (
            '{"tool": "grep", "args": {"pattern": "value", "path": "pkg.py"}}'
            '{"tool": "apply_patch", "args": {"path": "pkg.py", "old": "value = 1\\n", "new": "value = 2\\n"}}'
        )
        seen: list[str] = []

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            seen.append("model")
            if len(seen) == 1:
                return raw
            return '{"tool": "finish", "args": {"summary": "value is 2"}}'

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                reply, _tool = run_swe_loop(
                    "set value to 2 in pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=2,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n")
        self.assertEqual(seen[0], "model")
        self.assertIn("pkg.py", reply)

    def test_different_searches_of_one_file_are_not_a_stall(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import run_swe_loop

        greps = "".join(
            '{"tool": "grep", "args": {"path": "pkg.py", "pattern": "p' + str(i) + '"}}'
            for i in range(5)
        )
        patch_call = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1\\n", "new": "value = 2\\n"}}'
        )
        replies = iter([greps, patch_call])

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            return next(replies)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                reply, _tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=2,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n", reply)

    def test_search_stops_after_the_source_has_been_read(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import run_swe_loop

        read = '{"tool": "read_file", "args": {"path": "pkg.py"}}'
        patch_call = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1\\n", "new": "value = 2\\n"}}'
        )

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            blob = str(messages[-1].get("content") if messages else "")
            if "apply_patch now" in blob:
                return patch_call
            return read

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                reply, _tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=12,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n", reply)

    def test_a_docstring_edit_does_not_reopen_search(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import run_swe_loop

        read = '{"tool": "read_file", "args": {"path": "pkg.py"}}'
        touch = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1\\n", "new": "value = 1  # touched\\n"}}'
        )
        fix = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1  # touched\\n", "new": "value = 2\\n"}}'
        )
        sent = {"n": 0}

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            blob = str(messages[-1].get("content") if messages else "")
            if "apply_patch now" in blob:
                return fix
            sent["n"] += 1
            if sent["n"] == 1:
                return read
            if sent["n"] == 2:
                return touch
            return read

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                reply, _tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=12,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n", reply)

    def test_preexisting_lsp_errors_are_not_blamed_on_the_edit(self) -> None:
        from agents.swe_loop import _edit_lines, _lsp_after_edit
        from tools.overlay_workspace import OverlayWorkspace

        before = "def generate():\n    return {'b': 1, 'a': 2}\n"
        after = before + "def _sort_json_schema(value):\n    return value\n"
        self.assertEqual(_edit_lines(before, after), {3, 4})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text(before, encoding="utf-8")
            ws = OverlayWorkspace(str(root))
            ws.write("pkg.py", after)
            lsp = {
                "ok": False,
                "diagnostics": [
                    {"path": "pkg.py", "line": 1, "severity": "error", "message": "old"},
                    {"path": "pkg.py", "line": 3, "severity": "error", "message": "new"},
                ],
            }
            with patch("agents.swe_loop.lsp_check_python", return_value=lsp):
                filtered = _lsp_after_edit(ws)
        self.assertFalse(filtered.get("ok"))
        self.assertEqual([row["message"] for row in filtered["diagnostics"]], ["new"])

    def test_a_suite_that_fails_to_import_does_not_drop_the_patch(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import _collection_errors_only, run_swe_loop

        self.assertTrue(
            _collection_errors_only(
                {
                    "passed": False,
                    "summary": "ERROR tests/test_main.py - DeprecationWarning: FieldValidationInfo is deprecated",
                }
            )
        )
        self.assertFalse(
            _collection_errors_only({"passed": False, "summary": "FAILED tests/test_main.py - AssertionError"})
        )
        patch_call = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1\\n", "new": "value = 2\\n"}}'
        )

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 0.2, "passed": false, "issues": ["automated tests failed"], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            blob = str(messages[-1].get("content") if messages else "")
            if "value = 2" in blob or "Tool result for apply_patch" in blob:
                return '{"tool": "finish", "args": {"summary": "updated value"}}'
            return patch_call

        suite = {
            "passed": False,
            "ok": False,
            "summary": "ERROR tests/test_main.py - DeprecationWarning: FieldValidationInfo is deprecated",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.swe_loop.run_python_tests", return_value=suite),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True, "diagnostics": []}),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                _reply, _tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=4,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n")

    def test_a_rejected_finish_gets_another_pass_to_wire_the_call(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import run_swe_loop
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            empty = dispatch(
                OverlayWorkspace(str(root)),
                "write_file",
                {"path": "pkg.py", "content": "   ", "reason": "blank"},
                run_id="t",
                plan=[],
            )
            self.assertFalse(empty.get("ok"))
        first = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1\\n", "new": "value = 3\\n"}}'
        )
        wired = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 3\\n", "new": "value = 2\\n"}}'
        )

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 0.2, "passed": false, "issues": ["helper is not called"], "retry_instructions": "call it"}'
            messages = args[3] if len(args) > 3 else []
            blob = str(messages[-1].get("content") if messages else "")
            if "Critic rejected" in blob:
                return wired
            return first

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}),
                patch("agents.swe_loop.lsp_check_python", return_value={"ok": True, "diagnostics": []}),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                _reply, _tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=1,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n")

    def test_a_failed_patch_is_reread_before_it_is_retried(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import run_swe_loop

        bad = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "missing\\n", "new": "value = 2\\n"}}'
        )
        read = '{"tool": "read_file", "args": {"path": "pkg.py"}}'
        good = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1\\n", "new": "value = 2\\n"}}'
        )

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            blob = str(messages[-1].get("content") if messages else "")
            if (
                "read_file the file" in blob
                or "read_file that path" in blob
                or "copy a unique block" in blob
            ):
                return read
            if "value = 1" in blob and "not found" not in blob:
                return good
            return bad

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                reply, _tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=8,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n", reply)

    def test_a_failed_patch_can_reread_while_search_is_locked(self) -> None:
        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import run_swe_loop

        read = '{"tool": "read_file", "args": {"path": "pkg.py"}}'
        bad = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "missing\\n", "new": "value = 2\\n"}}'
        )
        good = (
            '{"tool": "apply_patch", "args": {"path": "pkg.py", '
            '"old": "value = 1\\n", "new": "value = 2\\n"}}'
        )
        phase = {"name": "search", "n": 0}

        def fake_llm(*args, **_k):
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            messages = args[3] if len(args) > 3 else []
            blob = str(messages[-1].get("content") if messages else "")
            if phase["name"] == "search":
                phase["n"] += 1
                if phase["n"] < 4:
                    return read
                phase["name"] = "bad"
                return bad
            if "read_file the file" in blob or "copy a unique block" in blob:
                phase["name"] = "reread"
                return read
            if phase["name"] == "reread" and "value = 1" in blob:
                return good
            return bad

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with (
                harness_write_scope(True),
                patch("agents.swe_loop._llm_json", side_effect=fake_llm),
                patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}),
            ):
                reply, _tool = run_swe_loop(
                    "update pkg.py",
                    str(root),
                    api_key="test-key",
                    max_steps=12,
                    apply_writes=True,
                )
            self.assertEqual((root / "pkg.py").read_text(encoding="utf-8"), "value = 2\n", reply)


if __name__ == "__main__":
    unittest.main()
