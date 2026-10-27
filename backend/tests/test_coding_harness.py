"""Coding mode edits the open file and named PDF, Word, markdown, and PNG files."""
from __future__ import annotations

import io
import math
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
            shutil.copytree(demo, root, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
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

    def test_a_repo_without_a_test_suite_is_not_a_failed_run(self) -> None:
        from tools.diagnostics import run_python_tests
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "envs").mkdir()
            (root / "envs" / "gridworld.py").write_text("step_penalty = -0.04\n", encoding="utf-8")
            result = run_python_tests(OverlayWorkspace(str(root)))
            self.assertTrue(result.get("passed"), result)
            self.assertTrue(result.get("skipped"))
            self.assertIn("No test suite", result.get("summary") or "")


if __name__ == "__main__":
    unittest.main()
