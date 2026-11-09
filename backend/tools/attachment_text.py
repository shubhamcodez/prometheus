"""Read chat attachments as text.

A .docx is a zip. Opening it as UTF-8 shows part names such as
word/document.xml and word/media/image1.png, and the model then invents
what the document says. This module extracts the prose and only names
the embedded images.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Optional

_MAX_CHARS = 80_000
_MAX_BYTES = 10 * 1024 * 1024
_OFFICE_PART_MAX = 8_000_000
_PDF_PAGE_MAX = 40

_W_P = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
_W_T = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
_A_P = "{http://schemas.openxmlformats.org/drawingml/2006/main}p"
_A_T = "{http://schemas.openxmlformats.org/drawingml/2006/main}t"

_TEXT_EXT = {
    ".txt",
    ".md",
    ".markdown",
    ".json",
    ".csv",
    ".tsv",
    ".yml",
    ".yaml",
    ".xml",
    ".html",
    ".htm",
    ".py",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".css",
    ".log",
    ".toml",
    ".ini",
    ".rst",
}
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
_PATH_EXT = ("docx", "pptx", "xlsx", "pdf", "txt", "md", "csv")
_WIN_PATH = re.compile(
    r'[A-Za-z]:\\(?:[^\\/:*?"<>|\r\n]+\\)*[^\\/:*?"<>|\r\n]+?\.(?:'
    + "|".join(_PATH_EXT)
    + r")\b",
    re.IGNORECASE,
)


def _pasted_path_allowed(path: str) -> bool:
    """A pasted absolute path needs the linked project or an explicit folder grant."""
    raw = (path or "").strip().strip('"')
    if not raw:
        return False
    try:
        target = Path(raw).expanduser().resolve()
    except OSError:
        return False
    try:
        from config import get_workspace_root

        root = (get_workspace_root() or "").strip()
        if root:
            workspace = Path(root).expanduser().resolve()
            try:
                target.relative_to(workspace)
                return True
            except ValueError:
                pass
    except Exception:
        pass
    try:
        from tools.folder_grants import grant_for

        return grant_for(str(target)) is not None
    except Exception:
        return False


_LOCAL_EXTRACT_PROVIDERS = frozenset({"local", "npu"})
_EXTRACT_CUT = "\n\n[truncated]"
_SUMMARY_LINE = "Please summarize or answer based on the attached documents."


def format_user_content(
    message: str,
    attachment_paths: Optional[list[str]] = None,
    *,
    system: str = "",
    history: Optional[list[dict]] = None,
    provider: str = "",
    inference_plan: Optional[dict] = None,
) -> str:
    """User text plus extracted attachment text. Never the raw zip bytes.

    Each file is still capped at 80,000 characters. On a reliable local or
    NPU plan the joined extract is shortened again so the prompt fits that
    window. The user's own message is not shortened.
    """
    message = (message or "").strip()
    parts: list[str] = []
    seen: set[str] = set()
    for path in attachment_paths or []:
        block, key = _read_one(path, missing_ok=False)
        if key:
            seen.add(key)
        if block:
            parts.append(block)
    for path in document_paths_in_text(message):
        if not _pasted_path_allowed(path):
            continue
        block, key = _read_one(path, missing_ok=True)
        if not block or (key and key in seen):
            continue
        if key:
            seen.add(key)
        parts.append(block)
    if not parts:
        return message or "Hello."
    return fit_attachment_extract(
        message,
        "\n\n".join(parts),
        system=system,
        history=history,
        provider=provider,
        inference_plan=inference_plan,
    )


def _compose_attachment_user(instruction: str, extract: str) -> str:
    """Instruction plus the file extract. An empty extract leaves the instruction."""
    text = (instruction or "").strip()
    body = extract or ""
    if not body:
        return text or "Hello."
    if text:
        return f"{text}\n\nAttachments:\n{body}"
    return f"{_SUMMARY_LINE}\n\n{body}"


def _history_content_tokens(history: Optional[list[dict]]) -> int:
    from memory.tokens import estimate_tokens

    total = 0
    for item in history or []:
        if not isinstance(item, dict):
            continue
        content = (item.get("content") or "").strip()
        total += estimate_tokens(content or " ")
    return total


def fit_attachment_extract(
    message: str,
    extract: str,
    *,
    system: str = "",
    history: Optional[list[dict]] = None,
    provider: str = "",
    inference_plan: Optional[dict] = None,
) -> str:
    """Join a user instruction and a file extract for one chat turn.

    The instruction stays whole. On a reliable local or NPU plan the extract
    is clipped so the system, the history already in the message list, the
    instruction, the extract, and reply headroom (``context_tokens // 4``)
    fit that plan. A cut keeps the start of the extract (the file name and
    the beginning of the body) and ends with ``[truncated]``. Cloud and an
    unreliable plan keep the extract, which ``_block`` already caps at
    80,000 characters. A passed plan does not call ``inference_budget``.
    """
    instruction = (message or "").strip()
    body = extract or ""
    if not body.strip():
        return instruction or "Hello."
    if (provider or "").strip().lower() not in _LOCAL_EXTRACT_PROVIDERS:
        return _compose_attachment_user(instruction, body)
    from memory.task_brief import local_context_tokens
    from memory.tokens import clip_to_tokens, estimate_tokens

    window = local_context_tokens(inference_plan)
    if window <= 0:
        return _compose_attachment_user(instruction, body)
    prefix = f"{instruction}\n\nAttachments:\n" if instruction else f"{_SUMMARY_LINE}\n\n"
    room = (
        int(window)
        - (int(window) // 4)
        - estimate_tokens((system or "").strip())
        - _history_content_tokens(history)
        - estimate_tokens(prefix)
    )
    if room > 0 and estimate_tokens(body) <= room:
        return prefix + body
    if room <= 0:
        return instruction or _SUMMARY_LINE
    clipped = clip_to_tokens(body, room, suffix=_EXTRACT_CUT)
    if not clipped or "[truncated]" not in clipped:
        if estimate_tokens("[truncated]") <= room:
            clipped = "[truncated]"
        else:
            return instruction or _SUMMARY_LINE
    return prefix + clipped


def document_paths_in_text(text: str) -> list[str]:
    """Absolute Windows document paths written in the user message."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _WIN_PATH.finditer(text or ""):
        path = match.group(0).strip().strip('"')
        key = path.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
    return found


def extract_document(path: str) -> str:
    """Text of one file. PDF and Office stay prose, not raw bytes."""
    block, _key = _read_one(path, missing_ok=False)
    return block


def _read_one(path: str, *, missing_ok: bool) -> tuple[str, str]:
    raw = (path or "").strip().strip('"')
    if not raw:
        return "", ""
    file = Path(raw)
    name = file.name or "file"
    try:
        key = str(file.resolve()).lower()
    except OSError:
        key = str(file).lower()
    if not file.is_file():
        if missing_ok:
            return "", ""
        return f"[{name}]\nFile not found.", key
    try:
        size = file.stat().st_size
    except OSError:
        return f"[{name}]\nCould not read this file.", key
    if size > _MAX_BYTES:
        return f"[{name}]\nFile is larger than 10 MB, so it was not read.", key
    ext = file.suffix.lower()
    images: list[str] = []
    try:
        if ext == ".docx":
            text, images = _office_xml(file, "word/", _W_P, _W_T, "word/media/")
        elif ext == ".pptx":
            text, images = _office_xml(file, "ppt/slides/", _A_P, _A_T, "ppt/media/")
        elif ext == ".xlsx":
            text = _xlsx_text(file)
        elif ext == ".pdf":
            text = _pdf_text(file)
        elif ext in _IMAGE_EXT:
            return f"[{name}]\nThis is an image file. Its pixels are not included.", key
        elif ext in _TEXT_EXT:
            text = _plain_text(file)
        else:
            data, more = _bounded_bytes(file, size)
            if b"\x00" in data[:2000] or data[:2] == b"PK":
                return f"[{name}]\nBinary file. The contents were not decoded as text.", key
            text = data.decode("utf-8", errors="replace")
            if more:
                text += "…"
    except Exception:
        return f"[{name}]\nCould not read this file as text.", key
    return _block(name, text, images), key


def _block(name: str, text: str, images: list[str]) -> str:
    body = (text or "").strip()
    if len(body) > _MAX_CHARS:
        body = body[:_MAX_CHARS].rstrip() + "\n\n[truncated]"
    lines = [
        f"[{name}]",
        "Extracted text follows. The zip container and part names are not the document.",
    ]
    lines.append(body or "(No extractable text.)")
    if images:
        shown = ", ".join(images[:20])
        extra = f" and {len(images) - 20} more" if len(images) > 20 else ""
        lines.append(f"Embedded images not shown ({len(images)}): {shown}{extra}.")
    return "\n".join(lines)


def _office_xml(
    path: Path,
    part_prefix: str,
    paragraph_tag: str,
    text_tag: str,
    media_prefix: str,
) -> tuple[str, list[str]]:
    chunks: list[str] = []
    images: list[str] = []
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for name in names:
            if not name.startswith(part_prefix) or not name.endswith(".xml"):
                continue
            if name.startswith(media_prefix):
                continue
            try:
                if archive.getinfo(name).file_size > _OFFICE_PART_MAX:
                    continue
            except KeyError:
                continue
            data = archive.read(name)
            if len(data) > _OFFICE_PART_MAX:
                continue
            text = _xml_paragraphs(data, paragraph_tag, text_tag)
            if text.strip():
                chunks.append(text.strip())
                if sum(len(part) for part in chunks) >= _MAX_CHARS:
                    break
        for name in names:
            if name.startswith(media_prefix) and not name.endswith("/"):
                images.append(Path(name).name)
    return "\n\n".join(chunks), images


def _xml_paragraphs(data: bytes, paragraph_tag: str, text_tag: str) -> str:
    from defusedxml import ElementTree as DET

    root = DET.fromstring(data)
    paragraphs: list[str] = []
    for paragraph in root.iter(paragraph_tag):
        bits: list[str] = []
        for node in paragraph.iter(text_tag):
            if node.text:
                bits.append(node.text)
        line = "".join(bits).strip()
        if line:
            paragraphs.append(line)
    return "\n".join(paragraphs)


def _xlsx_text(path: Path) -> str:
    import zipfile

    import openpyxl

    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if int(info.file_size or 0) > _OFFICE_PART_MAX:
                    return ""
    except zipfile.BadZipFile:
        return ""
    book = openpyxl.load_workbook(path, data_only=False, read_only=True)
    try:
        lines: list[str] = []
        used = 0
        for sheet in book.worksheets:
            lines.append(f"# {sheet.title}")
            used += len(lines[-1])
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if value is None else str(value) for value in row]
                if any(cell.strip() for cell in cells):
                    lines.append("\t".join(cells).rstrip())
                    used += len(lines[-1])
                    if used >= _MAX_CHARS:
                        return "\n".join(lines)
        return "\n".join(lines)
    finally:
        book.close()


def _pdf_text(path: Path) -> str:
    import pymupdf

    document = pymupdf.open(path)
    try:
        chunks: list[str] = []
        used = 0
        for index, page in enumerate(document):
            if index >= _PDF_PAGE_MAX:
                break
            piece = (page.get_text() or "").strip()
            if not piece:
                continue
            chunks.append(piece)
            used += len(piece)
            if used >= _MAX_CHARS:
                break
        return "\n\n".join(chunks).strip()
    finally:
        document.close()


def _bounded_bytes(path: Path, size: int) -> tuple[bytes, bool]:
    cap = min(max(size, 0), _MAX_CHARS * 4 + 64)
    with path.open("rb") as handle:
        data = handle.read(cap)
    return data, size > len(data)


def _plain_text(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        size = _MAX_BYTES
    data, more = _bounded_bytes(path, size)
    if b"\x00" in data[:2000]:
        return ""
    text = data.decode("utf-8", errors="replace")
    if more:
        text += "…"
    return text
