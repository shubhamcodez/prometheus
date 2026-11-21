"""XLSX adapter — formulas/security/reopen; dangerous formulas fail closed."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any

from artifacts.security import inspect_zip_security

_DANGEROUS = re.compile(
    r"(?i)\b(?:CMD|DDE|EXEC|CALL|REGISTER|WEBSERVICE|FILTERXML|IMPORTXML|RTD)\s*\(|CMD\s*\|"
)


def inspect(path: str | Path, data: bytes) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [info.filename.replace("\\", "/") for info in archive.infolist()]
    except zipfile.BadZipFile as exc:
        return {"ok": False, "errors": [str(exc)], "structure": {}}
    sheets = [name for name in names if name.startswith("xl/worksheets/sheet")]
    ok = "xl/workbook.xml" in names and bool(sheets)
    errors = []
    if "xl/workbook.xml" not in names:
        errors.append("missing xl/workbook.xml")
    if not sheets:
        errors.append("missing worksheets")
    return {
        "ok": ok,
        "errors": errors,
        "structure": {
            "sheets": len(sheets),
            "has_workbook": "xl/workbook.xml" in names,
            "has_shared_strings": "xl/sharedStrings.xml" in names,
        },
    }


def validate(path: str | Path, data: bytes) -> dict[str, Any]:
    sec = inspect_zip_security(path, data)
    errors = list(sec.get("errors") or [])
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [info.filename.replace("\\", "/") for info in archive.infolist()]
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                errors.append("macros denied")
            if any("externalLinks/" in name for name in names):
                errors.append("external workbook links denied")
            for name in names:
                if not name.startswith("xl/worksheets/"):
                    continue
                try:
                    text = archive.read(name).decode("utf-8", errors="ignore")
                except Exception:
                    continue
                if _DANGEROUS.search(text):
                    errors.append(f"dangerous formula in {name}")
    except zipfile.BadZipFile:
        errors.append("corrupt zip")
    return {"ok": not errors, "errors": errors, "security": sec}


def roundtrip(path: str | Path, data: bytes) -> dict[str, Any]:
    errors: list[str] = []
    formulas: list[str] = []
    try:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), data_only=False)
        sheet_names = list(wb.sheetnames)
        for sheet in wb.worksheets:
            for row in sheet.iter_rows():
                for cell in row:
                    value = cell.value
                    if isinstance(value, str) and value.startswith("="):
                        formulas.append(value)
                        if _DANGEROUS.search(value):
                            errors.append(f"dangerous formula: {value[:80]}")
        out = io.BytesIO()
        wb.save(out)
        again = load_workbook(io.BytesIO(out.getvalue()), data_only=False)
        if list(again.sheetnames) != sheet_names:
            errors.append("sheet names drifted after roundtrip")
        ok = not errors
    except Exception as exc:
        ok = False
        errors.append(f"roundtrip failed: {type(exc).__name__}: {exc}")
    return {
        "ok": ok and not errors,
        "errors": errors,
        "semantic": {"formulas": len(formulas), "reopen": ok},
    }
