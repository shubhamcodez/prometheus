"""Coding mode writes stay in the open folder.

Named paths are still parsed. While sandbox_enforced is on, naming a path does not
authorize a write outside the linked folder.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator, Optional

_SCOPE: ContextVar[Optional[dict[str, Any]]] = ContextVar("prometheus_coding_scope", default=None)

_QUOTED_ABS = re.compile(r'["\']([A-Za-z]:[\\/][^"\']+|\\\\[^"\']+|~(?:[\\/][^"\']+)?)["\']')
_WIN_ABS = re.compile(r'(?<![A-Za-z0-9])([A-Za-z]:[\\/][^\s"\'<>|]+)')
_UNC_ABS = re.compile(r'(?<![A-Za-z0-9])(\\\\[^\s"\']+)')
_TILDE = re.compile(r'(?<!\S)(~(?:[\\/][^\s"\']+)?)')
_POSIX_ABS = re.compile(r'(?<![:\w])(/(?:home|Users|tmp|var|opt|mnt)/[^\s"\']+)')
_DOTDOT = re.compile(r'((?:[A-Za-z]:[\\/])?(?:[^\s"\']*?)\.\.[\\/][^\s"\']*)')
_PLACE = re.compile(
    r"\b(?:on|to|in|into|inside|under|at|onto|within)\s+(?:my\s+|the\s+|our\s+)?"
    r"(desktop|downloads|documents|pictures|music|videos)\b",
    re.I,
)
_PARENT = re.compile(
    r"\b(?:parent folder|parent directory|one level up|folder above|directory above|"
    r"next to (?:the |this )?(?:folder|project|repo|repository))\b",
    re.I,
)
_HOME = re.compile(r"\b(?:my\s+)?home\s+(?:folder|directory)\b", re.I)
_REDIRECT_FD = re.compile(r"\d*>&?\d+")
_PS_ENV = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}|\$env:([A-Za-z_][A-Za-z0-9_]*)", re.I)
_CMD_ENV = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")
_MUTATE = re.compile(
    r"(?i)(?:>|"
    r"\b(?:out-file|set-content|add-content|new-item|remove-item|copy-item|move-item|"
    r"rename-item|mkdir|rmdir|robocopy|xcopy|tee|touch|write_text|write_bytes)\b|"
    r"::(?:writealltext|writeallbytes|writealllines|appendalltext|appendallbytes|appendalllines)\b|"
    r"\b(?:del|erase|rm|mv|cp|ni|md|rd|copy|move)\s|"
    r"\bopen\s*\()"
)
_PLACE_NAMES = {
    "desktop": "Desktop",
    "downloads": "Downloads",
    "documents": "Documents",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
}
_SYSTEM_PARTS = frozenset(
    {
        "windows",
        "system32",
        "syswow64",
        "program files",
        "program files (x86)",
        "programdata",
        "$recycle.bin",
    }
)
_WRITE_MAX = 2_000_000


def bind_coding_scope(message: str, *, coding_mode: bool, workspace_root: Optional[str] = None):
    """Remember this turn's folder. Reset the token when the turn ends."""
    root = (workspace_root or "").strip()
    resolved = ""
    active = bool(coding_mode) and bool(root)
    if active:
        try:
            folder = Path(root).expanduser().resolve()
        except OSError:
            folder = None
        if folder is not None and folder.is_dir():
            resolved = str(folder)
        else:
            active = False
    return _SCOPE.set({"active": active, "message": message or "", "root": resolved})


def reset_coding_scope(token) -> None:
    if token is not None:
        _SCOPE.reset(token)


def note_coding_request(extra: str) -> None:
    """A steer can name a location the original message did not."""
    scope = _SCOPE.get()
    text = (extra or "").strip()
    if not scope or not scope.get("active") or not text:
        return
    scope["message"] = (scope.get("message") or "").rstrip() + "\n" + text
    scope.pop("destinations", None)


@contextmanager
def coding_write_scope(
    message: str,
    *,
    coding_mode: bool,
    workspace_root: Optional[str] = None,
) -> Iterator[None]:
    token = bind_coding_scope(message, coding_mode=coding_mode, workspace_root=workspace_root)
    try:
        yield
    finally:
        reset_coding_scope(token)


OUTSIDE_WRITE_DENIED = "Naming another path does not authorize a write outside this folder."


def outside_write_clause(legacy: str) -> str:
    """Denial while the sandbox freeze is on. Otherwise that site's previous sentence."""
    from config import sandbox_enforced

    if sandbox_enforced():
        return OUTSIDE_WRITE_DENIED
    return legacy


def scope_prompt_line() -> str:
    """One line for the coding or shell prompt while a folder is open."""
    scope = _SCOPE.get()
    if not scope or not scope.get("active"):
        return _linked_repo_line()
    root = scope.get("root") or "the open folder"
    outside = outside_write_clause("Write somewhere else only when the user names that location.")
    return (
        f"CODING FOLDER: {root}\n"
        "Keep every file change inside this folder. "
        "The shell working directory is this folder. "
        + outside
    )


def _linked_repo_line() -> str:
    """QA-55: with no coding toggle, a repo linked by /cd still anchors searches.

    Without it the shell agent grepped the app's own source tree or listed the user's home folder.
    """
    try:
        from config import get_workspace_root

        root = (get_workspace_root() or "").strip()
    except Exception:
        return ""
    if not root or not Path(root).is_dir():
        return ""
    return (
        f"LINKED REPO: {root}\n"
        "Questions about \"this repo\" or \"the code\" mean this folder: search it with absolute paths. "
        "Do not search or list other folders (such as the user's home) unless the user names them. "
        "rg may not be installed; on PowerShell use "
        "Get-ChildItem -Recurse -File -Include *.py | Select-String -Pattern '...'."
    )


def coding_shell_cwd() -> Optional[Path]:
    """The open folder, when this turn must keep changes there."""
    scope = _SCOPE.get()
    if not scope or not scope.get("active"):
        return None
    folder = Path(scope.get("root") or "")
    if folder.is_dir():
        return folder
    return None


def _named_outside_authorized() -> bool:
    """A named path authorizes an outside write only while the sandbox freeze is off."""
    from config import sandbox_enforced

    return not sandbox_enforced()


def outside_write_reason(path: str) -> Optional[str]:
    """Error when this write leaves the open folder.

    A named path is still an error while the sandbox freeze is on.
    """
    scope = _SCOPE.get()
    if not scope or not scope.get("active"):
        return None
    root = Path(scope["root"])
    target = _resolve_target(path, root)
    if target is None:
        return None
    if _within(target, root):
        return None
    if _matches_named(target, _destinations(scope)):
        blocked = _blocked_outside(target)
        if blocked:
            return blocked
        if _named_outside_authorized():
            return None
    name = root.name or str(root)
    hint = outside_write_clause("Name another location to write there.")
    return f"Coding mode keeps changes inside the open folder ({name}). " + hint


def explicit_outside_allowed(path: str) -> bool:
    """True when the user named this path and it is safe to write.

    sandbox_enforced (default on) refuses that authorization. The path is still parsed.
    """
    if not _named_outside_authorized():
        return False
    scope = _SCOPE.get()
    if not scope or not scope.get("active"):
        return False
    root = Path(scope["root"])
    target = _resolve_target(path, root)
    if target is None or _within(target, root):
        return False
    if not _matches_named(target, _destinations(scope)):
        return False
    return _blocked_outside(target) is None


def shell_outside_reason(command: str) -> Optional[str]:
    """Refuse a shell write that leaves the open folder."""
    scope = _SCOPE.get()
    if not scope or not scope.get("active"):
        return None
    if not _command_mutates(command):
        return None
    scanned = _expand_shell_env(command)
    paths = _paths_in_text(scanned)
    reason = None
    for raw in paths:
        reason = outside_write_reason(raw)
        if reason:
            break
    if reason is None:
        for raw in _DOTDOT.findall(scanned):
            reason = outside_write_reason(raw)
            if reason:
                break
    return reason


def write_named_outside(path: str, content: str) -> dict[str, Any]:
    """Write a file the user asked for outside the open folder."""
    if not explicit_outside_allowed(path):
        reason = outside_write_reason(path) or "That path is outside the open folder."
        return {"ok": False, "error": reason, "path": path}
    from tools.folder_grants import _unsafe_name

    if _unsafe_name(path):
        return {"ok": False, "error": "That file name is not allowed.", "path": path}
    scope = _SCOPE.get() or {}
    try:
        target = Path(path).expanduser().resolve()
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": path}
    blocked = _blocked_outside(target)
    if blocked:
        return {"ok": False, "error": blocked, "path": path}
    if target.exists() and not target.is_file():
        return {"ok": False, "error": "Not a file.", "path": path}
    try:
        if target.exists() and target.stat().st_nlink > 1:
            return {"ok": False, "error": "That file has another name outside this check.", "path": path}
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": path}
    from tools.agentignore import deny_reason

    ignored = deny_reason(target.name, root=target.parent)
    if ignored:
        return {"ok": False, "error": ignored, "path": path}
    text = content if isinstance(content, str) else str(content or "")
    if len(text.encode("utf-8")) > _WRITE_MAX:
        return {"ok": False, "error": "File is larger than the write limit.", "path": path}
    before = ""
    if target.is_file():
        try:
            before = target.read_text(encoding="utf-8")
        except OSError:
            before = ""
    try:
        from agents.run_control import record_checkpoint

        record_checkpoint(
            None,
            kind="workspace_write",
            summary=f"write {target}",
            payload={"path": str(target), "before": before, "after": text},
        )
    except Exception:
        pass
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": path}
    return {"ok": True, "path": str(target)}


def restore_outside_file(path: str, content: str) -> Optional[dict[str, Any]]:
    """Put a checkpoint back. None when this path is not an outside file we can restore."""
    raw = (path or "").strip()
    if not raw:
        return None
    try:
        target = Path(raw).expanduser()
    except OSError:
        return None
    if not target.is_absolute():
        return None
    try:
        target = target.resolve()
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": raw}
    if not target.parent.is_dir():
        return None
    blocked = _blocked_outside(target)
    if blocked:
        return {"ok": False, "error": blocked, "path": raw}
    from tools.folder_grants import _unsafe_name

    if _unsafe_name(raw):
        return {"ok": False, "error": "That file name is not allowed.", "path": raw}
    from tools.agentignore import deny_reason

    ignored = deny_reason(target.name, root=target.parent)
    if ignored:
        return {"ok": False, "error": ignored, "path": raw}
    text = content if isinstance(content, str) else str(content or "")
    if len(text.encode("utf-8")) > _WRITE_MAX:
        return {"ok": False, "error": "File is larger than the write limit.", "path": raw}
    from tools.product_asks import resolved_decisions_reason

    decision_root = None
    try:
        from config import get_workspace_root

        raw_root = get_workspace_root()
        if raw_root:
            decision_root = Path(raw_root)
    except Exception:
        decision_root = None
    if decision_root is None:
        try:
            from tools.workspace_io import _root

            decision_root = _root()
        except (OSError, ValueError):
            decision_root = None
    # An absolute checkpoint path can be a hard link named something other
    # than DECISIONS.md. Replacing it would wipe the append-only log.
    reason = resolved_decisions_reason(raw, target, decision_root)
    if reason:
        return {"ok": False, "error": reason, "path": raw}
    try:
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": raw}
    return {"ok": True, "path": str(target)}


def _destinations(scope: dict[str, Any]) -> list[Path]:
    cached = scope.get("destinations")
    if cached is not None:
        return cached
    root = Path(scope.get("root") or ".")
    found = _parse_destinations(str(scope.get("message") or ""), root)
    scope["destinations"] = found
    return found


def _parse_destinations(message: str, root: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()

    def add(folder: Optional[Path]) -> None:
        if folder is None:
            return
        try:
            resolved = folder.resolve()
        except OSError:
            return
        key = str(resolved).lower()
        if key in seen:
            return
        seen.add(key)
        found.append(resolved)

    for raw in _paths_in_text(message):
        add(_directory_for(raw))
    for match in _PLACE.finditer(message or ""):
        for folder in _place_dirs(match.group(1)):
            add(folder)
    if _HOME.search(message or ""):
        try:
            add(Path.home())
        except OSError:
            pass
    if _PARENT.search(message or ""):
        parent = root.parent
        anchor = Path(parent.anchor)
        if parent != anchor:
            add(parent)
    return found


def _place_dirs(name: str) -> list[Path]:
    folder = _PLACE_NAMES.get((name or "").lower())
    if not folder:
        return []
    try:
        home = Path.home()
    except OSError:
        return []
    candidates = [home / folder, home / "OneDrive" / folder]
    for key in ("OneDrive", "OneDriveConsumer"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            candidates.append(Path(raw) / folder)
    out: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
    return out


def _directory_for(raw: str) -> Optional[Path]:
    cleaned = _clean_path(raw)
    if not cleaned:
        return None
    try:
        path = Path(cleaned).expanduser()
    except OSError:
        return None
    if not path.is_absolute():
        return None
    try:
        if path.exists() and path.is_dir():
            return path
        if path.suffix:
            return path.parent
        return path
    except OSError:
        return None


def _expand_shell_env(text: str) -> str:
    """Turn $env:NAME and %NAME% into the values the shell would use."""

    def take(name: str, original: str) -> str:
        if not name:
            return original
        value = os.environ.get(name)
        if not value:
            return original
        return value

    def ps(match: re.Match[str]) -> str:
        return take(match.group(1) or match.group(2) or "", match.group(0))

    def cmd(match: re.Match[str]) -> str:
        return take(match.group(1), match.group(0))

    return _CMD_ENV.sub(cmd, _PS_ENV.sub(ps, text or ""))


def _paths_in_text(text: str) -> list[str]:
    raw = text or ""
    found: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        cleaned = _clean_path(value)
        if not cleaned:
            return
        key = cleaned.lower()
        if key in seen:
            return
        seen.add(key)
        found.append(cleaned)

    for pattern in (_QUOTED_ABS, _WIN_ABS, _UNC_ABS, _TILDE, _POSIX_ABS):
        for match in pattern.finditer(raw):
            add(match.group(1))
    return found


def _clean_path(raw: str) -> str:
    return (raw or "").strip().strip("\"'").rstrip(".,;:)")


def _resolve_target(path: str, root: Path) -> Optional[Path]:
    raw = _clean_path(path)
    if not raw:
        return None
    try:
        candidate = Path(raw).expanduser()
    except OSError:
        return None
    try:
        if candidate.is_absolute():
            return candidate.resolve()
        return (root / candidate).resolve()
    except OSError:
        return None


def _within(target: Path, root: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _matches_named(target: Path, destinations: list[Path]) -> bool:
    for dest in destinations:
        if _within(target, dest):
            return True
    return False


def _blocked_outside(target: Path) -> Optional[str]:
    try:
        resolved = target.resolve()
    except OSError as exc:
        return str(exc)
    parent = resolved if resolved.is_dir() else resolved.parent
    if parent == Path(parent.anchor):
        return "Refusing to write to a drive root."
    parts = {part.lower() for part in parent.parts}
    if parts & _SYSTEM_PARTS:
        return "Refusing to write in a system directory."
    return None


def _command_mutates(command: str) -> bool:
    text = _REDIRECT_FD.sub(" ", command or "")
    return _MUTATE.search(text) is not None
