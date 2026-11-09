"""Folders the person has explicitly granted, besides the linked project."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

_LIST_LIMIT = 80

_MODES = {"read", "read_write"}
_MAX_READ = 2_000_000


def list_grants() -> list[dict[str, str]]:
    from config import get_folder_grants

    out: list[dict[str, str]] = []
    for item in get_folder_grants():
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        mode = str(item.get("mode") or "read").strip().lower()
        if path and mode in _MODES:
            out.append({"path": path, "mode": mode})
    return out


def _save(grants: list[dict[str, str]]) -> None:
    from config import set_folder_grants

    set_folder_grants(grants)


def add_grant(path: str, mode: str = "read") -> dict[str, Any]:
    chosen = (mode or "read").strip().lower()
    if chosen not in _MODES:
        return {"ok": False, "error": "Mode must be read or read_write."}
    raw = (path or "").strip()
    if not raw:
        return {"ok": False, "error": "Choose a folder."}
    try:
        folder = Path(raw).expanduser().resolve()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    if not folder.is_dir():
        return {"ok": False, "error": f"Not a directory: {folder}"}
    from tools.workspace_io import _is_sensitive_workspace

    blocked = _is_sensitive_workspace(folder)
    if blocked:
        return {"ok": False, "error": blocked}
    grants = [g for g in list_grants() if Path(g["path"]).resolve() != folder]
    grants.append({"path": str(folder), "mode": chosen})
    _save(grants)
    return {"ok": True, "path": str(folder), "mode": chosen, "grants": grants}


def remove_grant(path: str) -> dict[str, Any]:
    try:
        folder = Path(path or "").expanduser().resolve()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    grants = [g for g in list_grants() if Path(g["path"]).resolve() != folder]
    _save(grants)
    return {"ok": True, "grants": grants}


def active_grants() -> list[dict[str, str]]:
    """Grants a later read or save may use. A stored drive root or home folder is omitted."""
    from tools.workspace_io import _is_sensitive_workspace

    usable: list[dict[str, str]] = []
    for grant in list_grants():
        try:
            root = Path(grant["path"]).expanduser().resolve()
        except OSError:
            continue
        if _is_sensitive_workspace(root):
            continue
        usable.append(grant)
    return usable


def grant_for(path: str) -> dict[str, str] | None:
    """The most specific grant that contains this file or folder.

    A drive root or the home folder is not a grant, even if an older settings
    file still names it. Writes and saves go through this lookup.
    """
    from tools.workspace_io import _is_sensitive_workspace

    try:
        target = Path(path).expanduser().resolve()
    except OSError:
        return None
    best: dict[str, str] | None = None
    best_len = -1
    for grant in list_grants():
        try:
            root = Path(grant["path"]).expanduser().resolve()
        except OSError:
            continue
        if _is_sensitive_workspace(root):
            continue
        try:
            target.relative_to(root)
        except ValueError:
            continue
        if len(str(root)) > best_len:
            best = grant
            best_len = len(str(root))
    return best


_DEVICE_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def _unsafe_name(path: str) -> bool:
    """Device names, a hidden stream, or a trailing dot or space that Windows rewrites."""
    name = Path(path).name
    if not name or name in {".", ".."}:
        return False
    head = name.split(".", 1)[0].strip(" .").lower()
    if head in _DEVICE_NAMES:
        return True
    return ":" in name or name.endswith(" ") or name.endswith(".")


def _extra_link(path: Path) -> bool:
    """True when the file has another directory entry. That name may sit outside the grant."""
    try:
        nlink = getattr(path.stat(), "st_nlink", 1)
        return int(nlink) > 1
    except (OSError, TypeError, ValueError):
        return False


def _ignored(target: Path, grant_path: str) -> str | None:
    """Built-in secret names stay unread, even when the folder was granted."""
    from tools.agentignore import deny_reason

    try:
        root = Path(grant_path).expanduser().resolve()
        rel = target.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        rel = target.name
        root = None
    return deny_reason(rel, root=root)


def list_granted_dir(path: str) -> dict[str, Any]:
    """Names in one granted folder. A link that leaves the grant is left out."""
    if _unsafe_name(path):
        return {"ok": False, "error": "That file name is not allowed."}
    grant = grant_for(path)
    if not grant:
        return {"ok": False, "error": "That path is not inside a folder you have granted."}
    target = Path(path).expanduser().resolve()
    if not target.is_dir():
        return {"ok": False, "error": "Not a folder."}
    if grant_for(str(target)) is None:
        return {"ok": False, "error": "That path is not inside a folder you have granted."}
    entries: list[dict[str, str]] = []
    truncated = False
    try:
        with os.scandir(target) as scan:
            for entry in scan:
                if len(entries) >= _LIST_LIMIT:
                    truncated = True
                    break
                if _unsafe_name(entry.name):
                    continue
                if _ignored(Path(entry.path), grant["path"]):
                    continue
                try:
                    kind = _listed_kind(entry)
                except OSError:
                    continue
                if not kind:
                    continue
                entries.append({"name": entry.name, "kind": kind, "path": str(target / entry.name)})
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    entries.sort(key=lambda item: (item["kind"] != "dir", item["name"].lower()))
    return {
        "ok": True,
        "path": str(target),
        "mode": grant["mode"],
        "entries": entries,
        "truncated": truncated,
    }


def _reparse_dir(path: str) -> bool:
    """A Windows junction is not a symlink, and walking it leaves the grant."""
    try:
        from tools.workspace_io import linked_dir

        return bool(linked_dir(path))
    except OSError:
        return True


def _listed_kind(entry: os.DirEntry) -> str:
    """file or dir when the entry stays inside a grant. Empty when it must be hidden."""
    linked = False
    try:
        linked = bool(entry.is_symlink())
    except OSError:
        return ""
    if not linked:
        try:
            directory = entry.is_dir(follow_symlinks=False)
        except OSError:
            return ""
        if directory and _reparse_dir(entry.path):
            linked = True
    if linked:
        try:
            resolved = Path(entry.path).resolve()
        except OSError:
            return ""
        if grant_for(str(resolved)) is None:
            return ""
        if resolved.is_dir():
            return "dir"
        if resolved.is_file() and not _extra_link(resolved):
            return "file"
        return ""
    if entry.is_dir(follow_symlinks=False):
        return "dir"
    if entry.is_file(follow_symlinks=False):
        if _extra_link(Path(entry.path)):
            return ""
        return "file"
    return ""


def read_granted_file(path: str) -> dict[str, Any]:
    if _unsafe_name(path):
        return {"ok": False, "error": "That file name is not allowed."}
    grant = grant_for(path)
    if not grant:
        return {"ok": False, "error": "That path is not inside a folder you have granted."}
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        return {"ok": False, "error": "Not a file."}
    if _extra_link(target):
        return {"ok": False, "error": "That file has another name outside this check."}
    ignored = _ignored(target, grant["path"])
    if ignored:
        return {"ok": False, "error": ignored}
    try:
        size = target.stat().st_size
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    if size > _MAX_READ:
        return {"ok": False, "error": "File is larger than the read limit."}
    try:
        with target.open("rb") as handle:
            data = handle.read(_MAX_READ + 1)
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    if len(data) > _MAX_READ:
        return {"ok": False, "error": "File is larger than the read limit."}
    return {"ok": True, "path": str(target), "mode": grant["mode"], "text": data.decode("utf-8", errors="replace")}


def write_granted_file(path: str, text: str) -> dict[str, Any]:
    if _unsafe_name(path):
        return {"ok": False, "error": "That file name is not allowed."}
    grant = grant_for(path)
    if not grant:
        return {"ok": False, "error": "That path is not inside a folder you have granted."}
    if grant["mode"] != "read_write":
        return {"ok": False, "error": "This folder is granted as read only."}
    target = Path(path).expanduser().resolve()
    if target.exists() and not target.is_file():
        return {"ok": False, "error": "Not a file."}
    if target.exists() and _extra_link(target):
        return {"ok": False, "error": "That file has another name outside this check."}
    ignored = _ignored(target, grant["path"])
    if ignored:
        return {"ok": False, "error": ignored}
    if len(text) > _MAX_READ or len(text.encode("utf-8")) > _MAX_READ:
        return {"ok": False, "error": "File is larger than the write limit."}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    if grant_for(str(target)) is None:
        return {"ok": False, "error": "Refusing to write outside the grant."}
    return {"ok": True, "path": str(target)}


def resolve_upload(path: str) -> dict[str, Any]:
    """A file the browser may attach. Read access is enough."""
    if _unsafe_name(path):
        return {"ok": False, "error": "That file name is not allowed."}
    grant = grant_for(path)
    if not grant:
        return {"ok": False, "error": "That file is not inside a folder you have granted."}
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        return {"ok": False, "error": "Not a file."}
    if _extra_link(target):
        return {"ok": False, "error": "That file has another name outside this check."}
    ignored = _ignored(target, grant["path"])
    if ignored:
        return {"ok": False, "error": ignored}
    return {"ok": True, "path": str(target), "mode": grant["mode"]}


def fresh_save_path(path: str) -> dict[str, Any]:
    """A save path that does not replace a file already in the grant."""
    allowed = resolve_save(path)
    if not allowed.get("ok"):
        return allowed
    target = Path(allowed["path"])
    if not target.exists():
        return {"ok": True, "path": str(target)}
    stem = target.stem
    suffix = target.suffix
    for number in range(2, 21):
        candidate = target.with_name(f"{stem} ({number}){suffix}")
        if _unsafe_name(candidate.name):
            return {"ok": False, "error": "That file name is not allowed."}
        checked = resolve_save(str(candidate))
        if not checked.get("ok"):
            return checked
        chosen = Path(checked["path"])
        if not chosen.exists():
            return {"ok": True, "path": str(chosen)}
    return {"ok": False, "error": "A file with that name already exists."}


def resolve_save(path: str) -> dict[str, Any]:
    """A destination for a download or saved page. Requires read and write."""
    if _unsafe_name(path):
        return {"ok": False, "error": "That file name is not allowed."}
    grant = grant_for(path)
    if not grant:
        return {"ok": False, "error": "That path is not inside a folder you have granted."}
    if grant["mode"] != "read_write":
        return {"ok": False, "error": "This folder is granted as read only."}
    target = Path(path).expanduser().resolve()
    if target.exists() and target.is_dir():
        return {"ok": False, "error": "Choose a file path, not a folder."}
    if target.exists() and _extra_link(target):
        return {"ok": False, "error": "That file has another name outside this check."}
    ignored = _ignored(target, grant["path"])
    if ignored:
        return {"ok": False, "error": ignored}
    return {"ok": True, "path": str(target)}
