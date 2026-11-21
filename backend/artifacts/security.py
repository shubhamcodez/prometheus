"""Format sniffing and reject rules for artifact inputs (F27)."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any, Optional

# Decompression bomb limits (ZIP/OOXML/PDF images).
MAX_COMPRESSED_BYTES = 25_000_000
MAX_UNCOMPRESSED_BYTES = 80_000_000
MAX_COMPRESSION_RATIO = 100.0
MAX_ZIP_MEMBERS = 4_000
MAX_IMAGE_PIXELS = 40_000_000

_OOXML_MARKERS = {
    "docx": ("word/document.xml",),
    "pptx": ("ppt/presentation.xml",),
    "xlsx": ("xl/workbook.xml",),
}


def sniff_format(path: str | Path, data: bytes | None = None) -> dict[str, Any]:
    """Sniff actual format; file extension is untrusted."""
    target = Path(path)
    suffix = target.suffix.lower().lstrip(".")
    blob = data
    if blob is None:
        try:
            size = target.stat().st_size
        except OSError as exc:
            return {"ok": False, "format": None, "errors": [str(exc)]}
        if size <= 0 or size > MAX_COMPRESSED_BYTES:
            return {
                "ok": False,
                "format": None,
                "errors": [f"file size {size} out of bounds"],
            }
        blob = target.read_bytes()[: min(size, 1_000_000)]

    errors: list[str] = []
    detected: Optional[str] = None

    if blob.startswith(b"%PDF"):
        detected = "pdf"
    elif blob.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = "image_png"
    elif blob.startswith(b"\xff\xd8\xff"):
        detected = "image_jpeg"
    elif blob.startswith(b"GIF87a") or blob.startswith(b"GIF89a"):
        detected = "image_gif"
    elif blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        detected = "image_webp"
    elif _looks_json_notebook(blob):
        detected = "notebook"
    elif zipfile.is_zipfile(io.BytesIO(blob if data is not None else target.read_bytes())):
        full = data if data is not None else target.read_bytes()
        kind = _sniff_ooxml(full)
        if kind:
            detected = kind
        else:
            errors.append("zip archive is not a supported OOXML package")
    else:
        errors.append("unrecognized or unsupported format")

    if detected and suffix:
        if detected.startswith("image_") and suffix not in {
            "png",
            "jpg",
            "jpeg",
            "gif",
            "webp",
            "image",
        }:
            # Extension mismatch is noted but sniff wins.
            pass
        elif detected == "notebook" and suffix not in {"ipynb", "json"}:
            pass
        elif detected in _OOXML_MARKERS and suffix != detected:
            errors.append(f"extension .{suffix} does not match sniffed {detected}")

    return {
        "ok": detected is not None and not errors,
        "format": detected,
        "suffix": suffix,
        "errors": errors,
    }


def inspect_zip_security(path: str | Path, data: bytes | None = None) -> dict[str, Any]:
    """Reject ZIP/XML bombs and path traversal in OOXML packages."""
    errors: list[str] = []
    raw = data if data is not None else Path(path).read_bytes()
    if len(raw) > MAX_COMPRESSED_BYTES:
        return {"ok": False, "errors": ["compressed size exceeds limit"], "members": 0}

    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        return {"ok": False, "errors": ["corrupt zip"], "members": 0}

    total_uncompressed = 0
    members = 0
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_MEMBERS:
            return {
                "ok": False,
                "errors": [f"too many zip members ({len(infos)})"],
                "members": len(infos),
            }
        for info in infos:
            members += 1
            name = str(info.filename or "")
            if _unsafe_zip_name(name):
                errors.append(f"path traversal or absolute zip member: {name}")
                continue
            uncompressed = int(info.file_size or 0)
            compressed = int(info.compress_size or 0) or 1
            total_uncompressed += uncompressed
            if uncompressed > MAX_UNCOMPRESSED_BYTES:
                errors.append(f"member too large: {name}")
            ratio = float(uncompressed) / float(compressed)
            if ratio > MAX_COMPRESSION_RATIO and uncompressed > 1_000_000:
                errors.append(f"compression bomb suspect: {name}")
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            errors.append("total uncompressed size exceeds limit")
        # Macro / external relationship hints
        names = {info.filename.replace("\\", "/") for info in infos}
        if any(name.endswith("vbaProject.bin") for name in names):
            errors.append("embedded VBA macros are not allowed")
        if any("/embeddings/" in name.lower() for name in names):
            # Embeddings may be OLE — flag for validate tier.
            pass
    return {"ok": not errors, "errors": errors, "members": members}


def _unsafe_zip_name(name: str) -> bool:
    text = (name or "").replace("\\", "/")
    if not text or text.startswith("/") or text.startswith("../") or "/../" in f"/{text}/":
        return True
    if ":" in text.split("/")[0]:  # Windows drive in zip
        return True
    return False


def _sniff_ooxml(data: bytes) -> Optional[str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = {info.filename.replace("\\", "/") for info in archive.infolist()}
    except zipfile.BadZipFile:
        return None
    for kind, markers in _OOXML_MARKERS.items():
        if all(marker in names for marker in markers):
            return kind
    return None


def _looks_json_notebook(blob: bytes) -> bool:
    head = blob.lstrip()[:200].lower()
    if not head.startswith(b"{"):
        return False
    return b'"nbformat"' in blob[:4000] or b'"cells"' in blob[:4000]
