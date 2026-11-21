"""Office file checker, skill discovery, and sandbox imports. No model calls."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _path_without_soffice() -> str:
    kept = []
    for part in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(part)
        if (folder / "soffice.com").is_file() or (folder / "soffice.exe").is_file() or (folder / "soffice").is_file():
            continue
        kept.append(part)
    return os.pathsep.join(kept)


@contextmanager
def _missing_soffice():
    """Hide PATH hits and the usual install locations."""
    with patch.dict(os.environ, {"PATH": _path_without_soffice()}), patch(
        "tools.office_check._SOFFICE_INSTALL_PATHS", ()
    ):
        yield


def _paragraph_docx(path: Path, text: str) -> None:
    from docx import Document

    doc = Document()
    if text:
        doc.add_paragraph(text)
    doc.save(str(path))


def _title_pptx(path: Path, text: str) -> None:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    if slide.shapes.title is not None:
        slide.shapes.title.text = text
    else:
        from pptx.util import Inches

        box = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(9), Inches(1.2))
        box.text_frame.text = text
    prs.save(str(path))


def _empty_deck(path: Path) -> None:
    from pptx import Presentation

    prs = Presentation()
    listing = prs.slides._sldIdLst
    for child in list(listing):
        listing.remove(child)
    prs.save(str(path))


def _sheet(path: Path, *, formula: bool) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    if formula:
        ws["A1"] = 2
        ws["A2"] = 3
        ws["A3"] = "=A1+A2"
    else:
        ws["A1"] = "Quarterly plan"
    wb.save(str(path))


class OfficeCheckTests(unittest.TestCase):
    def test_accepts_real_files(self):
        from tools.office_check import check_office_file, soffice_executable

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pptx = root / "deck.pptx"
            docx = root / "brief.docx"
            xlsx = root / "model.xlsx"
            _title_pptx(pptx, "Quarterly plan")
            _paragraph_docx(docx, "Quarterly plan")
            _sheet(xlsx, formula=False)
            with _missing_soffice():
                self.assertIsNone(soffice_executable())
                for path in (pptx, docx, xlsx):
                    report = check_office_file(path, expected=["Quarterly plan"])
                    self.assertTrue(report["ok"], report)
                    self.assertEqual(report["render"], "skipped", report)
                    self.assertNotEqual(report["render"], "passed")
                    if path.suffix == ".xlsx":
                        self.assertEqual(report["recalc"], "skipped")
                        self.assertIn("page render", report["render_reason"])
                    else:
                        self.assertIn("soffice", report["render_reason"].lower())

    def test_a_large_zip_member_is_not_read_for_crc(self):
        from tools import office_check

        opened: list[str] = []
        real_open = zipfile.ZipFile.open

        def wrapped(self, name, *args, **kwargs):
            opened.append(str(getattr(name, "filename", name)))
            return real_open(self, name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "pack.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("big.bin", b"A" * 300 + b"SECRET-TAIL")
                archive.writestr("small.txt", b"KEEP")
            with zipfile.ZipFile(path) as archive, patch.object(office_check, "_ZIP_MEMBER_MAX", 100), patch.object(
                zipfile.ZipFile, "open", wrapped
            ):
                bad = office_check._crc_small_members(archive)
        self.assertIsNone(bad)
        self.assertTrue(any(name.endswith("small.txt") for name in opened), opened)
        self.assertFalse(any(name.endswith("big.bin") for name in opened), opened)

    def test_text_extract_stops_before_the_tail(self):
        from openpyxl import Workbook

        from tools import office_check

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sheet.xlsx"
            book = Workbook()
            sheet = book.active
            sheet["A1"] = "KEEP"
            for row in range(2, 40):
                sheet.cell(row, 1, "x" * 40)
            sheet.cell(40, 1, "SECRET-TAIL")
            book.save(path)
            with patch.object(office_check, "_TEXT_CAP", 30):
                text, slides = office_check._extract_text(path, "xlsx")
        self.assertIn("KEEP", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertLessEqual(len(text), 30)
        self.assertIsNone(slides)

    def test_soffice_output_is_discarded(self):
        import subprocess

        from tools.office_check import _soffice_output

        seen: dict[str, object] = {}

        def run_hidden(*args, **kwargs):
            seen.update(kwargs)
            return subprocess.CompletedProcess(args, 0)

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "brief.docx"
            src.write_bytes(b"not a real document")
            with patch("tools.office_check.soffice_executable", return_value="soffice"), patch(
                "tools.win_subprocess.run_hidden", run_hidden
            ):
                with _soffice_output(src, "pdf") as produced:
                    self.assertIsNone(produced)
        self.assertIs(seen.get("stdout"), subprocess.DEVNULL)
        self.assertIs(seen.get("stderr"), subprocess.DEVNULL)
        self.assertNotIn("capture_output", seen)

    def test_rejects_corrupt_empty_and_placeholders(self):
        from tools.office_check import check_office_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            corrupt = root / "bad.docx"
            corrupt.write_bytes(b"this is not a zip")
            report = check_office_file(corrupt)
            self.assertFalse(report["ok"])
            self.assertTrue(any("zip" in err.lower() or "corrupt" in err.lower() for err in report["errors"]))

            empty_zip = root / "parts.pptx"
            with zipfile.ZipFile(empty_zip, "w") as archive:
                archive.writestr("hello.txt", "hi")
            report = check_office_file(empty_zip)
            self.assertFalse(report["ok"])
            self.assertTrue(any("presentation.xml" in err or "slide" in err for err in report["errors"]))

            deck = root / "empty.pptx"
            _empty_deck(deck)
            report = check_office_file(deck)
            self.assertFalse(report["ok"])
            self.assertTrue(any("slide" in err for err in report["errors"]), report)

            doc = root / "empty.docx"
            _paragraph_docx(doc, "")
            report = check_office_file(doc)
            self.assertFalse(report["ok"])
            self.assertTrue(any("empty document" in err for err in report["errors"]), report)

            sheet = root / "empty.xlsx"
            from openpyxl import Workbook

            Workbook().save(str(sheet))
            report = check_office_file(sheet, require_content=True)
            self.assertFalse(report["ok"])
            self.assertTrue(any("empty used range" in err for err in report["errors"]), report)
            blank_ok = check_office_file(sheet, require_content=False)
            self.assertTrue(blank_ok["ok"], blank_ok)

            for phrase in ("TODO later", "Lorem ipsum dolor", "See [insert name]"):
                marked = root / "marked.docx"
                _paragraph_docx(marked, phrase)
                report = check_office_file(marked, expected=[phrase])
                self.assertFalse(report["ok"], phrase)
                self.assertTrue(any("placeholder" in err for err in report["errors"]), report)

    def test_formula_fails_closed_without_soffice_and_plain_sheet_passes(self):
        from tools.office_check import check_office_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            formula = root / "formula.xlsx"
            plain = root / "plain.xlsx"
            _sheet(formula, formula=True)
            _sheet(plain, formula=False)
            with _missing_soffice():
                bad = check_office_file(formula, expected=["=A1+A2"])
                self.assertFalse(bad["ok"], bad)
                self.assertEqual(bad["recalc"], "failed")
                self.assertTrue(any("soffice" in err.lower() for err in bad["errors"]), bad)
                good = check_office_file(plain, expected=["Quarterly plan"])
                self.assertTrue(good["ok"], good)
                self.assertEqual(good["recalc"], "skipped")
                self.assertEqual(good["render"], "skipped")

    def test_a_dangerous_formula_is_refused(self):
        from openpyxl import Workbook

        from tools.office_check import check_office_file

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "evil.xlsx"
            wb = Workbook()
            ws = wb.active
            ws["A1"] = '=WEBSERVICE("http://127.0.0.1/secret")'
            wb.save(str(path))
            report = check_office_file(path, require_content=False)
        self.assertFalse(report.get("ok"), report)
        self.assertTrue(
            any("dangerous" in str(err).lower() or "webservice" in str(err).lower() for err in report.get("errors") or []),
            report,
        )

    def test_formula_recalc_and_render_when_soffice_is_installed(self):
        from tools.office_check import check_office_file, soffice_executable

        # PATH is cleared of soffice. The checker has to find the install itself.
        with patch.dict(os.environ, {"PATH": _path_without_soffice()}):
            resolved = soffice_executable()
            if not resolved:
                self.skipTest("soffice is not installed")
            known = (
                Path(r"C:\Program Files\LibreOffice\program\soffice.com"),
                Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.com"),
            )
            self.assertIn(Path(resolved), known)
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                formula = root / "formula.xlsx"
                _sheet(formula, formula=True)
                report = check_office_file(formula)
                self.assertTrue(report["ok"], report)
                self.assertEqual(report["recalc"], "passed", report)
                found = [value for key, value in report["cached_values"].items() if str(key).endswith("A3")]
                self.assertTrue(found, report["cached_values"])
                self.assertEqual(float(found[0]), 5.0)

                deck = root / "deck.pptx"
                brief = root / "brief.docx"
                _title_pptx(deck, "Quarterly plan")
                _paragraph_docx(brief, "Quarterly plan")
                for path, kind in ((deck, "pptx"), (brief, "docx")):
                    rendered = check_office_file(path, expected=["Quarterly plan"])
                    self.assertTrue(rendered["ok"], rendered)
                    self.assertEqual(rendered["render"], "passed", rendered)
                    self.assertGreaterEqual(rendered["pdf_pages"], 1)
                    if kind == "pptx":
                        self.assertEqual(rendered["pdf_pages"], rendered["slides"])


class OfficeSizeTests(unittest.TestCase):
    def test_a_huge_office_file_is_not_read(self):
        from tools.office_check import check_overlay_file
        from tools.overlay_workspace import OverlayWorkspace

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "notes.docx" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "notes.docx"
            path.write_bytes(b"KEEP" + (b"A" * 80) + b"SECRET-TAIL")
            before = path.read_bytes()
            workspace = OverlayWorkspace(str(root))
            with patch("tools.office_check._MAX_BYTES", 40), patch.object(Path, "open", wrapped):
                report = check_overlay_file(workspace, "notes.docx")
            after = path.read_bytes()
        self.assertFalse(report["ok"])
        self.assertIn("office file is", report["errors"][0])
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", str(report))

    def test_a_huge_office_file_is_not_copied_out(self):
        from tools.office_check import harvest_office_files

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "notes.docx" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "sandbox"
            dest = root / "out"
            src.mkdir()
            path = src / "notes.docx"
            path.write_bytes(b"KEEP" + (b"A" * 80) + b"SECRET-TAIL")
            before = path.read_bytes()
            with patch("tools.office_check._MAX_BYTES", 40), patch.object(Path, "open", wrapped):
                reports = harvest_office_files(src, dest)
            after = path.read_bytes()
            copied = (dest / "notes.docx").exists()
        self.assertEqual(reports, [])
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertFalse(copied)
        self.assertNotIn("SECRET-TAIL", str(reports))

    def test_a_huge_sandbox_office_file_is_not_copied(self):
        from agents.swe_tools import dispatch

        reads: list[str] = []
        real_open = Path.open
        saved: dict[str, bytes] = {}

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "notes.docx" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        class Workspace:
            root = "."

            def write_bytes(self, name, data):
                saved[name] = data
                return {"ok": True, "path": name}

        def fake_run(language, code, timeout_sec=20.0, office_dest=None, **_kwargs):
            folder = Path(office_dest)
            (folder / "notes.docx").write_bytes(b"KEEP" + (b"A" * 80) + b"SECRET-TAIL")
            (folder / "small.txt").write_bytes(b"KEEP")
            return {"ok": True, "office_checks": [{"name": "small.txt", "ok": True}]}

        with (
            patch("tools.code_exec.run_sandboxed_code", fake_run),
            patch("tools.office_check._MAX_BYTES", 40),
            patch.object(Path, "open", wrapped),
        ):
            result = dispatch(
                Workspace(),
                "run_python",
                {"code": "print(1)"},
                run_id="r",
                plan=[],
                skip_hook_ask=True,
            )
        self.assertEqual(saved, {"small.txt": b"KEEP"})
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(result) + str(saved))

    def test_a_huge_passed_office_file_is_not_copied(self):
        from tools.office_check import keep_passing_office_files

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "notes.docx" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "sandbox"
            dest = root / "workspace"
            src.mkdir()
            dest.mkdir()
            path = src / "notes.docx"
            path.write_bytes(b"KEEP")
            report = [{"ok": True, "name": "notes.docx"}]
            with (
                patch("agents.execution_policy.deny_if_blocked", return_value=None),
                patch("agents.execution_policy.force_hitl", return_value=False),
            ):
                copied = keep_passing_office_files(src, str(dest), report)
                self.assertEqual((dest / "notes.docx").read_bytes(), b"KEEP")
                (dest / "notes.docx").unlink()
                path.write_bytes(b"KEEP" + (b"A" * 80) + b"SECRET-TAIL")
                before = path.read_bytes()
                with patch("tools.office_check._MAX_BYTES", 40), patch.object(Path, "open", wrapped):
                    skipped = keep_passing_office_files(src, str(dest), report)
                after = path.read_bytes()
                copied_again = (dest / "notes.docx").exists()
        self.assertEqual(copied["saved"], ["notes.docx"])
        self.assertEqual(skipped["saved"], [])
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertFalse(copied_again)
        self.assertNotIn("SECRET-TAIL", str(skipped))

    def test_raster_stops_before_later_pages(self):
        from tools.office_check import _rasterize_pdf

        class Pix:
            width = 2
            height = 2

        class Page:
            def __init__(self) -> None:
                self.reads = 0

            def get_pixmap(self, matrix=None, alpha=False):
                self.reads += 1
                return Pix()

        class Document:
            def __init__(self) -> None:
                self.page_count = 3
                self.pages = [Page(), Page(), Page()]

            def __getitem__(self, index: int) -> Page:
                return self.pages[index]

            def close(self) -> None:
                return None

        class Matrix:
            def __init__(self, x: float, y: float) -> None:
                return None

        document = Document()
        with (
            patch("pymupdf.open", return_value=document),
            patch("pymupdf.Matrix", Matrix),
            patch("tools.office_check._RASTER_PAGE_MAX", 1),
        ):
            count = _rasterize_pdf(Path("deck.pdf"))
        self.assertEqual(count, 3)
        self.assertEqual(document.pages[0].reads, 1)
        self.assertEqual(document.pages[1].reads, 0)
        self.assertEqual(document.pages[2].reads, 0)


class OfficeSkillTests(unittest.TestCase):
    def test_discover_office_files(self):
        from tools.skills import discover_skills, select_skills

        skills = discover_skills(str(REPO))
        names = {item["name"] for item in skills}
        self.assertIn("office-files", names)
        for message in ("make a pptx deck", "write a docx letter", "build an xlsx model"):
            matched = select_skills(skills, message)
            self.assertTrue(any(item["name"] == "office-files" for item in matched), message)


class OfficeSandboxTests(unittest.TestCase):
    def test_sandbox_can_build_office_files_and_still_blocks_os(self):
        from tools.python_sandbox import run_sandboxed_python

        code = (
            "from docx import Document\n"
            "from pptx import Presentation\n"
            "from openpyxl import Workbook\n"
            "d = Document()\n"
            "d.add_paragraph('Quarterly plan')\n"
            "d.save('brief.docx')\n"
            "p = Presentation()\n"
            "slide = p.slides.add_slide(p.slide_layouts[0])\n"
            "slide.shapes.title.text = 'Quarterly plan'\n"
            "p.save('deck.pptx')\n"
            "wb = Workbook()\n"
            "wb.active['A1'] = 'Quarterly plan'\n"
            "wb.save('model.xlsx')\n"
            "print('saved')\n"
        )
        with _missing_soffice():
            result = run_sandboxed_python(code, timeout_sec=45)
        self.assertTrue(result.get("ok"), result)
        checks = result.get("office_checks") or []
        self.assertEqual(len(checks), 3, checks)
        self.assertTrue(all(item.get("ok") for item in checks), checks)
        for name in ("os", "subprocess", "socket", "fitz"):
            blocked = run_sandboxed_python(f"import {name}\nprint('no')\n", timeout_sec=20)
            self.assertFalse(blocked.get("ok"), blocked)
            self.assertIn("not allowed", (blocked.get("error") or "").lower())

    def test_an_office_save_cannot_leave_the_scratch_directory(self):
        from tools.python_sandbox import run_sandboxed_python

        with tempfile.TemporaryDirectory() as td:
            outside = Path(td) / "outside.docx"
            code = (
                "from docx import Document\n"
                "d = Document()\n"
                "d.add_paragraph('secret')\n"
                f"d.save({str(outside)!r})\n"
                "print('saved')\n"
            )
            result = run_sandboxed_python(code, timeout_sec=45)
            self.assertFalse(outside.exists())
            self.assertFalse(result.get("ok"), result)

    def test_write_and_finish_hook(self):
        from agents.swe_tools import dispatch
        from tools.office_check import office_finish_block
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            ws = OverlayWorkspace(td)
            bad = dispatch(ws, "write_file", {"path": "bad.docx", "content": "not-a-zip"}, run_id="t", plan=[])
            self.assertFalse(bad.get("ok"), bad)
            self.assertFalse(bad["office_check"]["ok"])
            self.assertIsNotNone(office_finish_block(ws))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good = root / "brief.docx"
            _paragraph_docx(good, "Quarterly plan")
            ws = OverlayWorkspace(td)
            # The source file is inside the workspace; write the bytes under another name.
            ws.write_bytes("kept.docx", good.read_bytes())
            with _missing_soffice():
                self.assertIsNone(office_finish_block(ws))

    def test_an_absolute_office_write_is_checked(self):
        from agents.swe_tools import dispatch
        from tools.folder_grants import add_grant
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            granted = root / "extra"
            granted.mkdir()
            target = granted / "bad.docx"
            box = {"grants": []}

            def get():
                return list(box["grants"])

            def set_(grants):
                box["grants"] = list(grants)

            with (
                patch("config.get_folder_grants", get),
                patch("config.set_folder_grants", set_),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch("config.get_workspace_root", return_value=str(root / "project")),
            ):
                (root / "project").mkdir()
                added = add_grant(str(granted), "read_write")
                self.assertTrue(added.get("ok"), added)
                bad = dispatch(
                    OverlayWorkspace(str(root / "project")),
                    "write_file",
                    {"path": str(target), "content": "not-a-zip"},
                    run_id="t",
                    plan=[],
                )
            self.assertFalse(bad.get("ok"), bad)
            self.assertFalse((bad.get("office_check") or {}).get("ok", True))

    def test_soffice_does_not_start_when_the_run_is_stopped(self):
        from tools.office_check import _soffice_output

        with (
            patch("tools.office_check.soffice_executable", return_value="soffice"),
            patch("agents.run_control.current_run_id", return_value="office-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("tools.win_subprocess.run_hidden", side_effect=AssertionError("soffice started after stop")),
        ):
            with _soffice_output(Path("brief.docx"), "pdf") as produced:
                self.assertIsNone(produced)

    def test_a_failed_office_check_does_not_mark_the_sandbox_done(self):
        from agents.coding_agent import run_coding_agent

        steps: list[tuple] = []

        def on_step(*args, **kwargs):
            steps.append((args, kwargs))

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                message = type("M", (), {"content": '{"language":"python","code":"print(1)"}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        failed = {
            "ok": False,
            "error": "office file check failed",
            "stdout": "saved",
            "stderr": "",
            "office_checks": [{"ok": False, "name": "bad.docx", "errors": ["not a document"]}],
        }
        with (
            patch("agents.coding_agent.get_llm_client", return_value=Mod()),
            patch("agents.coding_agent._use_swe_loop", return_value=False),
            patch("tools.code_exec.run_sandboxed_code", return_value=failed),
            patch("config.get_llm_api_key", return_value="k"),
        ):
            reply, _tool = run_coding_agent("plot one number", on_step=on_step, api_key="k")
        self.assertIn("not done", reply.lower())
        finals = [args for args, _kwargs in steps if args and args[2] in {"done", "error"}]
        self.assertTrue(finals, steps)
        self.assertEqual(finals[-1][2], "error")
        self.assertFalse(finals[-1][5])


if __name__ == "__main__":
    unittest.main()
