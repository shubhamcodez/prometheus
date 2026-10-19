"""SKILL.md load/save with YAML frontmatter (Claude / Grok / Cursor format)."""
from __future__ import annotations

import re
from typing import Any

import yaml

from .store import skills_dir, slugify, _atomic_write_text

_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
MAX_SKILLS = 20
MAX_SKILL_CHARS = 64_000


def parse_skill_md(text: str) -> tuple[dict[str, Any], str]:
    raw = text or ""
    meta: dict[str, Any] = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            loaded = yaml.safe_load(parts[1]) or {}
            if isinstance(loaded, dict):
                meta = loaded
            body = parts[2].lstrip("\n")
    return meta, body


def render_skill_md(meta: dict[str, Any], body: str) -> str:
    front = yaml.safe_dump(meta, default_flow_style=False, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{front}\n---\n\n{(body or '').strip()}\n"


def _skill_summary(slug: str, text: str) -> dict[str, Any]:
    meta, body = parse_skill_md(text)
    name = slugify(str(meta.get("name") or slug), fallback=slug)
    desc = str(meta.get("description") or "").strip()
    if not desc:
        for line in body.splitlines():
            t = line.strip()
            if t and not t.startswith("#"):
                desc = t[:300]
                break
    when = str(meta.get("when-to-use") or meta.get("when_to_use") or "").strip()
    allowed = meta.get("allowed-tools") or meta.get("allowed_tools") or []
    if isinstance(allowed, str):
        allowed = [x.strip() for x in re.split(r"[\s,]+", allowed) if x.strip()]
    if not isinstance(allowed, list):
        allowed = []
    return {
        "id": slug,
        "name": name,
        "description": desc[:1024],
        "when_to_use": when[:500],
        "allowed_tools": [str(x) for x in allowed],
        "body": body,
        "content": text,
    }


def list_skills(agent_id: str) -> list[dict[str, Any]]:
    root = skills_dir(agent_id)
    out: list[dict[str, Any]] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        skill_file = child / "SKILL.md" if child.is_dir() else None
        if child.is_file() and child.name.lower() == "skill.md":
            skill_file = child
            slug = child.parent.name
        elif child.is_dir():
            slug = child.name
        else:
            continue
        if skill_file is None or not skill_file.exists():
            continue
        try:
            text = skill_file.read_text(encoding="utf-8")
        except OSError:
            continue
        out.append(_skill_summary(slug, text))
    return out


def get_skill(agent_id: str, skill_id: str) -> dict[str, Any]:
    slug = slugify(skill_id)
    path = skills_dir(agent_id) / slug / "SKILL.md"
    if not path.exists():
        raise FileNotFoundError(skill_id)
    return _skill_summary(slug, path.read_text(encoding="utf-8"))


def upsert_skill(agent_id: str, *, name: str, description: str, body: str, skill_id: str | None = None) -> dict[str, Any]:
    existing = list_skills(agent_id)
    slug = slugify(skill_id or name)
    if not _NAME_RE.match(slug):
        raise ValueError("Skill name must be lowercase letters, digits, and hyphens (2–64 characters).")
    if not any(s["id"] == slug for s in existing) and len(existing) >= MAX_SKILLS:
        raise ValueError(f"At most {MAX_SKILLS} skills per agent.")
    desc = (description or "").strip()
    if not desc:
        raise ValueError("A skill needs a description that says what it does and when to use it.")
    meta = {
        "name": slug,
        "description": desc[:1024],
    }
    text = render_skill_md(meta, body or "")
    if len(text) > MAX_SKILL_CHARS:
        raise ValueError("Skill is too large.")
    path = skills_dir(agent_id) / slug / "SKILL.md"
    _atomic_write_text(path, text)
    return get_skill(agent_id, slug)


def delete_skill(agent_id: str, skill_id: str) -> bool:
    slug = slugify(skill_id)
    folder = skills_dir(agent_id) / slug
    path = folder / "SKILL.md"
    if not path.exists():
        return False
    try:
        path.unlink()
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    except OSError:
        return False
    return True


def matching_skills(skills: list[dict[str, Any]], message: str, *, force_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Progressive disclosure: return skills whose metadata matches the current task."""
    msg = (message or "").lower()
    forced = {slugify(x) for x in (force_ids or []) if x}
    scored: list[tuple[int, dict[str, Any]]] = []
    msg_words = set(re.findall(r"[a-z0-9]{3,}", msg))
    for skill in skills:
        sid = skill.get("id") or ""
        if sid in forced:
            scored.append((100, skill))
            continue
        hay = " ".join(
            [
                str(skill.get("name") or ""),
                str(skill.get("description") or ""),
                str(skill.get("when_to_use") or ""),
            ]
        ).lower()
        hay_words = set(re.findall(r"[a-z0-9]{3,}", hay))
        name = str(skill.get("name") or "").replace("-", " ")
        score = 0
        if name and name in msg:
            score += 8
        if sid.replace("-", " ") in msg:
            score += 6
        overlap = hay_words & msg_words
        score += min(6, len(overlap))
        long_hits = [w for w in hay_words if len(w) > 5 and w in msg]
        score += min(4, len(long_hits))
        if score >= 3:
            scored.append((score, skill))
    scored.sort(key=lambda x: -x[0])
    # Always keep the role playbook at a low priority if nothing else matched
    picked = [s for _, s in scored[:3]]
    if not picked:
        for skill in skills:
            if skill.get("id") == "role-playbook":
                return [skill]
    return picked
