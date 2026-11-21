"""Isolated workspace overlay: edits stay off the user's tree until apply/export."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Any, Optional

_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "dist",
        "build",
        ".next",
        "target",
        ".idea",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "gold",
    }
)


def normalize_rel(rel_path: str) -> str:
    p = (rel_path or "").replace("\\", "/").strip().lstrip("/")
    if not p or p.startswith("..") or ".." in Path(p).parts:
        raise ValueError("Invalid relative path.")
    return p


_READ_PREFIX = re.compile(r"^(\d+)\|")


def _strip_read_prefixes(text: str) -> str | None:
    """Drop `12|` prefixes that read_file prints. None when the text is not that shape."""
    if not text:
        return None
    lines = text.splitlines()
    nonempty = [line for line in lines if line.strip()]
    if not nonempty or any(_READ_PREFIX.match(line) is None for line in nonempty):
        return None
    stripped = []
    for line in lines:
        match = _READ_PREFIX.match(line)
        stripped.append(line[match.end() :] if match else line)
    out = "\n".join(stripped)
    if text.endswith("\n"):
        out += "\n"
    return out


def _copy_context(source: str, old: str) -> str:
    """A few real lines around the closest miss, without line-number prefixes."""
    needle = ""
    for line in (old or "").splitlines():
        cleaned = _READ_PREFIX.sub("", line).strip()
        if len(cleaned) >= 6:
            needle = cleaned[:80]
            break
    if not needle:
        return ""
    lines = source.splitlines()
    key = needle[:24]
    for index, line in enumerate(lines):
        if key and key in line:
            start = max(0, index - 2)
            end = min(len(lines), index + 6)
            return "\n".join(lines[start:end])
    return ""


def resolve_under(root: Path, rel_path: str) -> Path:
    base = Path(root).resolve()
    rel = normalize_rel(rel_path)
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError as e:
        raise ValueError("Path escapes the workspace root.") from e
    return target


def _extra_link_error(target: Path) -> str | None:
    """A second directory entry can name this file outside the project.

    A missing path is allowed so a new in-project file can still be stored.
    """
    message = "That file has another name outside this check."
    try:
        if not target.is_file():
            return None
    except FileNotFoundError:
        return None
    except OSError:
        return message
    try:
        nlink = getattr(target.stat(), "st_nlink", 1)
        if int(nlink) > 1:
            return message
    except FileNotFoundError:
        return None
    except (OSError, TypeError, ValueError):
        return message
    return None


def _disk_text_window(target: Path, *, start: int, cap: int, max_bytes: int, size: int) -> dict[str, Any]:
    """Lines in the requested window. Bytes past the window stay unread when the file continues."""
    chunk: list[str] = []
    total = 0
    # QA-58: stream to the requested window. max_bytes bounds a single line, not how far into the file a window may start.
    budget = size
    stopped = False

    def add_line(part: bytes) -> None:
        nonlocal total
        total += 1
        if start <= total < start + cap:
            chunk.append(part.decode("utf-8", errors="replace").rstrip("\r"))

    with target.open("rb") as handle:
        seen = 0
        first = handle.read(min(8192, budget)) if budget else b""
        if b"\0" in first:
            return {"ok": False, "error": "Binary file."}
        seen = len(first)
        parts = first.split(b"\n")
        pending = parts.pop()
        for part in parts:
            add_line(part)
            if total >= start + cap - 1 and size > seen:
                stopped = True
                break
        while not stopped and seen < budget:
            block = handle.read(min(65536, budget - seen))
            if not block:
                break
            seen += len(block)
            pending += block
            more = pending.split(b"\n")
            pending = more.pop()
            for part in more:
                add_line(part)
                if total >= start + cap - 1 and size > seen:
                    stopped = True
                    break
            if len(pending) > max_bytes:
                stopped = True
                pending = b""
                break
        if not stopped and pending and seen >= size:
            add_line(pending)
        elif not stopped and pending and seen < size and seen < max_bytes:
            add_line(pending)
    numbered = "\n".join(f"{i}|{line}" for i, line in enumerate(chunk, start=start))
    return {
        "ok": True,
        "content": numbered,
        "line_count": total,
        "truncated": stopped or size > max_bytes or (start - 1 + cap < total),
    }


_SNAPSHOT_MAX = 1_000_000


class OverlayWorkspace:
    """Read-through filesystem with in-memory writes, deletes, and prometheus-file export."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise ValueError(f"Workspace is not a directory: {self.root}")
        self.files: dict[str, str] = {}
        self.blobs: dict[str, bytes] = {}
        self.deleted: set[str] = set()

    def list_rel_paths(self, max_files: int = 4000) -> list[str]:
        out: list[str] = []
        from tools.workspace_io import walk_tree

        for dirpath, dirnames, filenames in walk_tree(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIR_NAMES and not d.startswith("."))
            rel_dir = Path(dirpath).relative_to(self.root)
            for fn in sorted(filenames):
                if fn.startswith("."):
                    continue
                rp = (rel_dir / fn).as_posix() if rel_dir.parts else fn
                if rp in self.deleted:
                    continue
                out.append(rp)
                if len(out) >= max_files:
                    break
            if len(out) >= max_files:
                break
        for rel in self.files:
            if rel not in out and rel not in self.deleted:
                out.append(rel)
        for rel in self.blobs:
            if rel not in out and rel not in self.deleted:
                out.append(rel)
        return sorted(set(out))

    def exists(self, rel_path: str) -> bool:
        rel = normalize_rel(rel_path)
        if rel in self.deleted:
            return False
        if rel in self.files or rel in self.blobs:
            return True
        return resolve_under(self.root, rel).is_file()

    def read(self, rel_path: str, *, offset: int = 1, limit: int = 0, max_bytes: int = 100_000) -> dict[str, Any]:
        from tools.agentignore import deny_reason

        rel = normalize_rel(rel_path)
        blocked = deny_reason(rel, root=self.root)
        if blocked:
            return {"ok": False, "error": blocked, "path": rel}
        if rel in self.deleted:
            return {"ok": False, "error": "File deleted in this session.", "path": rel}
        if rel in self.blobs:
            return {
                "ok": False,
                "error": "Binary office file.",
                "path": rel,
                "bytes": len(self.blobs[rel]),
            }
        if rel in self.files:
            text = self.files[rel]
            bounded = False
        else:
            target = resolve_under(self.root, rel)
            linked = _extra_link_error(target)
            if linked:
                return {"ok": False, "error": linked, "path": rel}
            if not target.is_file():
                return {"ok": False, "error": "File not found.", "path": rel}
            try:
                size = target.stat().st_size
            except OSError as e:
                return {"ok": False, "error": str(e), "path": rel}
            bounded = size > max_bytes
            if bounded and not (limit and int(limit) > 0):
                return {
                    "ok": False,
                    "error": (
                        f"File is {size} bytes, over the {max_bytes} byte read cap. "
                        "Pass a small limit and an offset instead of reading it whole."
                    ),
                    "path": rel,
                    "bytes": size,
                }
            start = max(1, int(offset or 1))
            cap = int(limit) if limit and int(limit) > 0 else 400
            cap = max(1, min(cap, 2000))
            try:
                window = _disk_text_window(target, start=start, cap=cap, max_bytes=max_bytes, size=size)
            except OSError as e:
                return {"ok": False, "error": str(e), "path": rel}
            if not window.get("ok"):
                return {"ok": False, "error": window.get("error") or "Binary file.", "path": rel}
            return {
                "ok": True,
                "path": rel,
                "content": window["content"],
                "line_count": window["line_count"],
                "offset": start,
                "truncated": window["truncated"],
                "raw": None,
            }
        lines = text.splitlines()
        start = max(1, int(offset or 1))
        cap = int(limit) if limit and int(limit) > 0 else 400
        cap = max(1, min(cap, 2000))
        chunk = lines[start - 1 : start - 1 + cap]
        truncated = bounded or (start - 1 + cap < len(lines))
        numbered = "\n".join(f"{i}|{line}" for i, line in enumerate(chunk, start=start))
        return {
            "ok": True,
            "path": rel,
            "content": numbered,
            "line_count": len(lines),
            "offset": start,
            "truncated": truncated,
            "raw": text if (not truncated and len(text) <= 8000) else None,
        }

    def raw_text(self, rel_path: str) -> str:
        rel = normalize_rel(rel_path)
        if rel in self.deleted:
            raise FileNotFoundError(rel)
        if rel in self.blobs:
            raise ValueError("Binary office file.")
        if rel in self.files:
            return self.files[rel]
        target = resolve_under(self.root, rel)
        linked = _extra_link_error(target)
        if linked:
            raise ValueError(linked)
        try:
            size = target.stat().st_size
        except OSError:
            raise
        if size > _SNAPSHOT_MAX:
            raise ValueError(f"File is {size} bytes, over the {_SNAPSHOT_MAX} byte read cap.")
        with target.open("rb") as handle:
            if b"\x00" in handle.read(8192):
                raise ValueError("Binary file.")
        return target.read_text(encoding="utf-8")

    def _decisions_block(self, rel: str) -> dict[str, Any] | None:
        from tools.product_asks import resolved_decisions_reason

        target = None
        try:
            target = resolve_under(self.root, rel)
        except (OSError, ValueError):
            target = None
        reason = resolved_decisions_reason(rel, target, self.root)
        if not reason:
            return None
        return {"ok": False, "error": reason, "path": rel}

    def write(self, rel_path: str, content: str) -> dict[str, Any]:
        rel = normalize_rel(rel_path)
        blocked = self._decisions_block(rel)
        if blocked:
            return blocked
        try:
            target = resolve_under(self.root, rel)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "path": rel}
        linked = _extra_link_error(target)
        if linked:
            return {"ok": False, "error": linked, "path": rel}
        self.deleted.discard(rel)
        self.blobs.pop(rel, None)
        self.files[rel] = content if isinstance(content, str) else str(content or "")
        return {"ok": True, "path": rel, "bytes": len(self.files[rel].encode("utf-8"))}

    def write_bytes(self, rel_path: str, data: bytes) -> dict[str, Any]:
        """Store a binary office file. apply_to_root writes the bytes unchanged."""
        try:
            rel = normalize_rel(rel_path)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "path": rel_path}
        if not isinstance(data, (bytes, bytearray)) or not data:
            return {"ok": False, "error": "office file bytes required", "path": rel}
        blocked = self._decisions_block(rel)
        if blocked:
            return blocked
        try:
            target = resolve_under(self.root, rel)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "path": rel}
        linked = _extra_link_error(target)
        if linked:
            return {"ok": False, "error": linked, "path": rel}
        self.deleted.discard(rel)
        self.files.pop(rel, None)
        self.blobs[rel] = bytes(data)
        return {"ok": True, "path": rel, "bytes": len(self.blobs[rel])}

    def delete(self, rel_path: str) -> dict[str, Any]:
        rel = normalize_rel(rel_path)
        blocked = self._decisions_block(rel)
        if blocked:
            return blocked
        try:
            target = resolve_under(self.root, rel)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "path": rel}
        linked = _extra_link_error(target)
        if linked:
            return {"ok": False, "error": linked, "path": rel}
        self.files.pop(rel, None)
        self.blobs.pop(rel, None)
        self.deleted.add(rel)
        return {"ok": True, "path": rel, "deleted": True}

    def apply_patch(self, rel_path: str, old: str, new: str) -> dict[str, Any]:
        from tools.patch_apply import apply_unique_replace

        rel = normalize_rel(rel_path)
        try:
            current = self.raw_text(rel)
        except (OSError, FileNotFoundError, ValueError) as e:
            return {"ok": False, "error": str(e), "path": rel}
        result = apply_unique_replace(current, old, new)
        if not result.get("ok"):
            stripped_old = _strip_read_prefixes(old)
            if stripped_old and stripped_old != old:
                stripped_new = _strip_read_prefixes(new)
                new_text = stripped_new if stripped_new is not None else new
                retry = apply_unique_replace(current, stripped_old, new_text)
                if retry.get("ok"):
                    saved = self.write(rel, retry["content"])
                    if not saved.get("ok"):
                        return saved
                    return {
                        "ok": True,
                        "path": rel,
                        "replacements": retry.get("replacements", 1),
                        "recovered": "line_prefixes",
                    }
            context = _copy_context(current, old)
            extra: dict[str, Any] = {}
            if context:
                extra["context"] = context[:800]
                if not result.get("hint"):
                    extra["hint"] = "copy this block without line numbers:\n" + context[:500]
            return {**result, "path": rel, **extra}
        saved = self.write(rel, result["content"])
        if not saved.get("ok"):
            return saved
        return {"ok": True, "path": rel, "replacements": result.get("replacements", 1)}

    def changed_paths(self) -> list[str]:
        return sorted(set(self.files) | set(self.blobs) | self.deleted)

    def prometheus_file_fences(self) -> str:
        blocks: list[str] = []
        for rel in sorted(self.files):
            body = self.files[rel]
            if not body.endswith("\n"):
                body += "\n"
            blocks.append(f"```prometheus-file:{rel}\n{body}```")
        for rel in sorted(self.blobs):
            blocks.append(f"`{rel}` is a binary office file ({len(self.blobs[rel])} bytes).")
        return "\n\n".join(blocks)

    def tree_summary(self, max_files: int = 200) -> str:
        paths = self.list_rel_paths(max_files=max_files)
        extra = "…" if len(paths) >= max_files else ""
        return "\n".join(paths) + extra

    def materialize(self, dest: str | Path, *, include_all: bool = True) -> Path:
        dest_p = Path(dest)
        if dest_p.exists():
            shutil.rmtree(dest_p)
        dest_p.mkdir(parents=True, exist_ok=True)

        def _ignore(directory: str, names: list[str]) -> set[str]:
            from tools.workspace_io import skip_linked_names

            skipped = {n for n in names if n in _SKIP_DIR_NAMES or n.startswith(".")}
            skipped.update(skip_linked_names(directory, names))
            return skipped

        if include_all:
            shutil.copytree(self.root, dest_p, dirs_exist_ok=True, ignore=_ignore)
        for rel in self.deleted:
            if self._decisions_block(rel):
                continue
            target = dest_p / rel
            if target.is_file():
                target.unlink()
        for rel, content in self.files.items():
            if self._decisions_block(rel):
                continue
            target = dest_p / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        for rel, data in self.blobs.items():
            if self._decisions_block(rel):
                continue
            target = dest_p / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return dest_p

    def originals_for_changed(self) -> dict[str, Any]:
        """Disk snapshots for changed paths (call before apply_to_root)."""
        import base64

        out: dict[str, Any] = {}
        for rel in self.changed_paths():
            if rel in self.blobs:
                rec: dict[str, Any] = {"deleted": rel in self.deleted, "after": "", "binary": True}
                try:
                    target = resolve_under(self.root, rel)
                    if target.is_file():
                        size = target.stat().st_size
                        if size > _SNAPSHOT_MAX:
                            rec["before_b64"] = None
                            rec["before"] = None
                            rec["skipped"] = True
                        else:
                            rec["before_b64"] = base64.b64encode(target.read_bytes()).decode("ascii")
                            rec["before"] = None
                    else:
                        rec["before"] = ""
                except (OSError, ValueError):
                    rec["before"] = ""
                out[rel] = rec
                continue
            rec = {"deleted": rel in self.deleted, "after": self.files.get(rel)}
            try:
                target = resolve_under(self.root, rel)
                if target.is_file() and target.stat().st_size > _SNAPSHOT_MAX:
                    rec["before"] = None
                    rec["skipped"] = True
                else:
                    rec["before"] = target.read_text(encoding="utf-8") if target.is_file() else ""
            except (OSError, ValueError):
                rec["before"] = ""
            out[rel] = rec
        return out

    def apply_to_root(self, *, skip: Optional[set[str]] = None) -> list[str]:
        from coding_v2.patches import apply_files

        if not _overlay_commit_allowed():
            self.last_apply = {"status": "rejected", "path": "", "paths": []}
            return []
        held = skip or set()
        items: list[dict[str, Any]] = []
        for rel in self.deleted:
            if rel in held or self._decisions_block(rel):
                continue
            target = resolve_under(self.root, rel)
            if not target.is_file():
                continue
            items.append(
                {
                    "path": rel,
                    "delete": True,
                    "expected_hash": hashlib.sha256(target.read_bytes()).hexdigest(),
                }
            )
        for rel, content in self.files.items():
            if rel in held or self._decisions_block(rel):
                continue
            items.append(self._apply_item(rel, self._text_bytes(content)))
        for rel, data in self.blobs.items():
            if rel in held or self._decisions_block(rel):
                continue
            items.append(self._apply_item(rel, data))
        result = apply_files(self.root, items, live_write=True)
        self.last_apply = {
            "status": result.get("status") or "",
            "path": result.get("path") or "",
            "paths": list(result.get("paths") or []),
        }
        _record_overlay_outcome(result)
        if result.get("status") != "committed":
            return []
        return list(result.get("paths") or [])

    def _text_bytes(self, content: str) -> bytes:
        text = content if isinstance(content, str) else str(content)
        if os.linesep != "\n":
            text = text.replace("\n", os.linesep)
        return text.encode("utf-8")

    def _apply_item(self, rel: str, payload: bytes) -> dict[str, Any]:
        target = resolve_under(self.root, rel)
        if target.is_file():
            return {
                "path": rel,
                "new_bytes": payload,
                "expected_hash": hashlib.sha256(target.read_bytes()).hexdigest(),
            }
        return {"path": rel, "new_bytes": payload, "create": True}


def _mode_may_live_write() -> bool:
    from agents.execution_policy import get_run_mode
    from coding_v2.policy import permission_policy_for_mode

    return bool(permission_policy_for_mode(get_run_mode()).modify_live_repo)


def _overlay_commit_allowed() -> bool:
    """A bound coding task may copy onto the project only while it is committing."""
    from config import coding_engine_v2_enabled

    if not coding_engine_v2_enabled():
        return True
    from coding_v2.orchestrator import current_task

    task = current_task()
    if task is None:
        return True
    try:
        task.refresh()
    except Exception:
        return False
    if str(task.view.state or "") != "COMMITTING":
        return False
    return _mode_may_live_write()


def _record_overlay_outcome(result: dict[str, Any]) -> None:
    from config import coding_engine_v2_enabled

    if not coding_engine_v2_enabled():
        return
    from coding_v2.orchestrator import current_task

    task = current_task()
    if task is None:
        return
    try:
        task.refresh()
    except Exception:
        return
    status = str(result.get("status") or "")
    attempt = f"overlay-apply:{task.view.seq}"
    if status == "committed" and task.view.state == "COMMITTING":
        task.view = task.store.observe_commit(
            task.id,
            attempt,
            "committed",
            outcome=str(result.get("outcome") or "unverified"),
        )
    elif status == "conflict" and task.view.state == "COMMITTING":
        task.view = task.store.observe_commit(task.id, attempt, "conflict")
