"""PPTX adapter — slides/masters inspect, security, reopen roundtrip."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any

from artifacts.security import inspect_zip_security

_SLIDE = re.compile(r"^ppt/slides/slide\d+\.xml$")


def inspect(path: str | Path, data: bytes) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [info.filename.replace("\\", "/") for info in archive.infolist()]
    except zipfile.BadZipFile as exc:
        return {"ok": False, "errors": [str(exc)], "structure": {}}
    slides = [name for name in names if _SLIDE.match(name)]
    masters = [name for name in names if name.startswith("ppt/slideMasters/")]
    ok = "ppt/presentation.xml" in names and bool(slides)
    errors = []
    if "ppt/presentation.xml" not in names:
        errors.append("missing ppt/presentation.xml")
    if not slides:
        errors.append("missing slides")
    return {
        "ok": ok,
        "errors": errors,
        "structure": {
            "slides": len(slides),
            "masters": len(masters),
            "has_presentation": "ppt/presentation.xml" in names,
        },
    }


def validate(path: str | Path, data: bytes) -> dict[str, Any]:
    sec = inspect_zip_security(path, data)
    errors = list(sec.get("errors") or [])
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                if name.lower().endswith("vbaproject.bin"):
                    errors.append("macros denied")
    except zipfile.BadZipFile:
        errors.append("corrupt zip")
    return {"ok": not errors, "errors": errors, "security": sec}


def roundtrip(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    try:
        from pptx import Presentation

        prs = Presentation(io.BytesIO(data))
        slide_count = len(prs.slides)
        out = io.BytesIO()
        prs.save(out)
        again = Presentation(io.BytesIO(out.getvalue()))
        if len(again.slides) != slide_count:
            errors.append("slide count drifted after roundtrip")
        ok = True
    except Exception as exc:
        ok = False
        errors.append(f"roundtrip failed: {type(exc).__name__}: {exc}")
    return {"ok": ok and not errors, "errors": errors, "semantic": {"reopen": ok}}
