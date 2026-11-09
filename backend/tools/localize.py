"""Cheap deterministic localization — Agentless-style, no extra LLM call."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from tools.file_grep import grep_files
from tools.git_history import recent_touched_files
from tools.overlay_workspace import OverlayWorkspace

_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "when",
        "should",
        "would",
        "could",
        "file",
        "code",
        "function",
        "please",
        "fix",
        "bug",
        "issue",
        "error",
        "test",
        "tests",
        "add",
        "update",
        "change",
        "implement",
    }
)


_DOC_SUFFIXES = (".md", ".rst", ".txt")
_PATH_SUFFIX = re.compile(r"\.(?:py|ts|tsx|js|jsx|go|rs|java|md)$", re.I)


def extract_needles(goal: str, limit: int = 8) -> list[str]:
    text = goal or ""
    idents = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text)
    paths = re.findall(r"[\w./\\-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|md)", text)
    scored: list[str] = []
    for p in paths:
        scored.append(p.replace("\\", "/"))
    seen = set(scored)
    for tok in idents:
        low = tok.lower()
        if low in _STOP or low in seen:
            continue
        seen.add(low)
        scored.append(tok)
        if len(scored) >= limit:
            break
    return scored[:limit]


def _is_doc(rel: str) -> bool:
    low = (rel or "").lower()
    if not low.endswith(_DOC_SUFFIXES):
        return False
    return "test" not in low


def _looks_like_path(needle: str) -> bool:
    return bool(_PATH_SUFFIX.search(needle or ""))


def _to_rel(root: Path, raw: str) -> str:
    """Workspace-relative posix path. Empty when the hit is not under root.

    Grep engines disagree on case and slash direction. A string prefix check
    then kept the absolute path, and read_file cannot open that.
    """
    text = (raw or "").strip().strip("\ufeff")
    if text.startswith("\\\\?\\"):
        text = text[4:]
    if not text:
        return ""
    base = root.resolve()
    candidate = Path(text)
    try:
        if not candidate.is_absolute():
            candidate = (base / candidate).resolve()
        else:
            candidate = candidate.resolve()
        return candidate.relative_to(base).as_posix()
    except (OSError, ValueError):
        root_s = base.as_posix().casefold()
        posix = text.replace("\\", "/")
        folded = posix.casefold()
        prefix = root_s + "/"
        if folded.startswith(prefix):
            return posix[len(prefix) :]
        return ""


def localize(workspace: OverlayWorkspace, goal: str, *, max_files: int = 8) -> dict[str, Any]:
    needles = extract_needles(goal)
    hits: Counter[str] = Counter()
    snippets: dict[str, list[str]] = {}
    seen_pair: set[tuple[str, str]] = set()
    root = workspace.root.resolve()
    for needle in needles:
        if _looks_like_path(needle):
            rel_n = needle.replace("\\", "/").lstrip("./")
            if (root / rel_n).is_file() and not _is_doc(rel_n):
                hits[rel_n] += 8
            else:
                name = Path(rel_n).name
                for rel in workspace.list_rel_paths(max_files=400):
                    if Path(rel).name == name and not _is_doc(rel):
                        hits[rel] += 8
                        break
        result = grep_files(root, needle, max_results=40, fixed_string=True, ignore_case=True)
        if not result.get("ok"):
            continue
        weight = 2
        for m in result.get("matches") or []:
            rel = _to_rel(root, str(m.get("path") or ""))
            if not rel or _is_doc(rel):
                continue
            key = (rel, needle.casefold())
            if key in seen_pair:
                continue
            seen_pair.add(key)
            hits[rel] += weight
            snippets.setdefault(rel, [])
            if len(snippets[rel]) < 3:
                snippets[rel].append(f"{m.get('line')}: {(m.get('snippet') or '')[:160]}")
    if len(hits) < max_files:
        for rel in recent_touched_files(root, limit=6):
            if _is_doc(rel) or rel in hits:
                continue
            hits[rel] += 1
            if len(hits) >= max_files:
                break
    ranked = [p for p, _ in hits.most_common(max_files)]
    if not ranked:
        ranked = [p for p in workspace.list_rel_paths(max_files=40) if p.endswith(".py")][:max_files]
    return {
        "ok": True,
        "needles": needles,
        "files": ranked,
        "scores": {path: int(hits[path]) for path in ranked},
        "snippets": {k: snippets.get(k, []) for k in ranked},
    }
