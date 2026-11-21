"""Declarative tool-loop hooks. The model cannot skip these by ignoring prose."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from .store import active_root


def load_hooks(root: Optional[Path] = None) -> list[dict[str, Any]]:
    base = (root or active_root()) / "hooks"
    if not base.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for path in sorted(base.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("name"):
            found.append(data)
    return found


def consult(
    tool: str,
    result: dict[str, Any],
    counts: dict[str, int],
    *,
    tests_passed: Optional[bool] = None,
    writes: int = 0,
    root: Optional[Path] = None,
) -> dict[str, Any]:
    """Return hint text and whether this tool call must be refused."""
    counts[tool] = counts.get(tool, 0) + 1
    blob = json.dumps(result, ensure_ascii=False, default=str)
    hints: list[str] = []
    block = False
    for hook in load_hooks(root):
        match_tool = str(hook.get("match_tool") or "").strip()
        if match_tool and match_tool != tool:
            continue
        match_error = str(hook.get("match_error") or "").strip()
        if match_error and match_error not in blob:
            continue
        repeats = int(hook.get("max_repeats") or 0)
        hint = str(hook.get("append_hint") or "").strip()
        if repeats and counts[tool] > repeats:
            if hint:
                hints.append(hint)
            if tool == "finish":
                block = True
        need = str(hook.get("block_finish_without") or "").strip()
        if tool == "finish" and need == "tests" and tests_passed is not True:
            block = True
            hints.append(hint or "finish blocked: tests have not passed")
        if tool == "finish" and need == "artifact" and writes <= 0:
            block = True
            hints.append(hint or "finish blocked: no artifact was written")
    return {"hint": " ".join(hints).strip(), "block": block}
