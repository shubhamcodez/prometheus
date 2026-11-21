"""Image adapter — dimensions/EXIF policy and decompression bomb guard."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from artifacts.security import MAX_IMAGE_PIXELS


def inspect(path: str | Path, data: bytes) -> dict[str, Any]:
    try:
        from PIL import Image
    except Exception as exc:
        return {"ok": False, "errors": [f"PIL unavailable: {exc}"], "structure": {}}
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        width, height = img.size
        return {
            "ok": True,
            "errors": [],
            "structure": {
                "format": img.format,
                "mode": img.mode,
                "width": width,
                "height": height,
                "pixels": width * height,
                "info_keys": sorted(str(k) for k in (img.info or {})),
            },
        }
    except Exception as exc:
        return {"ok": False, "errors": [f"image inspect failed: {exc}"], "structure": {}}


def validate(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        width, height = img.size
        pixels = int(width) * int(height)
        if pixels > MAX_IMAGE_PIXELS:
            errors.append(f"decompression bomb: {pixels} pixels")
        # EXIF / privacy: strip policy is recorded; presence is not an error.
        exif = getattr(img, "getexif", lambda: {})()
        has_exif = bool(exif)
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "security": {}}
    return {
        "ok": not errors,
        "errors": errors,
        "security": {
            "has_exif": has_exif,
            "exif_policy": "strip_on_export",
            "max_pixels": MAX_IMAGE_PIXELS,
        },
    }


def roundtrip(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        img.load()
        size = img.size
        mode = img.mode
        fmt = img.format or "PNG"
        out = io.BytesIO()
        save_fmt = "JPEG" if fmt.upper() in {"JPEG", "JPG"} else ("PNG" if fmt.upper() == "PNG" else fmt)
        # Export without EXIF by default (privacy policy).
        img.save(out, format=save_fmt)
        again = Image.open(io.BytesIO(out.getvalue()))
        again.load()
        if again.size != size:
            errors.append("dimensions drifted after export")
        if again.mode != mode and save_fmt != "JPEG":
            # JPEG may drop alpha — allowed with note.
            errors.append("mode drifted after export")
        ok = not errors
        return {
            "ok": ok,
            "errors": errors,
            "semantic": {
                "width": size[0],
                "height": size[1],
                "format": save_fmt,
                "exif_stripped": True,
            },
        }
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "semantic": {}}
