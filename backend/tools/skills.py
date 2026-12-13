"""Portable workspace skills: AGENTS.md-style SKILL.md playbooks loaded on demand."""
from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Optional

from config import get_workspace_root

_SKILL_CACHE: dict[str, tuple[tuple, list[dict[str, Any]]]] = {}

SKILL_DIRS = (
    ".agents/skills",
    ".prometheus/skills",
    ".cursor/skills",
    ".claude/skills",
    "skills",
)

_SKILL_FILE_MAX = 16_000


def _read_skill_text(path: Path) -> str | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read(_SKILL_FILE_MAX)
    except OSError:
        return None

_FRONT = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _declared_tool(meta: dict[str, str]) -> str:
    raw = (meta.get("tools") or meta.get("tool") or "").replace("|", ",")
    for part in raw.split(","):
        name = part.strip().lower()
        if name in {"desktop", "coding", "shell", "finance", "google", "browser", "mcp"}:
            return name
    return ""


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    meta: dict[str, str] = {}
    body = text
    m = _FRONT.match(text)
    if m:
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
        body = text[m.end() :]
    return meta, body.strip()


def _app_skill_dir() -> Path:
    frozen_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and frozen_root:
        # Packaged sidecar: prometheus-backend.spec ships .agents/skills inside the bundle.
        # parents[2] of the extracted module is outside the bundle, so no skill was found.
        return Path(frozen_root) / ".agents" / "skills"
    return Path(__file__).resolve().parents[2] / ".agents" / "skills"


_APP_LOCK = threading.Lock()
_APP_CACHE: tuple[str, tuple[int, int], list[dict[str, Any]]] | None = None


def iter_skill_markdown(base: Path) -> list[Path]:
    """SKILL.md one directory down. A symlink directory or junction is not entered."""
    from tools.workspace_io import linked_dir

    found: list[Path] = []
    try:
        entries = list(os.scandir(base))
    except OSError:
        return found
    for entry in entries:
        try:
            if entry.is_symlink() or linked_dir(entry.path) or not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        skill = Path(entry.path) / "SKILL.md"
        try:
            if skill.is_symlink() or not skill.is_file():
                continue
        except OSError:
            continue
        found.append(skill)
    found.sort()
    return found


def _skill_stamp(root: Path) -> tuple[int, int]:
    if not root.is_dir():
        return (0, 0)
    mix = 0
    count = 0
    try:
        paths = iter_skill_markdown(root)
    except OSError:
        return (0, 0)
    for path in paths:
        try:
            st = path.stat()
        except OSError:
            continue
        count += 1
        mix ^= hash((path.parent.name, int(st.st_mtime_ns), int(st.st_size)))
    return (count, mix)


def _enrich_skill_record(record: dict[str, Any], meta: dict[str, str]) -> dict[str, Any]:
    try:
        from ontology.skills_dag import skill_contract_from_meta

        contract = skill_contract_from_meta(
            str(record.get("name") or ""),
            meta,
            tool=str(record.get("tool") or ""),
        )
        record["domain_concepts"] = list(contract.domain_concepts)
        record["inputs"] = list(contract.inputs)
        record["produces"] = list(contract.produces)
        record["actions_used"] = list(contract.actions_used)
        record["requires_state"] = list(contract.requires_state)
        record["verifiers"] = list(contract.verifiers)
        record["contract"] = contract.as_dict()
    except Exception:
        pass
    return record


def _app_skill_records() -> list[dict[str, Any]]:
    """Shipped playbooks. Bodies stay cached until a SKILL.md changes."""
    global _APP_CACHE
    base = _app_skill_dir()
    cache_key = os.path.normcase(str(base))
    stamp = _skill_stamp(base)
    with _APP_LOCK:
        if _APP_CACHE is not None and _APP_CACHE[0] == cache_key and _APP_CACHE[1] == stamp:
            return [dict(item) for item in _APP_CACHE[2]]
    records: list[dict[str, Any]] = []
    if base.is_dir():
        for path in iter_skill_markdown(base):
            text = _read_skill_text(path)
            if text is None:
                continue
            meta, body = _parse_frontmatter(text)
            name = meta.get("name") or path.parent.name
            records.append(
                _enrich_skill_record(
                    {
                        "name": name,
                        "description": meta.get("description") or (body.splitlines()[0] if body else name),
                        "path": f".agents/skills/{path.parent.name}/SKILL.md",
                        "body": body,
                        "tool": _declared_tool(meta),
                    },
                    meta,
                )
            )
    with _APP_LOCK:
        _APP_CACHE = (cache_key, stamp, records)
    return [dict(item) for item in records]


def _merge_app_skills(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Skills shipped with Prometheus, when the linked workspace does not already have that name."""
    seen = {str(item.get("name") or "").lower() for item in found}
    for skill in _app_skill_records():
        name = str(skill.get("name") or "")
        key = name.lower()
        if not key or key in seen:
            continue
        seen.add(key)
        found.append(skill)
    return found


def _workspace_skill_stamp(root: Path) -> tuple[int, int]:
    mix = 0
    count = 0
    for rel in SKILL_DIRS:
        base = root / rel
        if not base.is_dir():
            continue
        from tools.workspace_io import walk_tree

        try:
            paths = [
                Path(dirpath) / name
                for dirpath, _dirnames, filenames in walk_tree(base)
                for name in filenames
                if name == "SKILL.md"
            ]
        except OSError:
            continue
        for path in paths:
            try:
                st = path.stat()
            except OSError:
                continue
            count += 1
            rel_key = str(path.relative_to(root)).replace("\\", "/").lower()
            mix ^= hash((rel_key, int(st.st_mtime_ns), int(st.st_size)))
    return (count, mix)


def _catalog_stamp(root: Path) -> tuple:
    """Workspace, shipped, and harness playbooks. Any changed file misses the cache."""
    app = _skill_stamp(_app_skill_dir())
    try:
        from harness.store import _skill_tree_stamp, active_root

        harness = _skill_tree_stamp(active_root() / "skills")
    except Exception:
        harness = (0, 0)
    return (_workspace_skill_stamp(root), app, harness)


def discover_skills(workspace_root: Optional[str] = None, max_skills: int = 40) -> list[dict[str, Any]]:
    raw = (workspace_root or get_workspace_root() or "").strip()
    if not raw:
        try:
            from harness.store import harness_skill_records

            return _merge_app_skills(list(harness_skill_records()))
        except Exception:
            return _merge_app_skills([])
    root = Path(raw)
    if root.is_dir():
        cache_key = f"{os.path.normcase(str(root))}|{int(max_skills)}"
        stamp = _catalog_stamp(root)
        hit = _SKILL_CACHE.get(cache_key)
        if hit is not None and hit[0] == stamp:
            return [dict(item) for item in hit[1]]
    if not root.is_dir():
        try:
            from harness.store import harness_skill_records

            return _merge_app_skills(list(harness_skill_records()))
        except Exception:
            return _merge_app_skills([])
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rel in SKILL_DIRS:
        base = root / rel
        if not base.is_dir():
            continue
        from tools.workspace_io import walk_tree

        for dirpath, _dirnames, filenames in walk_tree(base):
            for filename in filenames:
                if filename != "SKILL.md":
                    continue
                path = Path(dirpath) / filename
                text = _read_skill_text(path)
                if text is None:
                    continue
                meta, body = _parse_frontmatter(text)
                skill_name = meta.get("name") or path.parent.name
                key = skill_name.lower()
                if key in seen:
                    continue
                seen.add(key)
                declared = _declared_tool(meta)
                found.append(
                    _enrich_skill_record(
                        {
                            "name": skill_name,
                            "description": meta.get("description") or (body.splitlines()[0] if body else skill_name),
                            "path": str(path.relative_to(root)).replace("\\", "/"),
                            "body": body,
                            "tool": declared,
                        },
                        meta,
                    )
                )
            if len(found) >= max_skills:
                break
        if len(found) >= max_skills:
            break
    try:
        from harness.store import harness_skill_records

        for skill in harness_skill_records():
            key = str(skill.get("name") or "").lower()
            if not key or key in seen:
                continue
            seen.add(key)
            found.append(skill)
    except Exception:
        pass
    found = _merge_app_skills(found)
    plugin = next((item for item in found if str(item.get("name") or "").lower() == "plugin-task"), None)
    if plugin and len(found) > max_skills:
        rest = [item for item in found if item is not plugin]
        found = [plugin, *rest[: max_skills - 1]]
    elif len(found) > max_skills:
        found = found[:max_skills]
    _SKILL_CACHE[cache_key] = (stamp, found)
    while len(_SKILL_CACHE) > 8:
        _SKILL_CACHE.pop(next(iter(_SKILL_CACHE)))
    return [dict(item) for item in found]


def catalog_text(skills: list[dict[str, Any]]) -> str:
    if not skills:
        return ""
    lines = ["WORKSPACE SKILLS (load only when relevant; user can /skill-name):"]
    for s in skills:
        lines.append(f"- /{s['name']}: {s['description'][:160]}")
    return "\n".join(lines)


def select_skills(skills: list[dict[str, Any]], message: str, *, max_full: int = 2) -> list[dict[str, Any]]:
    msg = (message or "").lower()
    if not msg or not skills:
        return []
    prepared: list[tuple[dict[str, Any], str, list[str], list[str]]] = []
    frequency: dict[str, int] = {}
    for s in skills:
        name = str(s.get("name") or "").lower()
        desc = str(s.get("description") or "").lower()
        words = [w for w in re.findall(r"[a-z0-9]{4,}", desc) if w not in {"this", "that", "with", "from"}]
        concepts = [
            str(c).strip().lower().replace("_", " ")
            for c in (s.get("domain_concepts") or [])
            if str(c).strip()
        ]
        prepared.append((s, name, words, concepts))
        for word in set(words):
            frequency[word] = frequency.get(word, 0) + 1
    scored: list[tuple[int, dict[str, Any]]] = []
    for s, name, words, concepts in prepared:
        score = 0
        if f"/{name}" in msg or f"skill {name}" in msg or f"use {name}" in msg:
            score += 10
        if name and name in msg.replace("-", " "):
            score += 4
        for word in words:
            if word not in msg:
                continue
            # A word that only this playbook uses (docx, pptx) beats a shared verb such as "write".
            score += 3 if frequency.get(word) == 1 else 1
        for concept in concepts:
            if len(concept) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(concept)}(?![a-z0-9])", msg):
                score += 2
        if score:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:max_full]]


def format_selected(selected: list[dict[str, Any]], max_chars: int = 3500) -> str:
    if not selected:
        return ""
    parts = ["ACTIVE SKILLS (follow these playbooks):"]
    used = 0
    for s in selected:
        block = f"### /{s['name']}\n{s['body']}"
        if used + len(block) > max_chars:
            remain = max_chars - used - 20
            if remain > 200:
                parts.append(block[:remain] + "\n…")
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def skills_for_prompt(message: str, workspace_root: Optional[str] = None) -> str:
    skills = discover_skills(workspace_root)
    if not skills:
        return ""
    cat = catalog_text(skills)
    full = format_selected(select_skills(skills, message))
    return "\n\n".join(p for p in (cat, full) if p)


_BRIEF_MARKERS = (
    "\n\nWORKSPACE SKILLS (",
    "\n\nACTIVE SKILLS (",
    "\n\nYou are a subagent.",
)


_HARNESS_REQUEST = "User request:\n"


def display_goal(goal: str) -> str:
    """The user's goal without the skill catalog a subagent brief appends (QA-16),
    and without the "Coding harness:" context block placed in front of it (QA-19)."""
    text = goal or ""
    if text.lstrip().startswith("Coding harness:") and _HARNESS_REQUEST in text:
        text = text.split(_HARNESS_REQUEST, 1)[1]
    cut = len(text)
    for marker in _BRIEF_MARKERS:
        idx = text.find(marker)
        if idx != -1:
            cut = min(cut, idx)
    return text[:cut].strip()
