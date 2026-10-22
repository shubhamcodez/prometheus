"""Load project instruction files (PROMETHEUS.md / AGENTS.md / CLAUDE.md) into context."""
from __future__ import annotations

import stat
from pathlib import Path

from config import get_workspace_root

_RULES_CACHE: dict[tuple[str, int], tuple[tuple[tuple[int, int], ...], str]] = {}

_RULE_NAMES = (
    "PROMETHEUS.md",
    "AGENTS.md",
    "CLAUDE.md",
    ".prometheus/rules.md",
    ".prometheus/PROMETHEUS.md",
    ".prometheus/architect-proposal.md",
)


def _file_stamp(path: Path) -> tuple[int, int]:
    """mtime and size for a regular file. Symlinks and missing paths stay unread."""
    try:
        st = path.stat(follow_symlinks=False)
    except OSError:
        return (0, 0)
    if not stat.S_ISREG(st.st_mode):
        return (0, 0)
    return (int(st.st_mtime_ns), int(st.st_size))


def load_project_rules(max_chars: int = 8000, workspace_root: str | None = None) -> str:
    raw = (workspace_root or get_workspace_root() or "").strip()
    if not raw:
        return ""
    root = Path(raw)
    if not root.is_dir():
        return ""
    stamps = tuple(_file_stamp(root / name) for name in _RULE_NAMES)
    cache_key = (raw, int(max_chars))
    cached = _RULES_CACHE.get(cache_key)
    if cached is not None and cached[0] == stamps:
        return cached[1]
    chunks: list[str] = []
    used = 0
    for name, stamp in zip(_RULE_NAMES, stamps):
        if stamp == (0, 0):
            continue
        p = root / name
        try:
            with p.open("r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(max(1, max_chars)).strip()
                more = bool(handle.read(1))
        except OSError:
            continue
        if not text:
            continue
        if more:
            text += "\n…"
        block = f"### {name}\n{text}"
        if used + len(block) > max_chars:
            remain = max_chars - used - 20
            if remain > 200:
                chunks.append(block[:remain] + "\n…")
            break
        chunks.append(block)
        used += len(block)
    if not chunks:
        text = ""
    else:
        text = "PROJECT RULES (authoritative; follow these):\n\n" + "\n\n".join(chunks)
    _RULES_CACHE[cache_key] = (stamps, text)
    while len(_RULES_CACHE) > 8:
        _RULES_CACHE.pop(next(iter(_RULES_CACHE)))
    return text
