"""Allowlisted workspace file IO. Paths must stay under the linked root."""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import Any, Optional

from config import get_workspace_root, set_workspace_root
from tools.project_repository import build_repository_snapshot

_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".mypy_cache",
        ".pytest_cache",
        ".tox",
        "dist",
        "build",
        ".next",
        "target",
        ".idea",
        ".vscode",
        "coverage",
        ".ruff_cache",
        "out",
        "__MACOSX",
        ".gradle",
        ".cargo",
    }
)

_ROOT_CACHE: tuple[str, Path] | None = None
_PATHS_CACHE: tuple[float, list[str]] | None = None
_TREE_CACHE: tuple[float, list[str]] | None = None
_LAST_STAMP: str | None = None
_CACHE_TTL = 1.5


def _root() -> Path:
    global _ROOT_CACHE
    raw = get_workspace_root()
    if not raw:
        raise ValueError("No workspace folder is linked.")
    if _ROOT_CACHE and _ROOT_CACHE[0] == raw:
        return _ROOT_CACHE[1]
    p = Path(raw).expanduser().resolve()
    if not p.is_dir():
        raise ValueError(f"Workspace path is not a directory: {p}")
    _ROOT_CACHE = (raw, p)
    return p


def _clear_ws_caches() -> None:
    global _ROOT_CACHE, _PATHS_CACHE, _TREE_CACHE, _LAST_STAMP
    _ROOT_CACHE = None
    _PATHS_CACHE = None
    _TREE_CACHE = None
    _LAST_STAMP = None


def _is_absolute_request(rel_path: str) -> bool:
    raw = (rel_path or "").strip()
    if not raw:
        return False
    try:
        return Path(raw).expanduser().is_absolute()
    except OSError:
        return False


def _read_granted(rel_path: str, max_bytes: int) -> dict[str, Any]:
    """An absolute path is read only when it sits inside a folder the person granted."""
    from tools.folder_grants import read_granted_file

    got = read_granted_file(rel_path)
    if not got.get("ok"):
        return {"ok": False, "error": got.get("error") or "That path is not inside a folder you have granted.", "path": rel_path}
    text = str(got.get("text") or "")
    size = len(text.encode("utf-8"))
    if size > max_bytes:
        return {
            "ok": False,
            "error": (
                f"File is {size} bytes, over the {max_bytes} byte read cap. "
                "Do not read it whole. Grep for the section, or read a line range."
            ),
            "path": got.get("path") or rel_path,
            "bytes": size,
        }
    shown = str(got.get("path") or rel_path)
    return {"ok": True, "path": shown, "file": shown, "content": text}


def resolve_under_root(rel_path: str, root: Optional[Path] = None) -> Path:
    base = root or _root()
    rel = (rel_path or "").replace("\\", "/").strip().lstrip("/")
    if not rel or ".." in Path(rel).parts:
        raise ValueError("Invalid relative path.")
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError as e:
        raise ValueError("Path escapes the workspace root.") from e
    return target


_SENSITIVE_DIR_NAMES = frozenset(
    {
        "windows",
        "system32",
        "syswow64",
        "program files",
        "program files (x86)",
        "programdata",
        "$recycle.bin",
        "etc",
        "usr",
        "bin",
        "sbin",
        "root",
        "proc",
        "sys",
        "dev",
    }
)


def _without_extended_prefix(path: Path) -> Path:
    """`\\\\?\\C:\\` and `\\\\?\\UNC\\server\\share` are the same folders as the plain paths."""
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + text[len("\\\\?\\UNC\\") :])
    if text.startswith("\\\\?\\"):
        return Path(text[len("\\\\?\\") :])
    return path


def _is_root_path(path: Path) -> bool:
    """A drive, volume, or share root. The path is the whole namespace, not a folder inside it."""
    try:
        anchor = path.anchor
    except (OSError, ValueError):
        return False
    if not anchor:
        return False
    try:
        return path == Path(anchor)
    except (OSError, ValueError):
        return False


def _same_folder(left: Path, right: Path) -> bool:
    """True when both paths name one directory, including a UNC alias of a local path."""
    if left == right:
        return True
    try:
        return left.exists() and right.exists() and left.samefile(right)
    except OSError:
        return False


def _is_sensitive_workspace(p: Path) -> str | None:
    try:
        raw = p.resolve()
    except OSError:
        return None
    # Check the root before stripping `\\?\`. `\\?\Volume{guid}` with no trailing
    # slash stays a volume root, and stripping that prefix leaves a relative path.
    resolved = _without_extended_prefix(raw)
    if _is_root_path(raw) or _is_root_path(resolved):
        return "Refusing to link a drive root."
    try:
        anchor = Path(resolved.anchor) if resolved.anchor else None
    except (OSError, ValueError):
        anchor = None
    if anchor is not None and _same_folder(resolved, anchor):
        return "Refusing to link a drive root."
    parts = {part.lower() for part in resolved.parts}
    if parts & _SENSITIVE_DIR_NAMES and len(resolved.parts) <= 3:
        return f"Refusing to link a system path: {resolved}"
    try:
        home = Path.home().resolve()
    except OSError:
        home = None
    if home is not None and (
        _same_folder(resolved, _without_extended_prefix(home)) or _same_folder(raw, home)
    ):
        return "Refusing to link the entire home directory. Choose a project folder."
    return None


def link_workspace(path: str) -> dict[str, Any]:
    p = Path(path or "").expanduser()
    try:
        p = p.resolve()
    except OSError as e:
        return {"ok": False, "error": str(e)}
    if not p.is_dir():
        return {"ok": False, "error": f"Not a directory: {p}"}
    blocked = _is_sensitive_workspace(p)
    if blocked:
        return {"ok": False, "error": blocked}
    set_workspace_root(str(p))
    _clear_ws_caches()
    return {"ok": True, "path": str(p), "label": p.name}


def unlink_workspace() -> None:
    set_workspace_root("")
    _clear_ws_caches()


def status() -> dict[str, Any]:
    raw = get_workspace_root()
    if not raw:
        return {"ok": True, "linked": False, "path": "", "label": ""}
    p = Path(raw)
    return {
        "ok": True,
        "linked": p.is_dir(),
        "path": str(p),
        "label": p.name if p.is_dir() else "",
    }


_REPARSE_DIR_TAGS = frozenset({0xA0000003, 0xA000000C})  # junction, symlink


def linked_dir(path: str) -> bool:
    """A symlink directory or a Windows junction. Walking it leaves this folder."""
    try:
        if os.path.islink(path):
            return True
    except OSError:
        return True
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.windll.kernel32
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.GetFileInformationByHandleEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        invalid = ctypes.c_void_p(-1).value

        class _TagInfo(ctypes.Structure):
            _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]

        handle = kernel.CreateFileW(
            str(path),
            0,
            0x1 | 0x2 | 0x4,
            None,
            3,
            0x02000000 | 0x00200000,
            None,
        )
        if not handle or handle == invalid:
            return False
        info = _TagInfo()
        ok = kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(info), ctypes.sizeof(info))
        kernel.CloseHandle(handle)
        return bool(ok) and info.ReparseTag in _REPARSE_DIR_TAGS
    except Exception:
        return False


def skip_linked_names(directory: str, names: list[str]) -> set[str]:
    """Names in ``names`` that copytree must not open.

    A file symlink, a symlink directory, or a Windows junction is skipped.
    A file with ``st_nlink`` greater than 1 is skipped. ``shutil.copytree``
    defaults to ``symlinks=False`` and would write either target's bytes into
    the destination as a normal file. A hard link is not ``os.path.islink``.
    A directory is not skipped for its link count. Callers do not pass
    ``symlinks=True``.
    """
    skipped: set[str] = set()
    for name in names:
        path = os.path.join(directory, name)
        try:
            if os.path.islink(path) or (os.path.isdir(path) and linked_dir(path)):
                skipped.add(name)
                continue
            info = os.lstat(path)
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                skipped.add(name)
        except OSError:
            skipped.add(name)
    return skipped


def copy_tree(src: str | Path, dest: str | Path, *, ignore_names: frozenset[str] = frozenset()) -> Path:
    """Copy a directory. A file symlink, a symlink directory, or a junction is left behind, not followed."""
    import shutil

    src_path = Path(src)
    dest_path = Path(dest)
    if dest_path.exists():
        shutil.rmtree(dest_path)
    dest_path.mkdir(parents=True, exist_ok=True)

    def _ignore(directory: str, names: list[str]) -> set[str]:
        skipped = {name for name in names if name in ignore_names}
        skipped.update(skip_linked_names(directory, names))
        return skipped

    shutil.copytree(src_path, dest_path, dirs_exist_ok=True, ignore=_ignore)
    return dest_path


def walk_tree(root: str | Path):
    """os.walk that does not enter a symlink directory or a Windows junction."""
    for dirpath, dirnames, filenames in os.walk(os.fspath(root), topdown=True):
        dirnames[:] = [name for name in dirnames if not linked_dir(os.path.join(dirpath, name))]
        yield dirpath, dirnames, filenames


def _iter_files(root: Path, *, skip_hidden: bool):
    """Depth-first scan. Yields (relative posix dir, file names). Skips linked directories."""
    root_s = os.path.normcase(str(root))
    stack = [str(root)]
    while stack:
        dirpath = stack.pop()
        try:
            entries = list(os.scandir(dirpath))
        except OSError:
            continue
        child_dirs = []
        files: list[str] = []
        for ent in entries:
            name = ent.name
            try:
                is_dir = ent.is_dir(follow_symlinks=True)
            except OSError:
                continue
            if is_dir:
                try:
                    if ent.is_symlink() or linked_dir(ent.path):
                        continue
                except OSError:
                    continue
                if name in _SKIP_DIR_NAMES or (skip_hidden and name.startswith(".")):
                    continue
                child_dirs.append(ent.path)
                continue
            if skip_hidden and name.startswith("."):
                continue
            files.append(name)
        if os.path.normcase(dirpath) == root_s:
            rel = ""
        else:
            rel = os.path.relpath(dirpath, root).replace("\\", "/")
        yield rel, files
        for child in reversed(child_dirs):
            stack.append(child)


def list_rel_paths(max_files: int = 4000) -> list[str]:
    global _PATHS_CACHE
    now = time.monotonic()
    if _PATHS_CACHE and now - _PATHS_CACHE[0] < _CACHE_TTL:
        return list(_PATHS_CACHE[1])
    root = _root()
    out: list[str] = []
    for rel, files in _iter_files(root, skip_hidden=True):
        for fn in files:
            out.append(f"{rel}/{fn}" if rel else fn)
            if len(out) >= max_files:
                _PATHS_CACHE = (now, out)
                return list(out)
    _PATHS_CACHE = (now, out)
    return list(out)


def list_tree_paths(max_files: int = 8000, *, include_hidden: bool = True) -> list[str]:
    """Explorer listing: files plus directory paths (dirs end with '/'). Includes dotfiles."""
    global _TREE_CACHE
    now = time.monotonic()
    if include_hidden and _TREE_CACHE and now - _TREE_CACHE[0] < _CACHE_TTL:
        return list(_TREE_CACHE[1])
    root = _root()
    out: list[str] = []
    files = 0
    for rel, names in _iter_files(root, skip_hidden=not include_hidden):
        if rel:
            out.append(rel + "/")
        for fn in names:
            out.append(f"{rel}/{fn}" if rel else fn)
            files += 1
            if files >= max_files:
                if include_hidden:
                    _TREE_CACHE = (now, out)
                return list(out)
    if include_hidden:
        _TREE_CACHE = (now, out)
    return list(out)


def tree_stamp(max_files: int = 8000) -> dict[str, Any]:
    """Cheap fingerprint so the explorer can poll without downloading the full tree.

    Directory listing supplies each file's time. A second stat per file is not
    required, and skipped folders such as node_modules are not entered.
    """
    global _PATHS_CACHE, _TREE_CACHE, _LAST_STAMP
    root = _root()
    root_s = os.path.normcase(str(root))
    count = 0
    latest = 0
    mix = 0
    stack = [str(root)]
    while stack and count < max_files:
        dirpath = stack.pop()
        try:
            entries = list(os.scandir(dirpath))
        except OSError:
            continue
        if os.path.normcase(dirpath) == root_s:
            rel = ""
        else:
            rel = os.path.relpath(dirpath, root).replace("\\", "/")
            mix ^= hash(rel + "/")
            count += 1
            if count >= max_files:
                break
        child_dirs: list[str] = []
        for ent in entries:
            name = ent.name
            try:
                is_dir = ent.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if name in _SKIP_DIR_NAMES or linked_dir(ent.path):
                    continue
                child_dirs.append(ent.path)
                continue
            rp = f"{rel}/{name}" if rel else name
            try:
                st = ent.stat(follow_symlinks=False)
                modified = st.st_mtime_ns
                size = int(st.st_size)
            except OSError:
                modified = 0
                size = 0
            if modified > latest:
                latest = modified
            # Size is part of the stamp so a same-tick rewrite with a new
            # length still refreshes the explorer when mtime_ns does not move.
            mix ^= hash((rp, modified, size))
            count += 1
            if count >= max_files:
                break
        for child in reversed(child_dirs):
            stack.append(child)
    result = {"ok": True, "stamp": f"{count}:{latest}:{mix}", "count": count}
    if _LAST_STAMP != result["stamp"]:
        _PATHS_CACHE = None
        _TREE_CACHE = None
        _LAST_STAMP = result["stamp"]
    return result


def read_file(rel_path: str, max_bytes: int = 100_000) -> dict[str, Any]:
    from tools.agentignore import deny_reason

    if _is_absolute_request(rel_path):
        return _read_granted(rel_path, max_bytes)
    try:
        target = resolve_under_root(rel_path)
        root = _root()
    except ValueError as e:
        return {"ok": False, "error": str(e), "path": rel_path}
    blocked = deny_reason(rel_path, root=root)
    if blocked:
        return {"ok": False, "error": blocked, "path": rel_path}
    if not target.is_file():
        return {"ok": False, "error": "File not found.", "path": rel_path}
    # resolve() stays on a hard link. os.lstat sees the extra name before any open.
    try:
        info = os.lstat(target)
    except OSError:
        return {
            "ok": False,
            "error": "That file has another name outside this check.",
            "path": rel_path,
        }
    if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        return {
            "ok": False,
            "error": "That file has another name outside this check.",
            "path": rel_path,
        }
    try:
        size = target.stat().st_size
    except OSError as e:
        return {"ok": False, "error": str(e), "path": rel_path}
    suffix = target.suffix.lower()
    rich = _read_rich_or_image(rel_path, target, suffix, size)
    if rich is not None:
        return rich
    if size > max_bytes:
        return {
            "ok": False,
            "error": (
                f"File is {size} bytes, over the {max_bytes} byte read cap. "
                "Do not read it whole. Grep for the section, or read a line range."
            ),
            "path": rel_path,
            "bytes": size,
        }
    if suffix == ".ipynb":
        from tools.product_wave2 import notebook_text

        parsed = notebook_text(target)
        if not parsed.get("ok"):
            return {"ok": False, "error": parsed.get("error") or "Could not read notebook.", "path": rel_path}
        chunks = []
        for cell in parsed.get("cells") or []:
            chunks.append(f"--- cell {cell.get('index')} ({cell.get('kind')}) ---")
            chunks.append(str(cell.get("source") or ""))
            if cell.get("output"):
                chunks.append("output:")
                chunks.append(str(cell.get("output")))
        content = "\n".join(chunks)
        if len(content.encode("utf-8")) > max_bytes:
            return {
                "ok": False,
                "error": "Notebook is over the read cap. Ask for one cell.",
                "path": rel_path,
                "cells": len(parsed.get("cells") or []),
            }
        return {"ok": True, "path": rel_path, "content": content, "file": rel_path}
    try:
        with target.open("rb") as handle:
            head = handle.read(8192)
            if b"\0" in head:
                return {"ok": False, "error": "Binary file.", "path": rel_path}
            data = head if size <= len(head) else head + handle.read(max_bytes - len(head))
    except OSError as e:
        return {"ok": False, "error": str(e), "path": rel_path}
    return {
        "ok": True,
        "path": rel_path,
        "file": rel_path,
        "content": data.decode("utf-8", errors="replace"),
    }


def _relative_if_inside_workspace(path: str) -> Optional[str]:
    """An absolute path already inside the linked folder, as a relative path."""
    if not _is_absolute_request(path):
        return None
    try:
        root = _root()
        target = Path(path).expanduser().resolve()
        rel = target.relative_to(root)
    except (OSError, ValueError):
        return None
    text = rel.as_posix()
    if not text or text == ".":
        return None
    return text


def _refuse_decisions_rewrite(rel_path: str, resolved: Path | None = None) -> dict[str, Any] | None:
    """The decision log is append-only on every write, including an absolute path.

    ``resolved`` is the path ``resolve()`` will write. A Windows short name such as
    ``DECISI~1.MD`` is a different spelling of ``DECISIONS.md`` once the file exists.
    """
    from tools.product_asks import resolved_decisions_reason

    root = None
    if resolved is not None:
        try:
            root = _root()
        except (OSError, ValueError):
            root = None
    reason = resolved_decisions_reason(rel_path, resolved, root)
    if not reason:
        return None
    return {"ok": False, "error": reason, "path": rel_path}


def write_file_raw(rel_path: str, content: str) -> dict[str, Any]:
    """Write without policy/checkpoint (used to restore a checkpoint)."""
    text = content if isinstance(content, str) else str(content or "")
    inside = _relative_if_inside_workspace(rel_path)
    if inside is not None:
        rel_path = inside
    refused = _refuse_decisions_rewrite(rel_path)
    if refused:
        return refused
    if _is_absolute_request(rel_path):
        try:
            resolved_abs = Path(rel_path).expanduser().resolve()
        except OSError:
            resolved_abs = None
        if resolved_abs is not None:
            refused = _refuse_decisions_rewrite(rel_path, resolved_abs)
            if refused:
                return refused
        from tools.folder_grants import write_granted_file

        got = write_granted_file(rel_path, text)
        if got.get("ok"):
            return {"ok": True, "path": got.get("path") or rel_path}
        from tools.folder_grants import grant_for

        if grant_for(rel_path) is not None:
            return {
                "ok": False,
                "error": got.get("error") or "That path is not inside a folder you have granted.",
                "path": rel_path,
            }
        from tools.coding_scope import restore_outside_file

        restored = restore_outside_file(rel_path, text)
        if restored is not None:
            return restored
        return {"ok": False, "error": got.get("error") or "That path is not inside a folder you have granted.", "path": rel_path}
    try:
        target = resolve_under_root(rel_path)
    except ValueError as e:
        return {"ok": False, "error": str(e), "path": rel_path}
    refused = _refuse_decisions_rewrite(rel_path, target)
    if refused:
        return refused
    # resolve() stays on a hard link. os.lstat sees the extra name before any open.
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        info = None
    except OSError:
        return {
            "ok": False,
            "error": "That file has another name outside this check.",
            "path": rel_path,
        }
    if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        return {
            "ok": False,
            "error": "That file has another name outside this check.",
            "path": rel_path,
        }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": str(e), "path": rel_path}
    text = content if isinstance(content, str) else str(content or "")
    target.write_text(text, encoding="utf-8")
    return {"ok": True, "path": rel_path}


_WRITE_SNAPSHOT_MAX = 1_000_000


def _before_for_checkpoint(target: Path) -> tuple[str | None, bool]:
    """Load the previous text for undo. Large and binary files are not read."""
    try:
        size = target.stat().st_size
    except OSError:
        return "", False
    if size > _WRITE_SNAPSHOT_MAX:
        return None, True
    try:
        with target.open("rb") as handle:
            head = handle.read(8192)
        if b"\x00" in head:
            return None, True
        return target.read_text(encoding="utf-8"), False
    except OSError:
        return "", False


def write_file(rel_path: str, content: str) -> dict[str, Any]:
    from agents.run_control import record_checkpoint
    from runtime.gateway import check_effect

    blocked = check_effect("workspace_write", source="workspace_io.write_file")
    if blocked:
        return {**blocked, "path": rel_path}
    text = content if isinstance(content, str) else str(content or "")
    inside = _relative_if_inside_workspace(rel_path)
    if inside is not None:
        rel_path = inside
    refused = _refuse_decisions_rewrite(rel_path)
    if refused:
        return refused
    from tools.coding_scope import explicit_outside_allowed, outside_write_reason, write_named_outside

    reason = outside_write_reason(rel_path)
    if reason:
        return {"ok": False, "error": reason, "path": rel_path}
    if _is_absolute_request(rel_path) and explicit_outside_allowed(rel_path):
        return write_named_outside(rel_path, text)
    if _is_absolute_request(rel_path):
        from tools.folder_grants import read_granted_file, write_granted_file

        before = ""
        existing = read_granted_file(rel_path)
        if existing.get("ok"):
            before = str(existing.get("text") or "")
        got = write_granted_file(rel_path, text)
        if not got.get("ok"):
            return {"ok": False, "error": got.get("error") or "That path is not inside a folder you have granted.", "path": rel_path}
        shown = str(got.get("path") or rel_path)
        try:
            record_checkpoint(
                None,
                kind="workspace_write",
                summary=f"write {shown}",
                payload={"path": shown, "before": before, "after": text},
            )
        except Exception:
            pass
        return {"ok": True, "path": shown}
    try:
        target = resolve_under_root(rel_path)
    except ValueError as e:
        return {"ok": False, "error": str(e), "path": rel_path}
    refused = _refuse_decisions_rewrite(rel_path, target)
    if refused:
        return refused
    # resolve() stays on a hard link. os.lstat sees the extra name before any open.
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        info = None
    except OSError:
        return {
            "ok": False,
            "error": "That file has another name outside this check.",
            "path": rel_path,
        }
    if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        return {
            "ok": False,
            "error": "That file has another name outside this check.",
            "path": rel_path,
        }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": str(e), "path": rel_path}
    text = content if isinstance(content, str) else str(content or "")
    before: str | None = ""
    skipped = False
    if target.is_file():
        before, skipped = _before_for_checkpoint(target)
    payload: dict[str, Any] = {"path": rel_path, "before": None if skipped else before}
    if skipped:
        payload["skipped"] = True
    elif len(text.encode("utf-8")) <= _WRITE_SNAPSHOT_MAX:
        payload["after"] = text
    try:
        record_checkpoint(
            None,
            kind="workspace_write",
            summary=f"write {rel_path}",
            payload=payload,
        )
    except Exception:
        pass
    if target.suffix.lower() in {".docx", ".pdf", ".pptx", ".xlsx"}:
        from tools.format_edit import write_rich_bytes

        target.write_bytes(write_rich_bytes(target.suffix.lower(), text))
    else:
        target.write_text(text, encoding="utf-8")
    _clear_ws_caches()
    return {"ok": True, "path": rel_path}


_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def _read_rich_or_image(rel_path: str, target: Path, suffix: str, size: int) -> Optional[dict[str, Any]]:
    """PDF, Office, and images open as editor content instead of a binary refusal."""
    if suffix in {".pdf", ".docx", ".pptx", ".xlsx"}:
        if size > 8_000_000:
            return {"ok": False, "error": "That file is over 8 MB.", "path": rel_path, "kind": "rich"}
        try:
            data = target.read_bytes()
            from tools.format_edit import editor_text

            return {
                "ok": True,
                "path": rel_path,
                "file": rel_path,
                "content": editor_text(target.name, data),
                "kind": "rich",
            }
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc), "path": rel_path, "kind": "rich"}
    if suffix not in _IMAGE_MIME:
        return None
    if size > 2_000_000:
        return {"ok": False, "error": "That image is over 2 MB.", "path": rel_path, "kind": "image"}
    try:
        import base64

        data = target.read_bytes()
        from tools.format_edit import read_rich_text

        return {
            "ok": True,
            "path": rel_path,
            "file": rel_path,
            "content": read_rich_text(target.name, data),
            "kind": "image",
            "image": f"data:{_IMAGE_MIME[suffix]};base64,{base64.b64encode(data).decode('ascii')}",
        }
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": rel_path, "kind": "image"}


def snapshot() -> dict[str, Any]:
    root = _root()
    text = build_repository_snapshot(str(root))
    rels = list_rel_paths()
    return {
        "ok": True,
        "path": str(root),
        "label": root.name,
        "snapshot": text,
        "rel_paths": rels,
    }
