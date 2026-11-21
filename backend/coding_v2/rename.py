"""Rename one identifier through the patch journal.

Every changed Python file is one apply. A conflict rolls that apply back.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_SKIP_DIRS = frozenset({".git", "node_modules", ".prometheus"})
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def rename_identifier(
    root: str | Path,
    old: str,
    new: str,
    *,
    live_write: bool = False,
) -> dict[str, Any]:
    """Replace `old` with `new` on word boundaries, then commit those files together.

    `live_write` false plans the edit and does not touch disk. Ask, Plan, and
    Architect pass false. A conflict restores every file this call already committed.
    """
    base = _workspace(root)
    previous = str(old or "")
    updated = str(new or "")
    if base is None or not _IDENT.fullmatch(previous) or not _IDENT.fullmatch(updated):
        return {"ok": False, "status": "rejected", "paths": [], "rollback_ids": []}
    if previous == updated:
        return {"ok": True, "status": "noop", "paths": [], "rollback_ids": []}
    pattern = re.compile(rf"\b{re.escape(previous)}\b")
    items: list[dict[str, Any]] = []
    paths: list[str] = []
    for path in _python_files(base):
        try:
            original = path.read_bytes()
        except OSError:
            continue
        try:
            text = original.decode("utf-8")
        except UnicodeError:
            continue
        replaced = pattern.sub(updated, text)
        if replaced == text:
            continue
        rel = path.relative_to(base).as_posix()
        paths.append(rel)
        items.append(
            {
                "path": rel,
                "new_bytes": replaced.encode("utf-8"),
                "expected_hash": _sha256(original),
            }
        )
    if not items:
        return {"ok": True, "status": "noop", "paths": [], "rollback_ids": []}
    if live_write:
        from agents.execution_policy import get_run_mode

        if str(get_run_mode() or "").strip().lower() == "draft":
            live_write = False
    if not live_write:
        return {"ok": True, "status": "preview", "paths": paths, "rollback_ids": []}
    from coding_v2.patches import apply_files

    applied = apply_files(base, items, live_write=True)
    return {
        "ok": bool(applied.get("ok")),
        "status": str(applied.get("status") or "failed"),
        "path": str(applied.get("path") or ""),
        "paths": list(applied.get("paths") or []),
        "rollback_ids": list(applied.get("rollback_ids") or []),
        "proposal": applied.get("proposal"),
        "commit_result": applied.get("commit_result"),
    }


def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _workspace(root: str | Path) -> Path | None:
    try:
        base = Path(root).expanduser().resolve()
    except OSError:
        return None
    if not base.is_dir():
        return None
    return base


def _inside(root: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _python_files(root: Path) -> list[Path]:
    found: list[Path] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in _SKIP_DIRS:
                        continue
                    child = Path(entry.path)
                    if not _inside(root, child):
                        continue
                    stack.append(child)
                    continue
                if not entry.name.endswith(".py") or not entry.is_file(follow_symlinks=False):
                    continue
                path = Path(entry.path)
                if not _inside(root, path):
                    continue
                found.append(path)
            except OSError:
                continue
    found.sort()
    return found
