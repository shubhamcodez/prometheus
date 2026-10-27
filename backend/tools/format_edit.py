"""Edit the file types the coding editor can open.

Text stays on apply_patch. Word, PDF, slides, spreadsheets, and images
are byte edits so a file in the middle window can change, not only be described.
"""
from __future__ import annotations

import io
from typing import Optional


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def read_rich_text(path: str, data: bytes) -> str:
    """Text an agent can read from a PDF, Office file, or image."""
    suffix = "." + path.lower().rsplit(".", 1)[-1]
    if suffix == ".pdf":
        return _pdf_text(data)
    if suffix == ".docx":
        return _docx_text(data)
    if suffix == ".pptx":
        return _pptx_text(data)
    if suffix == ".xlsx":
        return _xlsx_text(data)
    if suffix in _IMAGE_SUFFIXES:
        return _image_summary(data, suffix)
    return ""


def replace_docx_text(data: bytes, old: str, new: str) -> bytes:
    from docx import Document

    document = Document(io.BytesIO(data))
    found = False
    for paragraph in document.paragraphs:
        if _replace_paragraph(paragraph, old, new):
            found = True
            break
    if not found:
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        if _replace_paragraph(paragraph, old, new):
                            found = True
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                break
    if not found:
        raise ValueError(f"Text not found in the document: {old}")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def replace_pdf_text(data: bytes, old: str, new: str) -> bytes:
    import pymupdf

    document = pymupdf.open(stream=data, filetype="pdf")
    try:
        hits = 0
        for page in document:
            rects = page.search_for(old)
            if not rects:
                continue
            for rect in rects:
                page.add_redact_annot(rect, text=new, fontsize=11, fill=(1, 1, 1))
                hits += 1
            page.apply_redactions()
        if hits == 0:
            raise ValueError(f"Text not found in the PDF: {old}")
        return document.tobytes()
    finally:
        document.close()


def stamp_png(data: bytes, text: str) -> bytes:
    return stamp_image(data, text, ".png")


def stamp_image(data: bytes, text: str, suffix: str = ".png") -> bytes:
    from PIL import Image, ImageDraw

    image = Image.open(io.BytesIO(data)).convert("RGBA")
    draw = ImageDraw.Draw(image)
    label = (text or "").strip() or "edit"
    draw.rectangle((6, 6, min(image.width - 6, 8 + 8 * max(len(label), 1)), 28), fill=(20, 24, 28, 230))
    draw.text((12, 10), label, fill=(255, 220, 80, 255))
    kind = suffix.lower()
    out = io.BytesIO()
    if kind in (".jpg", ".jpeg"):
        image.convert("RGB").save(out, format="JPEG")
    elif kind == ".gif":
        image.convert("P").save(out, format="GIF")
    elif kind == ".webp":
        image.save(out, format="WEBP")
    elif kind == ".bmp":
        image.convert("RGB").save(out, format="BMP")
    else:
        image.save(out, format="PNG")
    return out.getvalue()


def replace_pptx_text(data: bytes, old: str, new: str) -> bytes:
    from pptx import Presentation

    deck = Presentation(io.BytesIO(data))
    found = False
    for slide in deck.slides:
        for shape in slide.shapes:
            if not getattr(shape, "has_text_frame", False):
                continue
            for paragraph in shape.text_frame.paragraphs:
                if _replace_paragraph(paragraph, old, new):
                    found = True
                    break
            if found:
                break
        if found:
            break
    if not found:
        raise ValueError(f"Text not found in the slides: {old}")
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def replace_xlsx_text(data: bytes, old: str, new: str) -> bytes:
    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(data))
    found = False
    try:
        for sheet in book.worksheets:
            for row in sheet.iter_rows():
                for cell in row:
                    value = cell.value
                    if isinstance(value, str) and old in value:
                        cell.value = value.replace(old, new, 1)
                        found = True
                        break
                if found:
                    break
            if found:
                break
    finally:
        if not found:
            book.close()
    if not found:
        raise ValueError(f"Text not found in the workbook: {old}")
    out = io.BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


def _replace_paragraph(paragraph, old: str, new: str) -> bool:
    if not old or old not in (paragraph.text or ""):
        return False
    for run in paragraph.runs:
        if old in (run.text or ""):
            run.text = run.text.replace(old, new, 1)
            return True
    paragraph.text = paragraph.text.replace(old, new, 1)
    return True


def _pdf_text(data: bytes) -> str:
    import pymupdf

    document = pymupdf.open(stream=data, filetype="pdf")
    try:
        chunks: list[str] = []
        used = 0
        for index, page in enumerate(document):
            if index >= 12:
                break
            piece = (page.get_text() or "").strip()
            if not piece:
                continue
            chunks.append(piece)
            used += len(piece)
            if used >= 8000:
                break
        return "\n\n".join(chunks).strip()
    finally:
        document.close()


def _docx_text(data: bytes) -> str:
    from docx import Document

    document = Document(io.BytesIO(data))
    lines = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    return "\n".join(lines)[:8000]


def _image_summary(data: bytes, suffix: str) -> str:
    from PIL import Image

    image = Image.open(io.BytesIO(data))
    return f"{suffix.lstrip('.').upper()} image {image.width}x{image.height} mode={image.mode} bytes={len(data)}"


def _pptx_text(data: bytes) -> str:
    from pptx import Presentation

    deck = Presentation(io.BytesIO(data))
    lines: list[str] = []
    for number, slide in enumerate(deck.slides, start=1):
        for shape in slide.shapes:
            if not getattr(shape, "has_text_frame", False):
                continue
            text = "\n".join(paragraph.text.strip() for paragraph in shape.text_frame.paragraphs if paragraph.text.strip())
            if text:
                lines.append(f"Slide {number}: {text}")
    return "\n".join(lines)[:8000]


def _xlsx_text(data: bytes) -> str:
    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        lines: list[str] = []
        for sheet in book.worksheets:
            lines.append(f"# {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if value is None else str(value) for value in row]
                if any(cell.strip() for cell in cells):
                    lines.append("\t".join(cells).rstrip())
                if sum(len(line) for line in lines) >= 8000:
                    return "\n".join(lines)
        return "\n".join(lines)[:8000]
    finally:
        book.close()


def editor_text(path: str, data: bytes) -> str:
    """Plain text for the middle window. Saving this text rewrites the same file."""
    suffix = "." + path.lower().rsplit(".", 1)[-1]
    if suffix == ".pptx":
        return _pptx_editor_text(data)
    if suffix == ".xlsx":
        return _xlsx_editor_text(data)
    return read_rich_text(path, data)


def write_rich_bytes(suffix: str, text: str) -> bytes:
    """Build a PDF, Word, slide, or spreadsheet from the editor buffer."""
    kind = (suffix or "").lower()
    body = text if isinstance(text, str) else str(text or "")
    if kind == ".docx":
        from docx import Document

        document = Document()
        lines = body.splitlines() or [""]
        for line in lines:
            document.add_paragraph(line)
        out = io.BytesIO()
        document.save(out)
        return out.getvalue()
    if kind == ".pdf":
        import pymupdf

        document = pymupdf.open()
        try:
            page = document.new_page()
            y = 72
            for line in body.splitlines() or [""]:
                page.insert_text((72, y), line[:500], fontsize=11)
                y += 16
                if y > 760:
                    page = document.new_page()
                    y = 72
            return document.tobytes()
        finally:
            document.close()
    if kind == ".pptx":
        from pptx import Presentation
        from pptx.util import Inches

        deck = Presentation()
        layout = deck.slide_layouts[6] if len(deck.slide_layouts) > 6 else deck.slide_layouts[0]
        slide = deck.slides.add_slide(layout)
        box = slide.shapes.add_textbox(Inches(0.7), Inches(0.6), Inches(8.5), Inches(5))
        frame = box.text_frame
        frame.clear()
        lines = body.splitlines() or [""]
        frame.paragraphs[0].text = lines[0]
        for line in lines[1:]:
            paragraph = frame.add_paragraph()
            paragraph.text = line
        out = io.BytesIO()
        deck.save(out)
        return out.getvalue()
    if kind == ".xlsx":
        import openpyxl

        book = openpyxl.Workbook()
        sheet = book.active
        lines = body.splitlines() or [""]
        for index, line in enumerate(lines, start=1):
            sheet.cell(index, 1, line)
        out = io.BytesIO()
        book.save(out)
        book.close()
        return out.getvalue()
    raise ValueError(f"Cannot rewrite {suffix or 'that file'} from editor text.")


def _pptx_editor_text(data: bytes) -> str:
    from pptx import Presentation

    deck = Presentation(io.BytesIO(data))
    lines: list[str] = []
    for slide in deck.slides:
        for shape in slide.shapes:
            if not getattr(shape, "has_text_frame", False):
                continue
            for paragraph in shape.text_frame.paragraphs:
                text = paragraph.text.strip()
                if text:
                    lines.append(text)
    return "\n".join(lines)[:8000]


def _xlsx_editor_text(data: bytes) -> str:
    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        lines: list[str] = []
        for sheet in book.worksheets:
            for row in sheet.iter_rows(values_only=True):
                for value in row:
                    if value is None:
                        continue
                    text = str(value).strip()
                    if text:
                        lines.append(text)
                    if sum(len(line) for line in lines) >= 8000:
                        return "\n".join(lines)
        return "\n".join(lines)[:8000]
    finally:
        book.close()


def load_bytes(workspace, rel: str) -> Optional[bytes]:
    """Overlay bytes when this turn already changed the file, else the file on disk."""
    blobs = getattr(workspace, "blobs", {})
    files = getattr(workspace, "files", {})
    if rel in blobs:
        return blobs[rel]
    if rel in files:
        return str(files[rel]).encode("utf-8")
    from tools.overlay_workspace import resolve_under

    target = resolve_under(workspace.root, rel)
    if not target.is_file():
        return None
    return target.read_bytes()
