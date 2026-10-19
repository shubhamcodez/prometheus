"""Office file checker, skill discovery, and sandbox imports. No model calls."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _soffice_install_dir() -> str:
    found = shutil.which("soffice") or shutil.which("soffice.com") or shutil.which("soffice.exe")
    if found:
        return str(Path(found).parent)
    for candidate in (
        Path(r"C:\Program Files\LibreOffice\program\soffice.com"),
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    ):
        if candidate.is_file():
            return str(candidate.parent)
    return ""


def _path_without_soffice() -> str:
    kept = []
    for part in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(part)
        if (folder / "soffice.com").is_file() or (folder / "soffice.exe").is_file() or (folder / "soffice").is_file():
            continue
        kept.append(part)
    return os.pathsep.join(kept)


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
            with patch.dict(os.environ, {"PATH": _path_without_soffice()}):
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
            with patch.dict(os.environ, {"PATH": _path_without_soffice()}):
                bad = check_office_file(formula, expected=["=A1+A2"])
                self.assertFalse(bad["ok"], bad)
                self.assertEqual(bad["recalc"], "failed")
                self.assertTrue(any("soffice" in err.lower() for err in bad["errors"]), bad)
                good = check_office_file(plain, expected=["Quarterly plan"])
                self.assertTrue(good["ok"], good)
                self.assertEqual(good["recalc"], "skipped")
                self.assertEqual(good["render"], "skipped")

    def test_formula_recalc_and_render_when_soffice_is_installed(self):
        from tools.office_check import check_office_file, soffice_executable

        install = _soffice_install_dir()
        if not install and soffice_executable() is None:
            self.skipTest("soffice is not installed")
        path_value = (install + os.pathsep + os.environ.get("PATH", "")) if install else os.environ.get("PATH", "")
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"PATH": path_value}):
            self.assertIsNotNone(soffice_executable())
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
        with patch.dict(os.environ, {"PATH": _path_without_soffice()}):
            result = run_sandboxed_python(code, timeout_sec=45)
        self.assertTrue(result.get("ok"), result)
        checks = result.get("office_checks") or []
        self.assertEqual(len(checks), 3, checks)
        self.assertTrue(all(item.get("ok") for item in checks), checks)
        for name in ("os", "subprocess", "socket", "fitz"):
            blocked = run_sandboxed_python(f"import {name}\nprint('no')\n", timeout_sec=20)
            self.assertFalse(blocked.get("ok"), blocked)
            self.assertIn("not allowed", (blocked.get("error") or "").lower())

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
            with patch.dict(os.environ, {"PATH": _path_without_soffice()}):
                self.assertIsNone(office_finish_block(ws))


if __name__ == "__main__":
    unittest.main()
