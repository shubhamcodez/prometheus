"""Extra repos, hunk approval, profiles, worktree fan-out, and a workspace watch."""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

_EXTRA_ROOTS_MAX = 64_000
_EXTRA_ROOTS_LIMIT = 32


def _extra_root_lines(path: Path) -> list[str] | None:
    """Root lines, or None when the file is too large to use a partial list."""
    try:
        if not path.is_file():
            return []
        if path.stat().st_size > _EXTRA_ROOTS_MAX:
            return None
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            text = handle.read(_EXTRA_ROOTS_MAX)
            more = handle.read(1)
    except OSError:
        return []
    if more:
        return None
    return text.splitlines()[:_EXTRA_ROOTS_LIMIT]


def extra_roots(primary: Path | str | None) -> list[tuple[str, Path]]:
    """Lines in `.prometheus/extra-roots` are `name=absolute path`."""
    if not primary:
        return []
    lines = _extra_root_lines(Path(primary) / ".prometheus" / "extra-roots")
    if not lines:
        return []
    out: list[tuple[str, Path]] = []
    for line in lines:
        raw = line.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        name, dest = raw.split("=", 1)
        name = name.strip()
        folder = Path(dest.strip()).expanduser()
        if name and folder.is_dir():
            out.append((name, folder))
    return out


def resolve_repo_file(primary: Path | str, spec: str) -> tuple[Path, str] | None:
    """`repo:rel` reads from an extra root. A bare relative path uses the primary repo."""
    text = (spec or "").replace("\\", "/").strip()
    if ":" not in text:
        return Path(primary), text
    name, rel = text.split(":", 1)
    for label, folder in extra_roots(primary):
        if label == name.strip():
            return folder, rel.strip().lstrip("/")
    return None


def add_extra_root(primary: Path | str, name: str, folder: Path | str) -> dict[str, Any]:
    """Link another repo into this session. Later reads use `name:path`."""
    label = "".join(ch for ch in (name or "") if ch.isalnum() or ch in "-_")
    dest = Path(folder).expanduser()
    if not label:
        return {"ok": False, "error": "Name the repo with letters, numbers, or dashes."}
    if not dest.is_dir():
        return {"ok": False, "error": "That folder is not a directory."}
    path = Path(primary) / ".prometheus" / "extra-roots"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = _extra_root_lines(path)
    if lines is None:
        return {"ok": False, "error": "The extra-roots file is too large."}
    kept = [line for line in lines if not line.strip().startswith(f"{label}=")]
    kept.append(f"{label}={dest}")
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return {"ok": True, "name": label, "path": str(dest)}


_HUNKS: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
_HUNK_MAX = 8
# QA-70: the SWE goal that paused on a staged hunk, keyed by the hunk's path. Approving the
# last hunk of that path hands the goal back so the chat resumes without a re-prompt.
_PAUSED_GOALS: OrderedDict[str, str] = OrderedDict()


def _goal_key(path: str) -> str:
    return str(path or "").replace("\\", "/").strip().lstrip("./").lower()


def note_paused_goal(path: str, goal: str) -> None:
    key = _goal_key(path)
    try:
        # build27 UI: the raw goal carried the WORKSPACE SKILLS catalog, so the resumed turn
        # was routed to Google Workspace. Keep only the user's own words.
        from tools.skills import display_goal

        goal = display_goal(goal) or goal
    except Exception:
        pass
    goal = str(goal or "").split("\n\nWORKSPACE SKILLS", 1)[0]
    if not key or not goal.strip():
        return
    _PAUSED_GOALS[key] = str(goal)[:4000]
    _PAUSED_GOALS.move_to_end(key)
    while len(_PAUSED_GOALS) > _HUNK_MAX:
        _PAUSED_GOALS.popitem(last=False)


def take_paused_goal(path: str) -> str:
    return _PAUSED_GOALS.pop(_goal_key(path), "")


def _remember_hunks(key: str, hunks: list[dict[str, Any]]) -> None:
    _HUNKS[key] = hunks
    _HUNKS.move_to_end(key)
    while len(_HUNKS) > _HUNK_MAX:
        oldest = next(iter(_HUNKS))
        if oldest == key:
            break
        _HUNKS.pop(oldest, None)


def stage_hunks(path: str, diff: str) -> list[dict[str, Any]]:
    """Split a unified diff into hunks. Writes stay blocked until each hunk is approved."""
    hunks: list[dict[str, Any]] = []
    current: list[str] = []
    lines = (diff or "").splitlines()
    if any(line.startswith("@@") for line in lines):
        lines = lines[next(i for i, line in enumerate(lines) if line.startswith("@@")) :]
    for line in lines:
        if line.startswith("@@") and current:
            hunks.append({"id": str(len(hunks) + 1), "text": "\n".join(current), "approved": False})
            current = [line]
        else:
            current.append(line)
    if current:
        hunks.append({"id": str(len(hunks) + 1), "text": "\n".join(current), "approved": False})
    _remember_hunks(path.replace("\\", "/"), hunks)
    return hunks


def approve_hunk(path: str, hunk_id: str) -> dict[str, Any]:
    key = path.replace("\\", "/")
    rows = _HUNKS.get(key) or []
    found = False
    for row in rows:
        if row["id"] == str(hunk_id):
            row["approved"] = True
            found = True
    return {"ok": found, "path": key, "open": [row["id"] for row in rows if not row["approved"]]}


def begin_patch_approval(path: str, old: str, new: str) -> dict[str, Any]:
    """Hold a patch until every hunk of this exact change is approved, then allow the write."""
    import difflib

    key = path.replace("\\", "/")
    rows = _HUNKS.get(key) or []
    same = bool(rows) and rows[0].get("old") == old and rows[0].get("new") == new
    if same:
        blocked = hunk_block_reason(key)
        if blocked:
            return {
                "action": "ask",
                "error": blocked,
                "hunks": [row["id"] for row in rows if not row.get("approved")],
            }
        _HUNKS.pop(key, None)
        return {"action": "write"}
    if old == new:
        return {"action": "write"}
    diff = "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=key,
            tofile=key,
        )
    )
    hunks = stage_hunks(key, diff or f"@@\n-{old}\n+{new}\n")
    if hunks:
        hunks[0]["old"] = old
        hunks[0]["new"] = new
    return {
        "action": "ask",
        "error": hunk_block_reason(key),
        "hunks": [row["id"] for row in hunks],
    }



def apply_approved_hunks(path: str) -> dict[str, Any]:
    """QA-53: once every hunk of a staged patch is approved, write it.

    Before, approving only flagged the rows. The paused run never resumed, and a
    re-run staged a fresh patch that needed approval again, so nothing landed.
    """
    from tools.workspace_io import read_file, write_file

    key = path.replace("\\", "/")
    rows = _HUNKS.get(key) or []
    if not rows or any(not row.get("approved") for row in rows):
        return {"ok": False, "error": "hunks still open"}
    old = rows[0].get("old")
    new = rows[0].get("new")
    if old is None or new is None:
        return {"ok": False, "error": "no staged change"}
    cur = read_file(key)
    if not cur.get("ok") and not old and new and "not found" in str(cur.get("error") or "").lower():
        # QA-69: a new file staged with old="" failed on approval with "File not found".
        got = write_file(key, new)
        if got.get("ok"):
            _HUNKS.pop(key, None)
        return got
    text = str(cur.get("content") or "") if cur.get("ok") else ""
    if not cur.get("ok"):
        return {"ok": False, "error": cur.get("error") or "could not read file"}
    # QA-66: the overlay reads text with universal newlines, so the staged old/new
    # use LF. A CRLF file on disk never matched and every approval failed.
    crlf = "\r\n" in text
    base = text.replace("\r\n", "\n") if crlf else text
    old_n = old.replace("\r\n", "\n")
    new_n = new.replace("\r\n", "\n")
    if old_n and base.count(old_n) != 1:
        return {"ok": False, "error": "the file changed since the diff was staged; re-run the task"}
    updated = base.replace(old_n, new_n, 1) if old_n else new_n
    # write_file uses text mode, which already turns LF into CRLF on Windows.
    if crlf and os.linesep != "\r\n":
        updated = updated.replace("\n", "\r\n")
    got = write_file(key, updated)
    if got.get("ok"):
        _HUNKS.pop(key, None)
    return got

def hunk_block_reason(path: str) -> str | None:
    key = path.replace("\\", "/")
    rows = _HUNKS.get(key) or []
    open_ids = [row["id"] for row in rows if not row["approved"]]
    if not open_ids:
        return None
    return f"Approve hunks {', '.join(open_ids)} of {key} before the next write."


def list_open_hunks() -> list[dict[str, str]]:
    open_rows: list[dict[str, str]] = []
    for path, rows in _HUNKS.items():
        for row in rows:
            if not row.get("approved"):
                open_rows.append({"path": path, "id": str(row.get("id"))})
    return open_rows


_PROFILE_MAX = 256_000


def _read_profile_text(path: Path) -> str | None:
    """Config text, or None when the file is too large to copy."""
    try:
        if path.stat().st_size > _PROFILE_MAX:
            return None
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_PROFILE_MAX)
            more = handle.read(1)
    except OSError:
        return None
    if more:
        return None
    return text


def save_profile(name: str) -> dict[str, Any]:
    from config import _invalidate_config_cache, data_root
    from config import _config_yaml_path

    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_")
    if not safe:
        return {"ok": False, "error": "profile name is empty"}
    dest_dir = data_root() / "profiles"
    dest_dir.mkdir(parents=True, exist_ok=True)
    src = _config_yaml_path()
    dest = dest_dir / f"{safe}.yaml"
    if src.is_file():
        text = _read_profile_text(src)
        if text is None:
            return {"ok": False, "error": "The settings file is too large to save as a profile."}
        dest.write_text(text, encoding="utf-8")
    else:
        dest.write_text("run_mode: ask\n", encoding="utf-8")
    _invalidate_config_cache()
    return {"ok": True, "profile": safe}


def switch_profile(name: str) -> dict[str, Any]:
    from config import _config_yaml_path, _invalidate_config_cache, data_root

    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_")
    src = data_root() / "profiles" / f"{safe}.yaml"
    if not src.is_file():
        return {"ok": False, "error": "unknown profile"}
    dest = _config_yaml_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = _read_profile_text(src)
    if text is None:
        return {"ok": False, "error": "That profile is too large to restore."}
    dest.write_text(text, encoding="utf-8")
    _invalidate_config_cache()
    return {"ok": True, "profile": safe}


def fan_worktrees(root: Path | str, count: int, rel_paths: list[str]) -> list[str]:
    """Copy the named files into isolated temp directories, one per slot."""
    import tempfile

    base = Path(root).resolve()
    made: list[str] = []
    slots = max(1, min(8, int(count)))
    for i in range(slots):
        dest = Path(tempfile.mkdtemp(prefix=f"prometheus-wt-{i}-"))
        for rel in rel_paths:
            try:
                src = (base / rel).resolve()
                src.relative_to(base)
            except (OSError, ValueError):
                continue
            if not src.is_file():
                continue
            # os.lstat sees the extra name. copy2 would write those bytes as a new file.
            try:
                info = os.lstat(src)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        made.append(str(dest))
    return made


def parse_fan_args(extra: str) -> tuple[int, str]:
    """`/fan 3 fix the parser` is three worktrees and that task. A bare task uses two."""
    parts = (extra or "").split()
    if not parts:
        return 2, ""
    if parts[0].isdigit():
        return max(1, min(8, int(parts[0]))), " ".join(parts[1:]).strip()
    return 2, (extra or "").strip()


def fan_prompt(path: str, task: str) -> str:
    return f"Isolated worktree: {path}\nTask: {task}"


def parse_fan_prompt(prompt: str) -> tuple[str, str]:
    path = ""
    task = ""
    for line in (prompt or "").splitlines():
        if line.startswith("Isolated worktree:"):
            path = line.split(":", 1)[1].strip()
        elif line.startswith("Task:"):
            task = line.split(":", 1)[1].strip()
    return path, task


def write_fan_brief(paths: list[str], task: str) -> None:
    """Leave the assignment inside each isolated tree."""
    text = (task or "").strip()
    if not text:
        return
    body = f"# Fan task\n\n{text}\n"
    for path in paths:
        dest = Path(path)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "FAN.md").write_text(body, encoding="utf-8")


def open_fan_panes(paths: list[str], *, chat_id: str = "", task: str = "") -> list[dict[str, str]]:
    """One running pane per isolated worktree, on the current run."""
    from agents.run_control import current_run_id, register_child, set_current_ids, set_live_status, start_run

    rid = current_run_id()
    if not rid:
        rec = start_run(chat_id=chat_id or "")
        rid = str(rec.get("run_id") or "")
        set_current_ids(run_id=rid, chat_id=chat_id or "")
    shown = (task or "").strip()
    panes: list[dict[str, str]] = []
    for path in paths:
        label = Path(path).name or "worktree"
        line = f"{shown} · {path}" if shown else str(path)
        pane = register_child(rid, name=str(path), agent=label, line=line) or ""
        panes.append({"path": str(path), "pane": pane, "agent": label, "line": line})
    if panes:
        set_live_status(rid, f"{len(panes)} worktrees")
    return panes


def fan_git_worktrees(root: Path | str, count: int) -> list[str]:
    """Add detached git worktrees when this folder is a repository."""
    import subprocess

    from agents.run_control import active_stop_reason
    from tools.win_subprocess import popen_hidden

    if active_stop_reason():
        return []
    base = Path(root)
    slots = max(1, min(8, int(count)))
    if not (base / ".git").exists() or shutil.which("git") is None:
        return fan_worktrees(base, slots, [p.name for p in base.glob("*") if p.is_file()][:20])
    made: list[str] = []
    for i in range(slots):
        if active_stop_reason():
            break
        dest = base.parent / f"{base.name}-wt-{i}"
        if dest.exists():
            made.append(str(dest))
            continue
        code = 1
        # QA-51: one branch per worktree (prometheus/wt-<repo>-<i>) so `/worktree merge|discard` can track it;
        # fall back to a detached worktree when that branch already exists.
        for cmd in (
            ["git", "worktree", "add", "-b", f"prometheus/wt-{base.name}-{i}", str(dest), "HEAD"],
            ["git", "worktree", "add", "--detach", str(dest), "HEAD"],
        ):
            try:
                proc = popen_hidden(cmd, cwd=base, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                code = proc.wait()
            except OSError:
                code = 1
            if code == 0:
                break
        if code == 0:
            made.append(str(dest))
    return made


_STAMPS: OrderedDict[str, dict[str, str]] = OrderedDict()
_STAMP_MAX = 4
_EVENTS: list[dict[str, str]] = []
_WATCH_SKIP = {".git", "node_modules", "dist", ".prometheus", "__pycache__"}


def _workspace_snapshot(base: Path) -> dict[str, str]:
    """Relative path to mtime and size. Denied files are not read or reported."""
    from tools.agentignore import path_denied, rules_for
    from tools.workspace_io import linked_dir

    ignore_rules = rules_for(base)
    current: dict[str, str] = {}
    if not base.is_dir():
        return current
    stack = [base]
    while stack and len(current) < 400:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in _WATCH_SKIP and not linked_dir(entry.path):
                        stack.append(Path(entry.path))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                rel = Path(entry.path).relative_to(base).as_posix()
                if path_denied(rel, ignore_rules):
                    continue
                st = entry.stat(follow_symlinks=False)
                # Size+mtime alone can miss same-length overwrites on coarse clocks.
                # Fingerprint a short prefix so print(1)→print(2) still wakes.
                token = f"{st.st_mtime_ns}:{st.st_size}"
                if st.st_size <= 65_536:
                    try:
                        with open(entry.path, "rb") as handle:
                            token = f"{token}:{hash(handle.read())}"
                    except OSError:
                        pass
                current[rel] = token
            except OSError:
                continue
    return current


def watch_workspace(root: Path | str) -> list[dict[str, str]]:
    """Record an event naming the files that changed. The first look only sets a baseline."""
    base = Path(root)
    try:
        # Case-fold so Windows RUNNER~1 vs runneradmin do not split the stamp map.
        key = os.path.normcase(str(base.resolve()))
    except OSError:
        key = os.path.normcase(str(base))
    current = _workspace_snapshot(base)
    previous = _STAMPS.get(key)
    _STAMPS[key] = current
    _STAMPS.move_to_end(key)
    while len(_STAMPS) > _STAMP_MAX:
        _STAMPS.popitem(last=False)
    if previous is None:
        return []
    changed = [rel for rel, sig in current.items() if previous.get(rel) != sig]
    changed.extend(rel for rel in previous if rel not in current)
    if not changed:
        return []
    changed.sort()
    stamp = ", ".join(changed[:8])
    if len(changed) > 8:
        stamp += f" (+{len(changed) - 8})"
    event = {"root": key, "stamp": stamp}
    _EVENTS.append(event)
    del _EVENTS[:-40]
    return [event]


def drain_events() -> list[dict[str, str]]:
    found = list(_EVENTS)
    _EVENTS.clear()
    return found


_MCP: dict[str, set[str]] = {}
_MCP_LOADED = False
_MCP_FILE_MAX = 256_000
_MCP_SERVER_MAX = 64
_MCP_TOOL_MAX = 80
_MCP_NAME_MAX = 80
_AI_SEEN: OrderedDict[str, set[tuple[str, int, str]]] = OrderedDict()
_AI_READY: set[str] = set()
_AI_ROOT_MAX = 4
_AI_SEEN_MAX = 80


def _ai_seen(base: str) -> set[tuple[str, int, str]]:
    seen = _AI_SEEN.get(base)
    if seen is None:
        seen = set()
        _AI_SEEN[base] = seen
    else:
        _AI_SEEN.move_to_end(base)
    while len(_AI_SEEN) > _AI_ROOT_MAX:
        old, _rows = _AI_SEEN.popitem(last=False)
        _AI_READY.discard(old)
    return seen


def _plugin_approvals_path() -> Path | None:
    try:
        from plugins.store import plugins_root

        return plugins_root() / "approvals.json"
    except Exception:
        return None


def _load_plugin_approvals() -> None:
    global _MCP_LOADED
    if _MCP_LOADED:
        return
    _MCP_LOADED = True
    path = _plugin_approvals_path()
    if path is None or not path.is_file():
        return
    try:
        if path.stat().st_size > _MCP_FILE_MAX:
            return
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_MCP_FILE_MAX)
            if handle.read(1):
                return
        data = json.loads(text)
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return
    loaded = 0
    for server, tools in data.items():
        if loaded >= _MCP_SERVER_MAX:
            break
        key = str(server).strip()
        if not key.startswith("plg_") or not isinstance(tools, list):
            continue
        names: set[str] = set()
        for name in tools:
            if len(names) >= _MCP_TOOL_MAX:
                break
            text_name = str(name).strip()[:_MCP_NAME_MAX]
            if text_name:
                names.add(text_name)
        if names:
            _MCP[key] = names
            loaded += 1


def _approvals_replace_ok(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _MCP_FILE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_MCP_FILE_MAX)
            if handle.read(1):
                return False
        data = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, dict)


def _save_plugin_approvals() -> None:
    path = _plugin_approvals_path()
    if path is None:
        return
    if not _approvals_replace_ok(path):
        return
    payload = {
        server: sorted(names)
        for server, names in _MCP.items()
        if server.startswith("plg_") and names
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


def approve_mcp_tool(server: str, tool: str) -> dict[str, Any]:
    key = (server or "").strip()
    name = (tool or "").strip()[:_MCP_NAME_MAX]
    if not key or not name:
        return {"ok": False, "error": "server and tool are required"}
    _load_plugin_approvals()
    held = _MCP.get(key)
    if held is not None and name not in held and len(held) >= _MCP_TOOL_MAX:
        return {"ok": False, "error": "Too many MCP tools are approved for that server."}
    if key not in _MCP and len(_MCP) >= _MCP_SERVER_MAX:
        return {"ok": False, "error": "Too many MCP servers are approved."}
    _MCP.setdefault(key, set()).add(name)
    if key.startswith("plg_"):
        _save_plugin_approvals()
    return {"ok": True, "server": key, "tool": name}


def mcp_block_reason(server: str, tool: str) -> str | None:
    _load_plugin_approvals()
    key = (server or "").strip()
    name = (tool or "").strip()[:_MCP_NAME_MAX]
    if name in _MCP.get(key, set()):
        return None
    return f"Approve MCP tool {key}/{name} before calling it."


def approved_mcp_tools(server: str) -> list[str]:
    _load_plugin_approvals()
    key = (server or "").strip()
    return sorted(name for name in _MCP.get(key, set()) if name)


def forget_mcp_server(server: str) -> None:
    """Drop a personal plugin's saved tool approvals when that plugin is removed."""
    _load_plugin_approvals()
    key = (server or "").strip()
    if not key:
        return
    _MCP.pop(key, None)
    if key.startswith("plg_"):
        _save_plugin_approvals()


def _mcp_servers(root: Path | str) -> dict[str, Any]:
    path = Path(root) / ".prometheus" / "mcp.json"
    try:
        if not path.is_file() or path.stat().st_size > _MCP_FILE_MAX:
            return {}
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_MCP_FILE_MAX)
            if handle.read(1):
                return {}
        data = json.loads(text)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


_MCP_BODY_MAX = 2_000_000


def _post_mcp(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    import urllib.request

    from tools.web_research import mcp_http_url_allowed, mcp_urlopen

    target = (url or "").strip()
    if not mcp_http_url_allowed(target):
        raise RuntimeError(
            "Refusing that MCP address (private, link-local, or metadata hosts are blocked)."
        )
    req = urllib.request.Request(
        target,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # Fail closed on redirects so a public MCP URL cannot bounce to metadata/LAN.
    with mcp_urlopen(req, timeout=20) as resp:
        raw = resp.read(_MCP_BODY_MAX + 1)
    if len(raw) > _MCP_BODY_MAX:
        raise RuntimeError("The MCP server sent a response that is too large.")
    body = raw.decode("utf-8", errors="replace")
    parsed = json.loads(body) if body else {}
    return parsed if isinstance(parsed, dict) else {"raw": body}


def call_mcp_tool(root: Path | str, server: str, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call one approved MCP tool. Other tools on that server stay blocked."""
    reason = mcp_block_reason(server, tool)
    if reason:
        return {"ok": False, "ask": True, "error": reason}
    from plugins.store import enabled_mcp_target

    target = enabled_mcp_target(server)
    if target:
        from plugins.mcp_client import call_tool

        try:
            return call_tool(target, tool, arguments or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc), "server": server, "tool": tool}
    spec = _mcp_servers(root).get((server or "").strip())
    url = str((spec or {}).get("url") or "").strip() if isinstance(spec, dict) else ""
    if not url:
        return {"ok": False, "error": f"No URL configured for MCP server {server}. Add it to .prometheus/mcp.json."}
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments or {}},
    }
    try:
        result = _post_mcp(url, payload)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "server": server, "tool": tool}
    return {"ok": True, "server": server, "tool": tool, "result": result}


_PROPOSAL_MAX = 200_000


def take_architect_proposal(root: Path | str) -> str:
    """Read the architect proposal once, then move it aside so the next run does not apply it again."""
    path = Path(root) / ".prometheus" / "architect-proposal.md"
    if not path.is_file():
        return ""
    applied = path.with_name("architect-proposal.applied.md")
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    if size > _PROPOSAL_MAX:
        try:
            path.replace(applied)
        except OSError:
            return ""
        return ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            text = handle.read(_PROPOSAL_MAX)
            more = handle.read(1)
    except OSError:
        return ""
    try:
        path.replace(applied)
    except OSError:
        return ""
    if more:
        return ""
    return text.strip()


_EDITOR_MODEL_MAX = 200


def arm_editor_pass(root: Path | str, model: str) -> dict[str, Any]:
    """Let the next agent run edit. Until this is called, the proposal stays paused."""
    folder = Path(root) / ".prometheus"
    path = folder / "architect-proposal.md"
    chosen = (model or "").strip()[:_EDITOR_MODEL_MAX]
    if not chosen:
        return {"ok": False, "error": "Name an editor model first."}
    if not path.is_file():
        return {"ok": False, "error": "No architect proposal is waiting."}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "editor-armed").write_text(chosen + "\n", encoding="utf-8")
    return {"ok": True, "model": chosen}


def take_editor_pass(root: Path | str) -> dict[str, str]:
    """Consume an armed editor pass. An unarmed proposal stays on disk."""
    folder = Path(root) / ".prometheus"
    armed = folder / "editor-armed"
    if not armed.is_file():
        return {}
    try:
        if armed.stat().st_size > _EDITOR_MODEL_MAX + 2:
            return {}
        with armed.open("r", encoding="utf-8", errors="replace") as handle:
            model = handle.read(_EDITOR_MODEL_MAX + 2).strip()
    except OSError:
        return {}
    if not model:
        return {}
    armed.unlink(missing_ok=True)
    text = take_architect_proposal(root)
    if not text:
        return {}
    return {"model": model, "text": text}


def _handoff_denied(base: Path, porcelain: str) -> list[str]:
    """Paths in a git status that the deny list must not send to a cloud agent."""
    from tools.agentignore import path_denied, rules_for

    ignore_rules = rules_for(base)
    denied: list[str] = []
    for line in porcelain.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip()
        if len(path) >= 2 and path[0] == path[-1] == '"':
            path = path[1:-1]
        path = path.replace("\\", "/")
        if path and path_denied(path, ignore_rules):
            denied.append(path)
    return denied


_HANDOFF_MAX = 1_000_000
_DECISIONS_SCAN = 1_000_000


def _decisions_text(target: Path) -> str:
    """The decisions file, or its newest bytes when it is larger than the scan cap."""
    try:
        size = target.stat().st_size
    except OSError:
        return ""
    if size <= 0:
        return ""
    try:
        with target.open("rb") as handle:
            if size > _DECISIONS_SCAN:
                handle.seek(size - _DECISIONS_SCAN)
            data = handle.read(_DECISIONS_SCAN)
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    if size > _DECISIONS_SCAN:
        cut = text.find("\n")
        if cut >= 0:
            text = text[cut + 1 :]
    return text


def export_handoff(root: Path | str, rel_paths: list[str]) -> dict[str, Any]:
    """Pack file contents so a cloud agent can work, then send them back."""
    from tools.agentignore import deny_reason, rules_for

    base = Path(root)
    ignore_rules = rules_for(base)
    files: dict[str, str] = {}
    skipped: list[str] = []
    base_resolved = base.resolve()
    for rel in rel_paths:
        rel_s = str(rel).replace("\\", "/").lstrip("/")
        if deny_reason(rel_s, root=base, rules=ignore_rules):
            skipped.append(rel_s)
            continue
        path = base / rel_s
        try:
            resolved = path.resolve()
            resolved.relative_to(base_resolved)
        except (OSError, ValueError):
            skipped.append(rel_s)
            continue
        # A hard link resolves inside the project. os.lstat sees the extra name before the file is opened.
        try:
            info = os.lstat(resolved)
        except FileNotFoundError:
            info = None
        except OSError:
            skipped.append(rel_s)
            continue
        if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            skipped.append(rel_s)
            continue
        if not resolved.is_file():
            continue
        try:
            size = resolved.stat().st_size
        except OSError:
            skipped.append(rel_s)
            continue
        if size > _HANDOFF_MAX:
            skipped.append(rel_s)
            continue
        try:
            with resolved.open("rb") as handle:
                head = handle.read(8192)
            if b"\x00" in head:
                skipped.append(rel_s)
                continue
            files[rel_s] = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            skipped.append(rel_s)
    return {"ok": True, "files": files, "skipped": skipped}


def apply_handoff(root: Path | str, files: dict[str, str]) -> dict[str, Any]:
    """Write a cloud agent's returned files. Denied paths are skipped."""
    from agents.execution_policy import deny_if_blocked
    from tools.agentignore import deny_reason, rules_for

    blocked = deny_if_blocked("workspace_write")
    if blocked:
        return blocked
    base = Path(root)
    ignore_rules = rules_for(base)
    written: list[str] = []
    skipped: list[str] = []
    for rel, text in files.items():
        rel_s = str(rel).replace("\\", "/").lstrip("/")
        if deny_reason(rel_s, root=base, rules=ignore_rules):
            skipped.append(rel_s)
            continue
        target = (base / rel_s).resolve()
        try:
            target.relative_to(base.resolve())
        except ValueError:
            skipped.append(rel_s)
            continue
        # A hard link resolves inside the project. os.lstat sees the extra name before write_text or an append.
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            info = None
        except OSError:
            skipped.append(rel_s)
            continue
        if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            skipped.append(rel_s)
            continue
        from tools.product_asks import decisions_rewrite_reason, resolved_decisions_reason

        if resolved_decisions_reason(rel_s, target, base):
            # The canonical spelling may append a new line. A hard link or
            # short name is a second directory entry, so it is not a way in.
            if decisions_rewrite_reason(rel_s) is None:
                skipped.append(rel_s)
                continue
            existing = _decisions_text(target) if target.is_file() else ""
            extra = [line for line in str(text).splitlines() if line and line not in existing]
            if not extra:
                skipped.append(rel_s)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a", encoding="utf-8") as handle:
                if existing and not existing.endswith("\n"):
                    handle.write("\n")
                handle.write("\n".join(extra) + "\n")
            written.append(rel_s)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        written.append(rel_s)
    return {"ok": True, "written": written, "skipped": skipped}


_GIT_ERR_MAX = 8_000


def _read_all(stream, sink: list[str]) -> None:
    if stream is None:
        return
    chunks: list[str] = []
    try:
        while True:
            block = stream.read(65536)
            if not block:
                break
            chunks.append(block)
    except Exception:
        pass
    sink.append("".join(chunks))


def _read_err_tail(stream, limit: int, sink: list[str], flag: dict[str, bool]) -> None:
    """Keep the end of stderr. Git puts the failure on the last lines."""
    if stream is None:
        return
    chunks: list[str] = []
    total = 0
    try:
        while True:
            block = stream.read(8192)
            if not block:
                break
            chunks.append(block)
            total += len(block)
            while total > limit + 8192 and len(chunks) > 1:
                total -= len(chunks[0])
                del chunks[0]
                flag["hit"] = True
        text = "".join(chunks)
        if len(text) > limit:
            flag["hit"] = True
            text = text[-limit:]
        sink.append(text)
    except Exception:
        sink.append("")


def _collect_git(proc, err_limit: int):
    import subprocess

    out: list[str] = []
    err: list[str] = []
    flag = {"hit": False}
    threads = [
        threading.Thread(target=_read_all, args=(proc.stdout, out), daemon=True),
        threading.Thread(target=_read_err_tail, args=(proc.stderr, err_limit, err, flag), daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    code = proc.wait()
    for stream in (proc.stdout, proc.stderr, proc.stdin):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
    stderr = err[0] if err else ""
    if flag["hit"]:
        stderr = "…[truncated]…\n" + stderr
    return subprocess.CompletedProcess(proc.args, code, out[0] if out else "", stderr)


def _git(root: Path, *args: str):
    import subprocess

    from agents.run_control import active_stop_reason
    from tools.win_subprocess import popen_hidden

    halt = active_stop_reason()
    if halt:
        return subprocess.CompletedProcess(["git", *args], 1, "", halt)
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "Prometheus")
    env.setdefault("GIT_AUTHOR_EMAIL", "prometheus@localhost")
    env.setdefault("GIT_COMMITTER_NAME", "Prometheus")
    env.setdefault("GIT_COMMITTER_EMAIL", "prometheus@localhost")
    proc = popen_hidden(
        ["git", *args],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    return _collect_git(proc, _GIT_ERR_MAX)


_HANDOFF_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}\Z")


def _handoff_branch(branch: str) -> str | None:
    """A branch name git will not treat as an option or a refspec."""
    text = (branch or "").strip()
    if _HANDOFF_REF.fullmatch(text) is None:
        return None
    if ".." in text or "@{" in text or text.endswith(".lock") or text.endswith("/") or text.endswith("."):
        return None
    if any(part.startswith(".") or part.endswith(".lock") for part in text.split("/")):
        return None
    return text


_REMOTE_URL = re.compile(r"^(?:https?|git|ssh|file)://", re.I)
_REMOTE_SCP = re.compile(r"^[^@\s/]+@[^:\s]+:[^\s]+$")


def _handoff_remote(remote: str) -> str | None:
    """A path or URL. A leading dash or ext:: helper is not a remote name."""
    text = (remote or "").strip()
    if not text or text.startswith("-") or any(ch in text for ch in "\r\n\x00"):
        return None
    if "::" in text:
        return None
    if _REMOTE_URL.match(text) or _REMOTE_SCP.match(text):
        return text
    if "://" in text:
        return None
    return text


def push_handoff_branch(root: Path | str, remote: str, branch: str = "prometheus/handoff") -> dict[str, Any]:
    """Commit the workspace and push `branch` to `remote` for a cloud agent."""
    safe_remote = _handoff_remote(remote)
    safe_branch = _handoff_branch(branch)
    if safe_remote is None:
        return {"ok": False, "error": "The remote has to be a path or URL."}
    if safe_branch is None:
        return {"ok": False, "error": "The branch name is not allowed."}
    remote = safe_remote
    branch = safe_branch
    base = Path(root)
    if not (base / ".git").exists():
        init = _git(base, "init")
        if init.returncode != 0:
            return {"ok": False, "error": init.stderr.strip() or "git init failed"}
    status = _git(base, "status", "--porcelain")
    denied = _handoff_denied(base, status.stdout)
    if status.stdout.strip():
        added = _git(base, "add", "-A")
        if added.returncode != 0:
            return {"ok": False, "error": added.stderr.strip() or "git add failed"}
        for rel in denied:
            reset = _git(base, "reset", "HEAD", "--", rel)
            if reset.returncode != 0:
                _git(base, "rm", "--cached", "--ignore-unmatch", "--", rel)
        staged = _git(base, "diff", "--cached", "--name-only")
        if staged.stdout.strip():
            committed = _git(base, "commit", "-m", "Prometheus handoff")
            if committed.returncode != 0:
                return {"ok": False, "error": committed.stderr.strip() or "git commit failed"}
    branched = _git(base, "checkout", "-B", branch)
    if branched.returncode != 0:
        return {"ok": False, "error": branched.stderr.strip() or "could not create the handoff branch"}
    pushed = _git(base, "push", "--set-upstream", remote, branch)
    if pushed.returncode != 0:
        return {"ok": False, "error": pushed.stderr.strip() or "git push failed", "branch": branch}
    remote_path = Path(remote)
    if remote_path.exists():
        _git(remote_path, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    return {"ok": True, "branch": branch, "remote": remote, "skipped": denied}


def pull_handoff_branch(root: Path | str, remote: str, branch: str = "prometheus/handoff") -> dict[str, Any]:
    """Fetch `branch` from `remote` and fast-forward the workspace to it."""
    safe_remote = _handoff_remote(remote)
    safe_branch = _handoff_branch(branch)
    if safe_remote is None:
        return {"ok": False, "error": "The remote has to be a path or URL."}
    if safe_branch is None:
        return {"ok": False, "error": "The branch name is not allowed."}
    remote = safe_remote
    branch = safe_branch
    base = Path(root)
    fetched = _git(base, "fetch", remote, branch)
    if fetched.returncode != 0:
        return {"ok": False, "error": fetched.stderr.strip() or "git fetch failed"}
    merged = _git(base, "merge", "--ff-only", "FETCH_HEAD")
    if merged.returncode != 0:
        return {"ok": False, "error": merged.stderr.strip() or "could not fast-forward"}
    return {"ok": True, "branch": branch, "remote": remote}


def wake_ai_comments(root: Path | str, chat_id: str = "") -> list[dict[str, Any]]:
    """The first scan remembers comments. Later new AI! / AI? lines wake a parked prompt."""
    from tools.product_asks import park_prompt
    from tools.product_wave2 import find_ai_comments

    base = str(Path(root))
    comments = find_ai_comments(root)
    seen = _ai_seen(base)
    fresh = []
    current: set[tuple[str, int, str]] = set()
    for row in comments:
        key = (row["path"], int(row["line"]), str(row["text"])[:200])
        current.add(key)
        if key not in seen:
            fresh.append(row)
        seen.add(key)
    if len(seen) > _AI_SEEN_MAX:
        for key in list(seen):
            if key in current:
                continue
            seen.discard(key)
            if len(seen) <= _AI_SEEN_MAX:
                break
    if base not in _AI_READY:
        _AI_READY.add(base)
        return []
    from tools.park_lifecycle import ParkWake

    for row in fresh:
        park_prompt(
            chat_id,
            f"{row['kind']} {row['path']}:{row['line']} {row['text']}",
            delay_sec=1,
            reason=ParkWake.AI.value,
        )
    return fresh
