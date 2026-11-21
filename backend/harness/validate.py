"""Reject a harness tree that would fail closed at probe time."""
from __future__ import annotations

import re
from pathlib import Path

from .store import ALWAYS_ON, is_pollution_stub, list_rel_files, strip_prompt_meta

_FRONT = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_SCRIPT_REF = re.compile(r"scripts/([A-Za-z0-9_\-]+\.py)")
_BRACE = re.compile(r"\{\{|\{%|%\}|\}\}")
_HOOK_BLOCK = {"", "tests", "artifact"}


def _front(text: str) -> tuple[dict[str, str], str]:
    meta: dict[str, str] = {}
    match = _FRONT.match(text)
    if not match:
        return meta, text
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip().lower()] = value.strip().strip('"').strip("'")
    return meta, text[match.end() :]


def _always_on_text(root: Path) -> str:
    chunks: list[str] = []
    system = root / "system"
    if system.is_dir():
        for path in sorted(system.glob("*.md")):
            chunks.append(path.read_text(encoding="utf-8", errors="replace"))
    for name in ALWAYS_ON:
        path = root / name
        if path.is_file():
            chunks.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def validate_tree(root: Path) -> dict:
    errors: list[str] = []
    root = Path(root)
    if not root.is_dir():
        return {"ok": False, "errors": ["harness directory is missing"]}

    always = _always_on_text(root)
    for name in ("guardrails.md", "memory.md", "tool_guidance.md"):
        path = root / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if _BRACE.search(text):
            errors.append(f"{name} contains template braces")

    system = root / "system"
    if system.is_dir():
        for path in sorted(system.glob("*.md")):
            if ".quarantined." in path.name:
                continue
            rel = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")
            _meta, body = strip_prompt_meta(text)
            route = path.stem
            if is_pollution_stub(route, body):
                errors.append(f"{rel} looks like a one-line stub override")
            if _BRACE.search(body):
                errors.append(f"{rel} contains template braces")

    skills = root / "skills"
    if skills.is_dir():
        for skill in sorted(skills.glob("*/SKILL.md")):
            rel = skill.relative_to(root).as_posix()
            text = skill.read_text(encoding="utf-8", errors="replace")
            meta, _body = _front(text)
            directory = skill.parent.name
            declared = meta.get("name") or ""
            if not declared:
                errors.append(f"{rel} is missing frontmatter name")
            elif declared != directory:
                errors.append(f"{rel} name {declared!r} does not match directory {directory!r}")
            if not meta.get("description"):
                errors.append(f"{rel} is missing frontmatter description")
            if directory not in always:
                errors.append(
                    f"skill {directory} is not named in an always-on file "
                    "(system/*.md, guardrails.md, memory.md, or tool_guidance.md)"
                )

    searchable = always
    if skills.is_dir():
        for skill in skills.glob("*/SKILL.md"):
            searchable += "\n" + skill.read_text(encoding="utf-8", errors="replace")
    for match in _SCRIPT_REF.finditer(searchable):
        name = match.group(1)
        path = root / "scripts" / name
        if not path.is_file():
            errors.append(f"scripts/{name} is referenced but missing")
            continue
        try:
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except SyntaxError as exc:
            errors.append(f"scripts/{name} does not compile: {exc.msg}")

    hooks = root / "hooks"
    if hooks.is_dir():
        import json

        for path in sorted(hooks.glob("*.json")):
            rel = path.relative_to(root).as_posix()
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                errors.append(f"{rel} is not JSON")
                continue
            if not isinstance(data, dict):
                errors.append(f"{rel} must be an object")
                continue
            if not str(data.get("name") or "").strip():
                errors.append(f"{rel} is missing name")
            block = data.get("block_finish_without", "")
            if block not in _HOOK_BLOCK:
                errors.append(f"{rel} block_finish_without must be tests, artifact, or empty")
            repeats = data.get("max_repeats", 0)
            if not isinstance(repeats, int) or repeats < 0:
                errors.append(f"{rel} max_repeats must be a non-negative integer")

    return {"ok": not errors, "errors": errors, "files": list_rel_files(root)}
