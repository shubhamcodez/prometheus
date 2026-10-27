"""Read a file in the linked folder during chat.

Ask mode does not run the coding agent. A question such as "read the first file"
still needs the open folder's listing and the file's text.
"""
from __future__ import annotations

import re
from typing import Optional

_EDIT = re.compile(
    r"\b(?:fix|edit|change|update|rewrite|implement|refactor|delete|remove|rename|add|write)\b",
    re.IGNORECASE,
)
_READ_VERB = re.compile(r"\b(?:read|open|show|display|cat)\b", re.IGNORECASE)
_FIRST = re.compile(r"\bfirst\s+files?\b", re.IGNORECASE)
_LIST = re.compile(
    r"\b(?:list|show)\b(?:\s+\w+){0,4}\s+files\b|\bwhat files\b|\bfile listing\b|\bfiles in (?:this|the) (?:folder|project)\b",
    re.IGNORECASE,
)
_TEXT_CAP = 12_000
_LIST_CAP = 200
_INDEX_CAP = 8_000


def workspace_read_kind(message: str) -> str:
    """`first`, `named`, `list`, or empty when this turn is not a folder read."""
    text = (message or "").strip()
    if not text or _EDIT.search(text):
        return ""
    if _FIRST.search(text):
        return "first"
    if _LIST.search(text):
        return "list"
    if _READ_VERB.search(text) and _unique_named(text):
        return "named"
    return ""


def files_in_tree_order(paths: list[str]) -> list[str]:
    """Files in the same order as the Coding file tree: folders first, then name."""
    kinds: dict[str, str] = {}
    for raw in paths or []:
        rel = str(raw or "").replace("\\", "/").strip()
        if not rel or rel == "/":
            continue
        is_dir = rel.endswith("/")
        parts = [part for part in rel.strip("/").split("/") if part]
        if not parts:
            continue
        for i in range(len(parts)):
            key = "/".join(parts[: i + 1])
            leaf = i == len(parts) - 1 and not is_dir
            if leaf:
                kinds[key] = "file"
            elif key not in kinds:
                kinds[key] = "dir"
    children: dict[str, list[str]] = {}
    for key in kinds:
        parent = key.rsplit("/", 1)[0] if "/" in key else ""
        children.setdefault(parent, []).append(key)

    def sort_key(key: str) -> tuple[int, str]:
        name = key.rsplit("/", 1)[-1]
        return (0 if kinds.get(key) == "dir" else 1, name.casefold())

    out: list[str] = []

    def walk(parent: str) -> None:
        for key in sorted(children.get(parent, []), key=sort_key):
            if kinds.get(key) == "file":
                out.append(key)
            else:
                walk(key)

    walk("")
    return out


def index_excerpt(snapshot: str, limit: int = _INDEX_CAP) -> str:
    """The path index from a project snapshot, without file bodies."""
    text = (snapshot or "").strip()
    if not text:
        return ""
    head = text.split("## File excerpts", 1)[0]
    lines = [line for line in head.splitlines() if "cannot open files on disk" not in line.lower()]
    text = "\n".join(lines).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + "\n\n_(File index truncated.)_"
    return text


def coding_workspace_note(snapshot: str) -> str:
    """System note for a chat turn that has the open folder's snapshot."""
    index = index_excerpt(snapshot)
    if not index:
        return ""
    return (
        "\n\n## Project workspace (linked folder)\n"
        "The open folder's file index is below. Use it when the user asks what is in the project "
        "or which file is first.\n"
        "When they ask to change project code, output each updated file as a markdown code fence whose "
        "first line is exactly `prometheus-file:relative/path/from/root.ext`, then the complete new file, "
        "then a closing fence on its own line. Keep every change inside the open folder unless the user "
        "names another location. Other code fences are examples only.\n\n"
        f"{index}"
    )


def try_workspace_file_read(message: str) -> Optional[tuple[str, dict]]:
    """Listing and, when asked, the text of one file in the linked folder."""
    kind = workspace_read_kind(message)
    if not kind:
        return None
    try:
        from config import get_workspace_root

        root_raw = (get_workspace_root() or "").strip()
    except Exception:
        root_raw = ""
    if not root_raw:
        block = (
            "LINKED FOLDER\n"
            "No project folder is linked on this turn, so there is no file listing. "
            "Ask the user to open the folder in Coding."
        )
        return block, {"name": "workspace_read", "input": kind, "result": "no folder"}

    from pathlib import Path

    from tools.agentignore import deny_reason
    from tools.workspace_io import list_tree_paths

    try:
        root = Path(root_raw).expanduser().resolve()
    except OSError:
        root = Path(root_raw)
    try:
        listed = list_tree_paths()
    except ValueError as exc:
        block = f"LINKED FOLDER\n{exc}"
        return block, {"name": "workspace_read", "input": kind, "result": "unavailable"}
    ordered = [path for path in files_in_tree_order(listed) if not deny_reason(path, root=root)]
    target = ""
    if kind == "first" and ordered:
        target = ordered[0]
    elif kind == "named":
        target = _unique_named(message, ordered)

    lines = [
        "LINKED FOLDER (use this listing and any extracted text in the reply).",
        f"Folder: {root.name}",
        f"Path: {root}",
    ]
    if target:
        lines.append(f"Selected file: {target}")
    shown = ordered[:_LIST_CAP]
    lines.append("Files, in file-tree order:")
    if shown:
        lines.extend(f"- {path}" for path in shown)
        if len(ordered) > len(shown):
            lines.append(f"- … {len(ordered) - len(shown)} more files")
    else:
        lines.append("(This folder has no files.)")
    if target:
        lines.append("")
        lines.append(f"Extracted text of `{target}`:")
        lines.append(_file_text(target))
    elif kind == "named":
        lines.append("")
        lines.append("No single file in this folder matched that name.")
    block = "\n".join(lines)
    result = target or f"{len(ordered)} files"
    return block, {"name": "workspace_read", "input": kind, "result": result}


def _file_text(rel_path: str) -> str:
    from tools.attachment_text import extract_document
    from tools.workspace_io import resolve_under_root

    try:
        target = resolve_under_root(rel_path)
    except ValueError as exc:
        return str(exc)
    text = (extract_document(str(target)) or "").strip()
    if len(text) > _TEXT_CAP:
        text = text[:_TEXT_CAP].rstrip() + "\n\n[truncated]"
    return text or "(No extractable text.)"


def _mentioned(message: str, rel: str) -> bool:
    low = (message or "").casefold()
    rel_l = rel.replace("\\", "/").casefold()
    if rel_l and rel_l in low:
        return True
    base = rel_l.rsplit("/", 1)[-1]
    if base and base in low:
        return True
    stem = base.rsplit(".", 1)[0]
    if len(stem) < 3:
        return False
    return re.search(rf"(?<![\w.-]){re.escape(stem)}(?![\w.-])", low) is not None


def _unique_named(message: str, paths: Optional[list[str]] = None) -> str:
    if paths is None:
        paths = _listed_files()
    hits = [rel for rel in paths if rel and _mentioned(message, rel)]
    if len(hits) != 1:
        return ""
    return hits[0]


def _listed_files() -> list[str]:
    try:
        from config import get_workspace_root

        if not (get_workspace_root() or "").strip():
            return []
        from tools.workspace_io import list_tree_paths

        return files_in_tree_order(list_tree_paths())
    except Exception:
        return []
