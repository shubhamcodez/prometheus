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
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "brief.docx"
            _docx(path, "The strategy sells cash-secured puts.")
            body = format_user_content(str(path), None)
        self.assertIn("cash-secured puts", body)
        self.assertNotIn("word/document.xml", body)

    def test_history_keeps_the_current_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "note.docx"
            _docx(path, "Sharpe ratio 1.46.")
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


if __name__ == "__main__":
    unittest.main()
