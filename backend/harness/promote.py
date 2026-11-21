"""Copy only helped, reusable components into the shared harness."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from .store import safe_join
from .validate import validate_tree

_HARNESS_FILE = re.compile(
    r"^(?:guardrails|memory|tool_guidance)\.md$"
    r"|^system/[A-Za-z0-9_-]+\.md$"
    r"|^skills/[A-Za-z0-9_-]+/SKILL\.md$"
    r"|^scripts/[A-Za-z0-9_-]+\.py$"
    r"|^hooks/[A-Za-z0-9_-]+\.json$"
    r"|^subagents/[A-Za-z0-9_-]+\.md$"
)

_TASK_MARKERS = (
    "in this workspace",
    "this task",
    "this matter",
    "this chat",
    "this file only",
)


def is_task_fact(row: dict, experience: dict | None) -> bool:
    if row.get("task_specific") is True:
        return True
    parts = [
        str(row.get("change") or ""),
        str(row.get("observed") or ""),
        str(row.get("component") or ""),
    ]
    if experience:
        parts.append(str(experience.get("cue") or ""))
        parts.append(str(experience.get("lesson") or ""))
    blob = " ".join(parts).lower()
    if str(row.get("component") or "").replace("\\", "/").endswith("memory.md"):
        return any(marker in blob for marker in _TASK_MARKERS)
    return any(marker in str(row.get("change") or "").lower() for marker in _TASK_MARKERS)


def promote_rows(
    shared: Path,
    adopted: Path,
    rows: list[dict],
    experience: dict | None = None,
    *,
    human_approved: bool = False,
    approved_by: str | None = None,
) -> dict:
    """Write helped reusable files. Confounded, hurt, and task facts stay out.

    F30: shared harness mutation requires an explicit human approval. Model
    ``helped`` verdicts alone must not rewrite production prompts.
    """
    if not human_approved or not str(approved_by or "").strip():
        return {
            "promoted": [],
            "skipped": [
                {
                    "component": "*",
                    "reason": "human approval required (F30); offline candidate only",
                }
            ],
        }

    promoted: list[str] = []
    skipped: list[dict] = []
    backups: dict[str, str | None] = {}
    shared.mkdir(parents=True, exist_ok=True)

    def restore() -> None:
        for rel, previous in backups.items():
            dest = shared / rel
            if previous is None:
                if dest.is_file():
                    dest.unlink()
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(previous, encoding="utf-8")

    for row in rows or []:
        verdict = str(row.get("verdict") or "").strip().lower()
        rel = str(row.get("component") or "").replace("\\", "/").strip().lstrip("/")
        if verdict != "helped":
            skipped.append({**row, "reason": verdict or "missing verdict"})
            continue
        if not rel:
            skipped.append({**row, "reason": "missing component"})
            continue
        if _HARNESS_FILE.fullmatch(rel) is None:
            skipped.append({**row, "reason": "not a shared harness file"})
            continue
        if is_task_fact(row, experience):
            skipped.append({**row, "reason": "task-specific"})
            continue
        try:
            src = safe_join(adopted, rel)
            dest = safe_join(shared, rel)
        except ValueError as exc:
            skipped.append({**row, "reason": str(exc)})
            continue
        if not src.is_file():
            skipped.append({**row, "reason": "component missing from adopted tree"})
            continue
        backups[rel] = dest.read_text(encoding="utf-8") if dest.is_file() else None
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        promoted.append(rel)

    if promoted:
        check = validate_tree(shared)
        if not check["ok"]:
            restore()
            return {
                "promoted": [],
                "skipped": skipped + [{"component": ",".join(promoted), "reason": "; ".join(check["errors"])}],
            }
    return {"promoted": promoted, "skipped": skipped}
