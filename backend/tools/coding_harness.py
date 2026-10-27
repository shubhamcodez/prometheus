"""Coding-mode harness context.

The file open in the editor is part of the turn. A named file is located
with a path match and a grep before the agent edits it.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

_EDIT = re.compile(
    r"\b(?:fix|edit|change|update|rewrite|implement|refactor|delete|remove|rename|add|write|set|make)\b",
    re.IGNORECASE,
)
_WORK = re.compile(r"\b(?:train|run|plot|debug|test|refactor)\b", re.IGNORECASE)
_THIS_FILE = re.compile(r"\b(?:this file|open file|current file|the editor|middle window)\b", re.IGNORECASE)
_NAME = re.compile(
    r"[\w./\\-]+\.(?:py|pyi|md|txt|pdf|docx|pptx|xlsx|png|jpe?g|gif|webp|bmp|js|jsx|ts|tsx|json|toml|yml|yaml|csv|html|css|ipynb|rs|go|c|h|cpp)\b",
    re.IGNORECASE,
)
_TEXT_CAP = 12_000
_SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    "target",
}


def normalize_active_file(raw: Any) -> Optional[dict[str, Any]]:
    """The open editor tab, capped, or None."""
    if not isinstance(raw, dict):
        return None
    path = str(raw.get("path") or "").replace("\\", "/").strip().lstrip("/")
    if not path or path.startswith("..") or "/../" in f"/{path}/":
        return None
    parts = [part for part in path.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        return None
    path = "/".join(parts)
    if not path:
        return None
    kind = str(raw.get("kind") or "text").strip().lower()
    if kind not in ("text", "image"):
        kind = "text"
    text = raw.get("text")
    if not isinstance(text, str):
        text = ""
    truncated = len(text) > _TEXT_CAP
    if truncated:
        text = text[:_TEXT_CAP]
    return {
        "path": path,
        "kind": kind,
        "dirty": bool(raw.get("dirty")),
        "text": text,
        "truncated": truncated,
    }


def coding_mode_routes_to_agent(message: str) -> bool:
    """True when coding mode should run the harness instead of a plain chat reply."""
    from tools.workspace_read import workspace_read_kind

    text = (message or "").strip()
    if not text or workspace_read_kind(text):
        return False
    if _EDIT.search(text) or _WORK.search(text) or _THIS_FILE.search(text):
        return True
    return bool(mention_tokens(text))


def mention_tokens(message: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _NAME.finditer(message or ""):
        token = match.group(0).replace("\\", "/").lstrip("./")
        key = token.casefold()
        if key in seen:
            continue
        seen.add(key)
        found.append(token)
    return found


def active_file_block(active: Optional[dict[str, Any]]) -> str:
    file = normalize_active_file(active)
    if not file:
        return ""
    state = "unsaved editor buffer" if file.get("dirty") else "saved"
    lines = [
        "Open editor file. This is the file in the middle window. Edit it when the user says this file or does not name another.",
        f"Path: {file['path']}",
        f"Kind: {file['kind']} ({state})",
    ]
    if file.get("truncated"):
        lines.append("The buffer below is truncated.")
    if file["kind"] == "image":
        lines.append("This is an image. read_file describes it. edit_image stamps text onto it.")
        if file.get("text"):
            lines.append(str(file["text"]))
    elif file.get("text"):
        lines.append("Buffer:")
        lines.append(str(file["text"]))
    return "\n".join(lines)


def locate_mentions(message: str, root: str | Path | None) -> list[dict[str, Any]]:
    """Path match, then grep, for every filename the user wrote."""
    tokens = mention_tokens(message)
    if not tokens:
        return []
    try:
        base = Path(root or "").expanduser().resolve()
    except OSError:
        return []
    if not base.is_dir():
        return []
    files = _walk(base)
    from tools.file_grep import grep_files

    hits: list[dict[str, Any]] = []
    for token in tokens:
        base_name = token.split("/")[-1]
        paths = [
            rel
            for rel in files
            if rel.casefold() == token.casefold() or rel.split("/")[-1].casefold() == base_name.casefold()
        ]
        needle = base_name if len(base_name) >= 3 else token
        snippets: list[str] = []
        via = "path" if paths else ""
        try:
            found = grep_files(base, Path(needle).stem if "." in needle else needle, max_results=6)
        except Exception:
            found = {}
        for match in (found.get("matches") or [])[:4]:
            abs_path = str(match.get("path") or "")
            try:
                rel = str(Path(abs_path).resolve().relative_to(base)).replace("\\", "/")
            except (OSError, ValueError):
                rel = Path(abs_path).name
            if rel and rel not in paths:
                paths.append(rel)
                via = via or "grep"
            snippet = str(match.get("snippet") or "").strip()
            if snippet:
                snippets.append(f"{rel}:{match.get('line')}: {snippet[:160]}")
        if not paths:
            continue
        hits.append(
            {
                "token": token,
                "path": paths[0],
                "paths": paths[:8],
                "via": via or "grep",
                "snippets": snippets[:4],
            }
        )
    return hits


def harness_context(message: str, active: Any = None, root: str | Path | None = None) -> str:
    parts: list[str] = []
    opened = active_file_block(normalize_active_file(active))
    if opened:
        parts.append(opened)
    mentions = locate_mentions(message, root)
    if mentions:
        lines = ["Mentioned files. Located by filename and grep. Read these, then edit the one the user asked to change."]
        for item in mentions:
            extra = ""
            if len(item["paths"]) > 1:
                extra = " also " + ", ".join(item["paths"][1:4])
            lines.append(f"- {item['path']} ({item['via']}) from {item['token']}{extra}")
            lines.extend(f"  {snip}" for snip in item["snippets"])
        parts.append("\n".join(lines))
    if not parts:
        return ""
    return (
        "Coding harness:\n"
        + "\n\n".join(parts)
        + "\n\nEdit only when the user asked to change something. A question is read-only."
    )


def seed_open_buffer(workspace, active: Any) -> None:
    """A dirty editor buffer is the text the patch must see."""
    file = normalize_active_file(active)
    if not file or not file.get("dirty") or file.get("kind") == "image" or not file.get("text"):
        return
    try:
        workspace.write(file["path"], file["text"])
    except Exception:
        return


_QUOTED = re.compile(
    r"(?:replace|change)\s+([`'\"])(.+?)\1\s+(?:to|with)\s+([`'\"])(.+?)\3",
    re.IGNORECASE | re.DOTALL,
)
_SET = re.compile(r"\bset\s+([A-Za-z_][\w]*)\s+to\s+([^\s,;]+)", re.IGNORECASE)
_SWAP = re.compile(r"\b(?:change|replace)\s+(\S+)\s+(?:to|with)\s+(\S+)", re.IGNORECASE)
_STAMP = re.compile(
    r"\b(?:stamp|label)\s+([`'\"])(.+?)\1\s+(?:on|onto)\b|\b(?:stamp|label)\s+(\S+)\s+(?:on|onto)\b",
    re.IGNORECASE,
)
_TEXT_SUFFIXES = {
    ".py",
    ".pyi",
    ".md",
    ".txt",
    ".json",
    ".toml",
    ".yml",
    ".yaml",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".css",
    ".html",
    ".csv",
    ".rs",
    ".go",
    ".c",
    ".h",
    ".cpp",
    ".ipynb",
}


def parse_direct_edit(message: str) -> Optional[dict[str, str]]:
    """A concrete replace, assignment, or image stamp. Anything vaguer stays with the model."""
    text = (message or "").strip()
    if not text:
        return None
    stamp = _STAMP.search(text)
    if stamp:
        label = stamp.group(2) or stamp.group(3) or ""
        return {"kind": "stamp", "text": label.strip()}
    quoted = _QUOTED.search(text)
    if quoted:
        return {"kind": "replace", "old": quoted.group(2), "new": quoted.group(4)}
    assign = _SET.search(text)
    if assign:
        return {"kind": "assign", "name": assign.group(1), "value": assign.group(2).strip("`'\"")}
    swap = _SWAP.search(text)
    if swap:
        old, new = swap.group(1).strip("`'\""), swap.group(2).strip("`'\",.")
        if old.casefold() in {"the", "this", "that", "a", "an", "file", "it"}:
            return None
        if not re.search(r"[\d_.=]|[A-Za-z]\w*", old):
            return None
        return {"kind": "replace", "old": old, "new": new}
    return None


def direct_edit(
    message: str,
    root: str | Path | None,
    active: Any = None,
    *,
    write: bool = True,
) -> Optional[dict[str, Any]]:
    """Locate the named file (path match and grep) and apply one concrete edit."""
    spec = parse_direct_edit(message)
    if spec is None:
        return None
    try:
        base = Path(root or "").expanduser().resolve()
    except OSError:
        return None
    if not base.is_dir():
        return None
    chosen: list[tuple[str, str, list[str]]] = []
    seen: set[str] = set()
    for item in locate_mentions(message, base):
        rel = str(item.get("path") or "")
        if not rel or rel in seen:
            continue
        seen.add(rel)
        chosen.append((rel, str(item.get("via") or "path"), list(item.get("snippets") or [])))
    if not chosen:
        opened = normalize_active_file(active)
        rel = str(opened.get("path") or "") if opened else ""
        if rel:
            chosen.append((rel, "open editor", []))
    if not chosen:
        return {"ok": False, "error": "Name the file to edit, or open it in the editor."}
    opened = normalize_active_file(active)
    written: list[dict[str, Any]] = []
    errors: list[str] = []
    for rel, via, snippets in chosen:
        target = (base / rel).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            errors.append(f"{rel}: that path leaves the open folder.")
            continue
        if not target.is_file():
            errors.append(f"{rel}: file not found.")
            continue
        try:
            updated = _apply_spec(target, spec, _open_buffer(opened, rel))
        except (ValueError, UnicodeError) as exc:
            errors.append(f"{rel}: {exc}")
            continue
        if write:
            try:
                target.write_bytes(updated)
            except OSError as exc:
                errors.append(f"{rel}: {exc}")
                continue
        written.append({"path": rel, "via": via, "bytes": len(updated), "snippets": snippets[:4]})
    if not written:
        return {"ok": False, "error": errors[0] if errors else "Could not edit that file.", "errors": errors}
    return {
        "ok": True,
        "path": written[0]["path"],
        "paths": [item["path"] for item in written],
        "via": written[0]["via"],
        "kind": spec["kind"],
        "bytes": written[0]["bytes"],
        "snippets": written[0]["snippets"],
        "wrote": bool(write),
        "errors": errors,
    }


def _open_buffer(opened: Optional[dict[str, Any]], rel: str) -> Optional[bytes]:
    """Unsaved middle-window text replaces the bytes on disk for this edit."""
    if not opened or opened.get("path") != rel or not opened.get("dirty") or opened.get("truncated"):
        return None
    if opened.get("kind") == "image":
        return None
    text = str(opened.get("text") or "")
    if not text:
        return None
    suffix = Path(rel).suffix.lower()
    if suffix in {".docx", ".pdf", ".pptx", ".xlsx"}:
        from tools.format_edit import write_rich_bytes

        return write_rich_bytes(suffix, text)
    if suffix not in _TEXT_SUFFIXES:
        return None
    return text.encode("utf-8")


def _apply_spec(target: Path, spec: dict[str, str], data: Optional[bytes] = None) -> bytes:
    from tools.format_edit import (
        _IMAGE_SUFFIXES,
        replace_docx_text,
        replace_pdf_text,
        replace_pptx_text,
        replace_xlsx_text,
        stamp_image,
    )

    if data is None:
        data = target.read_bytes()
    suffix = target.suffix.lower()
    if spec["kind"] == "stamp":
        if suffix not in _IMAGE_SUFFIXES:
            raise ValueError(f"{target.name} is not an image.")
        return stamp_image(data, spec.get("text") or "", suffix)
    old = spec.get("old") or ""
    new = spec.get("new") or ""
    if spec["kind"] == "assign":
        if suffix not in _TEXT_SUFFIXES:
            raise ValueError(f"Set a value in source or markdown, not in {target.name}.")
        text = data.decode("utf-8")
        name = spec["name"]
        value = spec["value"]
        pattern = re.compile(rf"({re.escape(name)}\s*=\s*)([^\s,)]+)")
        if not pattern.search(text):
            raise ValueError(f"{name} is not assigned in {target.name}.")
        return pattern.sub(lambda match: match.group(1) + value, text, count=1).encode("utf-8")
    if suffix == ".docx":
        return replace_docx_text(data, old, new)
    if suffix == ".pdf":
        return replace_pdf_text(data, old, new)
    if suffix == ".pptx":
        return replace_pptx_text(data, old, new)
    if suffix == ".xlsx":
        return replace_xlsx_text(data, old, new)
    if suffix in _IMAGE_SUFFIXES:
        raise ValueError(f"Stamp text onto {target.name} instead of replacing characters in the image.")
    if suffix not in _TEXT_SUFFIXES and b"\x00" in data[:8000]:
        raise ValueError(f"{target.name} is not a text file.")
    text = data.decode("utf-8")
    if old not in text:
        raise ValueError(f"Text not found in {target.name}: {old}")
    return text.replace(old, new, 1).encode("utf-8")


def _walk(root: Path) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS and not name.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            rel = os.path.relpath(os.path.join(dirpath, name), root).replace("\\", "/")
            out.append(rel)
            if len(out) >= 4000:
                return out
    return out
