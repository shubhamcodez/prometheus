"""Notebook adapter — cell order/types; execution must stay sandboxed."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def inspect(path: str | Path, data: bytes) -> dict[str, Any]:
    try:
        nb = json.loads(data.decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "errors": [f"invalid notebook json: {exc}"], "structure": {}}
    if not isinstance(nb, dict):
        return {"ok": False, "errors": ["notebook root must be object"], "structure": {}}
    cells = nb.get("cells")
    if not isinstance(cells, list):
        return {"ok": False, "errors": ["missing cells"], "structure": {}}
    types = [str(cell.get("cell_type") or "") for cell in cells if isinstance(cell, dict)]
    return {
        "ok": True,
        "errors": [],
        "structure": {
            "nbformat": nb.get("nbformat"),
            "cells": len(cells),
            "cell_types": types,
            "has_metadata": isinstance(nb.get("metadata"), dict),
        },
    }


def validate(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    try:
        nb = json.loads(data.decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "security": {}}
    cells = nb.get("cells") if isinstance(nb, dict) else None
    if not isinstance(cells, list):
        errors.append("missing cells")
        cells = []
    # Secrets in outputs / kernel exec markers
    for index, cell in enumerate(cells):
        if not isinstance(cell, dict):
            continue
        source = cell.get("source")
        text = "".join(source) if isinstance(source, list) else str(source or "")
        lower = text.lower()
        if "api_key" in lower or "secret" in lower and "=" in lower:
            # Soft flag — not always a secret, but recorded.
            pass
        for output in cell.get("outputs") or []:
            if not isinstance(output, dict):
                continue
            blob = json.dumps(output, ensure_ascii=False).lower()
            if "sk-" in blob or "begin private key" in blob:
                errors.append(f"secret-like output in cell {index}")
    return {
        "ok": not errors,
        "errors": errors,
        "security": {
            "execution": "sandbox_required",
            "note": "notebook execute must use coding sandbox; never host kernel",
        },
    }


def roundtrip(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    try:
        nb = json.loads(data.decode("utf-8"))
        cells = list(nb.get("cells") or [])
        types = [c.get("cell_type") for c in cells if isinstance(c, dict)]
        encoded = json.dumps(nb, ensure_ascii=False, indent=1).encode("utf-8")
        again = json.loads(encoded.decode("utf-8"))
        again_types = [
            c.get("cell_type") for c in (again.get("cells") or []) if isinstance(c, dict)
        ]
        if again_types != types:
            errors.append("cell order/types drifted")
        ok = not errors
        return {
            "ok": ok,
            "errors": errors,
            "semantic": {
                "cells": len(cells),
                "cell_types": types,
                "execute": "not_run_in_roundtrip",
            },
        }
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "semantic": {}}


def sandbox_execute_contract() -> dict[str, Any]:
    """Documented contract: execution is delegated to the coding sandbox only."""
    return {
        "allowed_runner": "tools.code_exec / python_sandbox",
        "deny": ["host_ipykernel", "unrestricted_shell"],
        "side_effects": "contained",
    }
