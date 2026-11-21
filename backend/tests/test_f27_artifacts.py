"""F27: per-format artifact service roundtrip + security checks."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path


def _docx_bytes(text: str = "Hello Prometheus") -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pptx_bytes(text: str = "Slide One") -> bytes:
    from pptx import Presentation
    from pptx.util import Inches, Pt

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
    box.text_frame.paragraphs[0].text = text
    box.text_frame.paragraphs[0].font.size = Pt(20)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _xlsx_bytes(formula: str | None = None) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws["A1"] = 2
    ws["B1"] = 3
    ws["C1"] = formula or "=A1+B1"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _png_bytes() -> bytes:
    from PIL import Image

    img = Image.new("RGB", (32, 24), color=(20, 40, 60))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _notebook_bytes() -> bytes:
    nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"name": "python3"}},
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": ["# Demo"]},
            {
                "cell_type": "code",
                "metadata": {},
                "source": ["print(1)"],
                "outputs": [],
                "execution_count": None,
            },
        ],
    }
    return json.dumps(nb).encode("utf-8")


def _pdf_bytes() -> bytes:
    # Minimal valid-enough PDF for header/EOF structural checks.
    return (
        b"%PDF-1.4\n"
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [] /Count 0 >>endobj\n"
        b"xref\n0 3\n0000000000 65535 f \n"
        b"trailer<< /Size 3 /Root 1 0 R >>\n"
        b"startxref\n0\n%%EOF\n"
    )


def _write(tmp: Path, name: str, data: bytes) -> Path:
    path = tmp / name
    path.write_bytes(data)
    return path


class ArtifactPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_docx_roundtrip_pipeline(self):
        from artifacts import run_pipeline

        path = _write(self.root, "note.docx", _docx_bytes())
        result = run_pipeline(path)
        self.assertEqual(result["format"], "docx")
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["roundtrip"].get("ok"))

    def test_pptx_roundtrip_pipeline(self):
        from artifacts import run_pipeline

        path = _write(self.root, "deck.pptx", _pptx_bytes())
        result = run_pipeline(path)
        self.assertEqual(result["format"], "pptx")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["inspection"]["structure"]["slides"], 1)

    def test_xlsx_formula_roundtrip_and_dangerous_formula_denied(self):
        from artifacts import run_pipeline
        from artifacts.formats import xlsx as xlsx_mod

        path = _write(self.root, "sheet.xlsx", _xlsx_bytes("=A1+B1"))
        result = run_pipeline(path)
        self.assertEqual(result["format"], "xlsx")
        self.assertTrue(result["ok"], result)

        bad = _xlsx_bytes("=cmd|'/c calc'!A0")
        # Inject formula text into sheet XML for validate path.
        report = xlsx_mod.validate("bad.xlsx", bad)
        # openpyxl may quote oddly; also check raw validate on crafted zip member.
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook/>")
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                '<worksheet><sheetData><c t="str"><f>CMD|"/c calc"!A0</f></c></sheetData></worksheet>',
            )
        crafted = buf.getvalue()
        denied = xlsx_mod.validate("evil.xlsx", crafted)
        self.assertFalse(denied["ok"])
        self.assertTrue(any("dangerous" in e.lower() or "macro" in e.lower() for e in denied["errors"]))

    def test_pdf_javascript_denied_and_roundtrip(self):
        from artifacts import run_pipeline
        from artifacts.formats import pdf as pdf_mod

        path = _write(self.root, "doc.pdf", _pdf_bytes())
        result = run_pipeline(path)
        self.assertEqual(result["format"], "pdf")
        self.assertTrue(result["ok"], result)

        evil = _pdf_bytes().replace(b"/Count 0", b"/Count 0 /JS (app.alert(1))")
        # Ensure JS marker present for validator.
        evil = evil + b"\n/JavaScript\n"
        denied = pdf_mod.validate("evil.pdf", evil)
        self.assertFalse(denied["ok"])

    def test_image_roundtrip_strips_policy(self):
        from artifacts import run_pipeline

        path = _write(self.root, "pic.png", _png_bytes())
        result = run_pipeline(path)
        self.assertTrue(str(result["format"]).startswith("image_"))
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["roundtrip"]["semantic"].get("exif_stripped"))

    def test_notebook_roundtrip_and_sandbox_contract(self):
        from artifacts import run_pipeline
        from artifacts.formats.notebook import sandbox_execute_contract

        path = _write(self.root, "demo.ipynb", _notebook_bytes())
        result = run_pipeline(path)
        self.assertEqual(result["format"], "notebook")
        self.assertTrue(result["ok"], result)
        contract = sandbox_execute_contract()
        self.assertEqual(contract["side_effects"], "contained")
        self.assertIn("host_ipykernel", contract["deny"])

    def test_zip_bomb_and_path_traversal_rejected(self):
        from artifacts.security import inspect_zip_security

        # Path traversal member
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("../evil.txt", "x")
            archive.writestr("word/document.xml", "<w:document/>")
        report = inspect_zip_security("trav.docx", buf.getvalue())
        self.assertFalse(report["ok"])
        self.assertTrue(any("traversal" in e.lower() for e in report["errors"]))

        # Compression-ratio bomb suspect
        bomb = io.BytesIO()
        with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", "A" * 2_000_000)
        # Force tiny compressed size illusion by crafting ZipInfo ratios is hard;
        # member size over limit is enough.
        big = io.BytesIO()
        with zipfile.ZipFile(big, "w") as archive:
            info = zipfile.ZipInfo("word/document.xml")
            info.file_size = 90_000_000
            info.compress_size = 100
            # writestr ignores our sizes; use security check with a real oversized write skipped —
            # call inspect with a manually built report path via monkeypatch-like structure.
        from artifacts import security as sec

        class FakeInfo:
            filename = "word/document.xml"
            file_size = 90_000_000
            compress_size = 100

        class FakeZip:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def infolist(self):
                return [FakeInfo()]

        real_zip = zipfile.ZipFile
        try:
            zipfile.ZipFile = lambda *a, **k: FakeZip()  # type: ignore
            out = sec.inspect_zip_security("bomb.docx", b"PK\x03\x04fake")
        finally:
            zipfile.ZipFile = real_zip
        self.assertFalse(out["ok"])

    def test_extension_mismatch_noted_for_ooxml(self):
        from artifacts.security import sniff_format

        data = _docx_bytes()
        path = _write(self.root, "note.pptx", data)
        sniffed = sniff_format(path, data)
        self.assertEqual(sniffed["format"], "docx")
        self.assertFalse(sniffed["ok"])
        self.assertTrue(any("does not match" in e for e in sniffed["errors"]))


if __name__ == "__main__":
    unittest.main()
