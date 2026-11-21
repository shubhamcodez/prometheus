"""DOCX adapter — structure inspect, security validate, reopen roundtrip."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from artifacts.security import inspect_zip_security


def inspect(path: str | Path, data: bytes) -> dict[str, Any]:
    names: list[str] = []
    has_styles = False
    has_headers = False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [info.filename.replace("\\", "/") for info in archive.infolist()]
            has_styles = any(name.endswith("styles.xml") for name in names)
            has_headers = any("/header" in name for name in names)
    except zipfile.BadZipFile as exc:
        return {"ok": False, "errors": [str(exc)], "structure": {}}
    return {
        "ok": "word/document.xml" in names,
        "errors": [] if "word/document.xml" in names else ["missing word/document.xml"],
        "structure": {
            "members": len(names),
            "has_styles": has_styles,
            "has_headers": has_headers,
            "has_document": "word/document.xml" in names,
        },
    }


def validate(path: str | Path, data: bytes) -> dict[str, Any]:
    sec = inspect_zip_security(path, data)
    errors = list(sec.get("errors") or [])
    # External links / OLE
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                lower = name.lower()
                if lower.endswith("vbaProject.bin".lower()):
                    errors.append("macros denied")
                if "externalLink" in name or name.endswith("oleObject.bin"):
                    errors.append(f"external/ole content denied: {name}")
    except zipfile.BadZipFile:
        errors.append("corrupt zip")
    return {"ok": not errors, "errors": errors, "security": sec}


def roundtrip(path: str | Path, data: bytes) -> dict[str, Any]:
    """Re-open bytes and confirm document body still parses."""
    errors: list[str] = []
    try:
        from docx import Document

        doc = Document(io.BytesIO(data))
        paragraphs = len(doc.paragraphs)
        # Rewrite to a fresh buffer and reopen.
        out = io.BytesIO()
        doc.save(out)
        again = Document(io.BytesIO(out.getvalue()))
        if len(again.paragraphs) != paragraphs:
            errors.append("paragraph count drifted after roundtrip")
        body_ok = True
    except Exception as exc:
        body_ok = False
        errors.append(f"roundtrip failed: {type(exc).__name__}: {exc}")
    return {
        "ok": body_ok and not errors,
        "errors": errors,
        "semantic": {"reopen": body_ok},
    }
