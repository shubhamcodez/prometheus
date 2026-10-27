"""Chat attachments must be extracted text, not the docx zip."""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from agents.models.chat_messages import build_chat_messages
from tools.attachment_text import format_user_content


def _docx(path: Path, text: str) -> None:
    from docx import Document

    document = Document()
    document.add_paragraph(text)
    document.save(path)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("word/media/image1.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)


class AttachmentTextTests(unittest.TestCase):
    def test_docx_is_prose_not_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Equity Strategy Outlook.docx"
            _docx(path, "Equity Strategy Backtest Report. Annual return 68.4%.")
            body = format_user_content("", [str(path)])
        self.assertIn("Equity Strategy Backtest Report", body)
        self.assertIn("68.4%", body)
        self.assertIn("image1.png", body)
        self.assertNotIn("word/document.xml", body)
        self.assertNotIn("PK", body)
        self.assertNotIn("\x00", body)

    def test_pasted_windows_path_is_read(self) -> None:
        from unittest.mock import patch

        from tools.folder_grants import add_grant

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "brief.docx"
            _docx(path, "The strategy sells cash-secured puts.")
            with (
                patch("config.get_folder_grants", return_value=[]),
                patch("config.set_folder_grants", lambda _g: None),
                patch("config.get_workspace_root", return_value=str(root / "project")),
            ):
                (root / "project").mkdir()
                add_grant(str(root), "read")
                with patch("config.get_folder_grants", return_value=[{"path": str(root), "mode": "read"}]):
                    body = format_user_content(str(path), None)
        self.assertIn("cash-secured puts", body)
        self.assertNotIn("word/document.xml", body)

    def test_a_pasted_path_outside_a_grant_is_not_read(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = root / "secret.docx"
            _docx(secret, "The strategy sells cash-secured puts.")
            with (
                patch("config.get_folder_grants", return_value=[]),
                patch("config.get_workspace_root", return_value=str(root / "project")),
            ):
                (root / "project").mkdir()
                body = format_user_content(str(secret), None)
        self.assertNotIn("cash-secured puts", body)
        self.assertNotIn("word/document.xml", body)

    def test_history_keeps_the_current_turn(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "note.docx"
            _docx(path, "Sharpe ratio 1.46.")
            with patch(
                "config.get_folder_grants",
                return_value=[{"path": str(root), "mode": "read"}],
            ), patch("config.get_workspace_root", return_value=str(root / "project")):
                (root / "project").mkdir()
                messages = build_chat_messages(
                    str(path),
                    None,
                    history=[{"role": "assistant", "content": "Earlier note."}],
                )
        roles = [item["role"] for item in messages]
        self.assertEqual(roles, ["assistant", "user"])
        self.assertIn("Sharpe ratio 1.46.", messages[-1]["content"])

    def test_plain_text_still_inlines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.txt"
            path.write_text("hello from the note", encoding="utf-8")
            body = format_user_content("summarize", [str(path)])
        self.assertIn("hello from the note", body)
        self.assertTrue(body.startswith("summarize"))

    def test_unknown_text_file_is_read_once(self) -> None:
        from unittest.mock import patch

        opens = {"n": 0}
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            if self.suffix == ".dat":
                opens["n"] += 1
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            text_path = folder / "notes.dat"
            text_path.write_bytes(b"hello SECRET-TAIL")
            binary_path = folder / "blob.dat"
            binary_path.write_bytes(b"PK\x03\x04not-text")
            with patch.object(Path, "open", wrapped):
                text_body = format_user_content("", [str(text_path)])
                self.assertEqual(opens["n"], 1)
                binary_body = format_user_content("", [str(binary_path)])
                self.assertEqual(opens["n"], 2)
        self.assertIn("SECRET-TAIL", text_body)
        self.assertIn("Binary file", binary_body)
        self.assertNotIn("not-text", binary_body)

    def test_a_long_text_attachment_is_not_read_to_the_end(self) -> None:
        from unittest.mock import patch

        from tools import attachment_text

        reads: list[int] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            handle = real_open(self, *args, **kwargs)
            if self.name == "long.dat":
                original = handle.read

                def counted(n=-1):
                    reads.append(n)
                    return original(n)

                handle.read = counted
            return handle

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "long.dat"
            path.write_bytes(b"A" * 400 + b"SECRET-TAIL")
            with patch.object(attachment_text, "_MAX_CHARS", 20), patch.object(Path, "open", wrapped):
                body = format_user_content("", [str(path)])
        self.assertEqual(reads, [20 * 4 + 64])
        self.assertIn("[truncated]", body)
        self.assertNotIn("SECRET-TAIL", body)

    def test_an_oversized_office_part_is_not_read(self) -> None:
        from unittest.mock import patch

        from tools import attachment_text

        reads: list[str] = []
        real_read = zipfile.ZipFile.read

        def wrapped(self, name, *args, **kwargs):
            reads.append(str(name))
            return real_read(self, name, *args, **kwargs)

        def slide(text: str) -> bytes:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"<a:t>{text}</a:t></a:p>"
            ).encode()

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "deck.pptx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("ppt/slides/slide1.xml", b"A" * 400 + b"SECRET-TAIL")
                archive.writestr("ppt/slides/slide2.xml", slide("KEEP-SLIDE"))
            with patch.object(attachment_text, "_OFFICE_PART_MAX", 200), patch.object(
                zipfile.ZipFile, "read", wrapped
            ):
                body = format_user_content("", [str(path)])
        self.assertIn("KEEP-SLIDE", body)
        self.assertTrue(any("slide2.xml" in name for name in reads), reads)
        self.assertFalse(any("slide1.xml" in name for name in reads), reads)
        self.assertNotIn("SECRET-TAIL", body)

    def test_chat_upload_stops_before_the_tail(self):
        import asyncio
        from unittest.mock import patch

        from fastapi import HTTPException

        from main import send_message_with_files

        class _Upload:
            filename = "note.txt"

            def __init__(self, blob: bytes):
                self.blob = blob
                self.asked: list[int] = []

            async def read(self, n: int = -1) -> bytes:
                self.asked.append(n)
                if n is None or n < 0:
                    return self.blob
                return self.blob[:n]

        blob = b"KEEP" + b"A" * 80 + b"SECRET-TAIL"
        big = _Upload(blob)
        fields = {
            "message": "hi",
            "chat_id": None,
            "web_search_query": "",
            "coding_mode": False,
            "coding_project_snapshot": "",
            "custom_agent_id": "",
            "resume_task_id": "",
        }
        with patch("main._ATTACHMENT_MAX", 40):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(send_message_with_files(None, files=[big], **fields))
        self.assertEqual(raised.exception.status_code, 413)
        self.assertEqual(big.asked, [41])
        self.assertNotIn("SECRET-TAIL", str(raised.exception.detail))

        seen: dict = {}

        async def fake_send(body, request):
            path = Path(body.attachment_paths[0])
            seen["data"] = path.read_bytes()
            return {"ok": True}

        small = _Upload(b"hello note")
        with patch("main._ATTACHMENT_MAX", 40), patch("main.send_message", fake_send):
            result = asyncio.run(send_message_with_files(None, files=[small], **fields))
        self.assertEqual(result, {"ok": True})
        self.assertEqual(seen["data"], b"hello note")
        self.assertEqual(small.asked, [41])


class PdfTextTests(unittest.TestCase):
    def test_pdf_text_stops_before_later_pages(self):
        from unittest.mock import patch

        from tools.attachment_text import _pdf_text

        class Page:
            def __init__(self, text: str) -> None:
                self.text = text
                self.reads = 0

            def get_text(self) -> str:
                self.reads += 1
                return self.text

        class Document:
            def __init__(self) -> None:
                self.pages = [Page("KEEP"), Page("MIDDLE"), Page("SECRET-TAIL")]

            def __iter__(self):
                return iter(self.pages)

            def close(self) -> None:
                return None

        document = Document()
        with patch("pymupdf.open", return_value=document), patch("tools.attachment_text._PDF_PAGE_MAX", 1):
            text = _pdf_text(Path("note.pdf"))
        self.assertIn("KEEP", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertEqual(document.pages[0].reads, 1)
        self.assertEqual(document.pages[1].reads, 0)
        self.assertEqual(document.pages[2].reads, 0)


if __name__ == "__main__":
    unittest.main()
