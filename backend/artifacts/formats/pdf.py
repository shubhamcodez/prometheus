"""PDF adapter — parse/inspect; unsupported signing/redaction reported clearly."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def inspect(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    if not data.startswith(b"%PDF"):
        return {"ok": False, "errors": ["not a PDF header"], "structure": {}}
    page_hints = data.count(b"/Type /Page") + data.count(b"/Type/Page")
    has_js = b"/JS" in data or b"/JavaScript" in data
    has_launch = b"/Launch" in data
    has_sig = b"/ByteRange" in data and b"/Contents" in data
    return {
        "ok": True,
        "errors": errors,
        "structure": {
            "header": "%PDF",
            "page_hints": page_hints,
            "has_javascript": has_js,
            "has_launch": has_launch,
            "has_signature_markers": has_sig,
            "bytes": len(data),
        },
    }


def validate(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    if not data.startswith(b"%PDF"):
        errors.append("not a PDF")
    if b"/JS" in data or b"/JavaScript" in data:
        errors.append("PDF JavaScript denied")
    if b"/Launch" in data or b"/EmbeddedFile" in data:
        errors.append("PDF launch/embedded file denied")
    # True cryptographic redaction / signing edits are unsupported — report clearly.
    unsupported: list[str] = []
    if b"/ByteRange" in data and b"/Contents" in data:
        unsupported.append("pdf_signing_edit")
    return {
        "ok": not errors,
        "errors": errors,
        "unsupported": unsupported,
        "security": {"pdf_safe": not errors},
    }


def roundtrip(path: str | Path, data: bytes) -> dict[str, Any]:
    """Byte-stable reopen check; high-fidelity edit engines may be unavailable."""
    errors: list[str] = []
    if not data.startswith(b"%PDF"):
        return {"ok": False, "errors": ["not a PDF"], "semantic": {}}
    # Prefer PyMuPDF when present; otherwise structural reopen only.
    try:
        import fitz  # type: ignore

        doc = fitz.open(stream=data, filetype="pdf")
        pages = doc.page_count
        text0 = doc.load_page(0).get_text() if pages else ""
        out = doc.tobytes()
        doc.close()
        again = fitz.open(stream=out, filetype="pdf")
        if again.page_count != pages:
            errors.append("page count drifted")
        again.close()
        return {
            "ok": not errors,
            "errors": errors,
            "semantic": {"pages": pages, "text_sample_len": len(text0), "engine": "fitz"},
        }
    except Exception:
        # No render engine — still confirm header + EOF marker.
        if b"%%EOF" not in data[-2048:]:
            errors.append("missing %%EOF marker")
        return {
            "ok": not errors,
            "errors": errors,
            "semantic": {
                "pages": None,
                "engine": "header_only",
                "note": "render engine unavailable; structural reopen only",
            },
        }
