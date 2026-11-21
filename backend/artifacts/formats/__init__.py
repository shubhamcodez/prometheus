"""Per-format artifact adapters (F27)."""
from __future__ import annotations

from typing import Any, Callable, Optional

from artifacts.formats import docx as docx_mod
from artifacts.formats import image as image_mod
from artifacts.formats import notebook as notebook_mod
from artifacts.formats import pdf as pdf_mod
from artifacts.formats import pptx as pptx_mod
from artifacts.formats import xlsx as xlsx_mod

Adapter = Callable[..., dict[str, Any]]

_ADAPTERS: dict[str, dict[str, Adapter]] = {
    "docx": {
        "inspect": docx_mod.inspect,
        "validate": docx_mod.validate,
        "roundtrip": docx_mod.roundtrip,
    },
    "pptx": {
        "inspect": pptx_mod.inspect,
        "validate": pptx_mod.validate,
        "roundtrip": pptx_mod.roundtrip,
    },
    "xlsx": {
        "inspect": xlsx_mod.inspect,
        "validate": xlsx_mod.validate,
        "roundtrip": xlsx_mod.roundtrip,
    },
    "pdf": {
        "inspect": pdf_mod.inspect,
        "validate": pdf_mod.validate,
        "roundtrip": pdf_mod.roundtrip,
    },
    "image_png": {
        "inspect": image_mod.inspect,
        "validate": image_mod.validate,
        "roundtrip": image_mod.roundtrip,
    },
    "image_jpeg": {
        "inspect": image_mod.inspect,
        "validate": image_mod.validate,
        "roundtrip": image_mod.roundtrip,
    },
    "image_gif": {
        "inspect": image_mod.inspect,
        "validate": image_mod.validate,
        "roundtrip": image_mod.roundtrip,
    },
    "image_webp": {
        "inspect": image_mod.inspect,
        "validate": image_mod.validate,
        "roundtrip": image_mod.roundtrip,
    },
    "notebook": {
        "inspect": notebook_mod.inspect,
        "validate": notebook_mod.validate,
        "roundtrip": notebook_mod.roundtrip,
    },
}


def get_adapter(fmt: str) -> Optional[dict[str, Adapter]]:
    return _ADAPTERS.get(str(fmt or "").strip())


def supported_formats() -> list[str]:
    return sorted(_ADAPTERS)
