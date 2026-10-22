"""Extra repos, hunk approval, profiles, worktree fan-out, and a workspace watch."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any


def extra_roots(primary: Path | str | None) -> list[tuple[str, Path]]:
    """Lines in `.prometheus/extra-roots` are `name=absolute path`."""
    if not primary:
        return []
    path = Path(primary) / ".prometheus" / "extra-roots"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[tuple[str, Path]] = []
    for line in text.splitlines():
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
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    kept = [line for line in lines if not line.strip().startswith(f"{label}=")]
    kept.append(f"{label}={dest}")
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return {"ok": True, "name": label, "path": str(dest)}


_HUNKS: dict[str, list[dict[str, Any]]] = {}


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
    _HUNKS[path.replace("\\", "/")] = hunks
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
    same = bool(rows) and all(row.get("old") == old and row.get("new") == new for row in rows)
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
    for row in hunks:
        row["old"] = old
        row["new"] = new
    return {
        "action": "ask",
        "error": hunk_block_reason(key),
        "hunks": [row["id"] for row in hunks],
    }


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
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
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
    dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    _invalidate_config_cache()
    return {"ok": True, "profile": safe}


def fan_worktrees(root: Path | str, count: int, rel_paths: list[str]) -> list[str]:
    """Copy the named files into isolated temp directories, one per slot."""
    import tempfile

    base = Path(root)
    made: list[str] = []
    slots = max(1, min(8, int(count)))
    for i in range(slots):
        dest = Path(tempfile.mkdtemp(prefix=f"prometheus-wt-{i}-"))
        for rel in rel_paths:
            src = base / rel
            if not src.is_file():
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

    base = Path(root)
    slots = max(1, min(8, int(count)))
    if not (base / ".git").exists() or shutil.which("git") is None:
        return fan_worktrees(base, slots, [p.name for p in base.glob("*") if p.is_file()][:20])
    made: list[str] = []
    for i in range(slots):
        dest = base.parent / f"{base.name}-wt-{i}"
        if dest.exists():
            made.append(str(dest))
            continue
        proc = subprocess.run(
            ["git", "worktree", "add", "--detach", str(dest), "HEAD"],
            cwd=base,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            made.append(str(dest))
    return made


_STAMPS: dict[str, dict[str, str]] = {}
_EVENTS: list[dict[str, str]] = []
_WATCH_SKIP = {".git", "node_modules", "dist", ".prometheus", "__pycache__"}


def _workspace_snapshot(base: Path) -> dict[str, str]:
    """Relative path to mtime and size. Denied files are not read or reported."""
    from tools.agentignore import path_denied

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
                    if entry.name not in _WATCH_SKIP:
                        stack.append(Path(entry.path))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                rel = Path(entry.path).relative_to(base).as_posix()
                if path_denied(rel, root=base):
                    continue
                st = entry.stat(follow_symlinks=False)
                current[rel] = f"{st.st_mtime_ns}:{st.st_size}"
            except OSError:
                continue
    return current


def watch_workspace(root: Path | str) -> list[dict[str, str]]:
    """Record an event naming the files that changed. The first look only sets a baseline."""
    base = Path(root)
    key = str(base)
    current = _workspace_snapshot(base)
    previous = _STAMPS.get(key)
    _STAMPS[key] = current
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
_AI_SEEN: dict[str, set[tuple[str, int, str]]] = {}
_AI_READY: set[str] = set()


def approve_mcp_tool(server: str, tool: str) -> dict[str, Any]:
    key = (server or "").strip()
    name = (tool or "").strip()
    if not key or not name:
        return {"ok": False, "error": "server and tool are required"}
    _MCP.setdefault(key, set()).add(name)
    return {"ok": True, "server": key, "tool": name}


def mcp_block_reason(server: str, tool: str) -> str | None:
    key = (server or "").strip()
    name = (tool or "").strip()
    if name in _MCP.get(key, set()):
        return None
    return f"Approve MCP tool {key}/{name} before calling it."


def _mcp_servers(root: Path | str) -> dict[str, Any]:
    path = Path(root) / ".prometheus" / "mcp.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _post_mcp(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    import urllib.request

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(body) if body else {}
    return parsed if isinstance(parsed, dict) else {"raw": body}


def call_mcp_tool(root: Path | str, server: str, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call one approved MCP tool. Other tools on that server stay blocked."""
    reason = mcp_block_reason(server, tool)
    if reason:
        return {"ok": False, "ask": True, "error": reason}
    spec = _mcp_servers(root).get((server or "").strip())
    url = str((spec or {}).get("url") or "").strip() if isinstance(spec, dict) else ""
    if not url:
        from plugins.store import enabled_mcp_target

        target = enabled_mcp_target(server)
        if target:
            from plugins.mcp_client import call_tool

            try:
                return call_tool(target, tool, arguments or {})
            except Exception as exc:
                return {"ok": False, "error": str(exc), "server": server, "tool": tool}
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


def take_architect_proposal(root: Path | str) -> str:
    """Read the architect proposal once, then move it aside so the next run does not apply it again."""
    path = Path(root) / ".prometheus" / "architect-proposal.md"
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    applied = path.with_name("architect-proposal.applied.md")
    path.replace(applied)
    return text.strip()


def arm_editor_pass(root: Path | str, model: str) -> dict[str, Any]:
    """Let the next agent run edit. Until this is called, the proposal stays paused."""
    folder = Path(root) / ".prometheus"
    path = folder / "architect-proposal.md"
    chosen = (model or "").strip()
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
    model = armed.read_text(encoding="utf-8", errors="replace").strip()
    armed.unlink(missing_ok=True)
    text = take_architect_proposal(root)
    if not text:
        return {}
    return {"model": model, "text": text}


def _handoff_denied(base: Path, porcelain: str) -> list[str]:
    """Paths in a git status that the deny list must not send to a cloud agent."""
    from tools.agentignore import path_denied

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
        if path and path_denied(path, root=base):
            denied.append(path)
    return denied


def export_handoff(root: Path | str, rel_paths: list[str]) -> dict[str, Any]:
    """Pack file contents so a cloud agent can work, then send them back."""
    from tools.agentignore import deny_reason

    base = Path(root)
    files: dict[str, str] = {}
    skipped: list[str] = []
    for rel in rel_paths:
        rel_s = str(rel).replace("\\", "/").lstrip("/")
        if deny_reason(rel_s, root=base):
            skipped.append(rel_s)
            continue
        path = base / rel_s
        if path.is_file():
            files[rel_s] = path.read_text(encoding="utf-8", errors="replace")
    return {"ok": True, "files": files, "skipped": skipped}


def apply_handoff(root: Path | str, files: dict[str, str]) -> dict[str, Any]:
    """Write a cloud agent's returned files. Denied paths are skipped."""
    from tools.agentignore import deny_reason

    base = Path(root)
    written: list[str] = []
    skipped: list[str] = []
    for rel, text in files.items():
        rel_s = str(rel).replace("\\", "/").lstrip("/")
        if deny_reason(rel_s, root=base):
            skipped.append(rel_s)
            continue
        target = (base / rel_s).resolve()
        try:
            target.relative_to(base.resolve())
        except ValueError:
            skipped.append(rel_s)
            continue
        if rel_s == "DECISIONS.md" or rel_s.endswith("/DECISIONS.md"):
            existing = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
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


def _git(root: Path, *args: str):
    import os
    import subprocess

    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "Prometheus")
    env.setdefault("GIT_AUTHOR_EMAIL", "prometheus@localhost")
    env.setdefault("GIT_COMMITTER_NAME", "Prometheus")
    env.setdefault("GIT_COMMITTER_EMAIL", "prometheus@localhost")
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env)


def push_handoff_branch(root: Path | str, remote: str, branch: str = "prometheus/handoff") -> dict[str, Any]:
    """Commit the workspace and push `branch` to `remote` for a cloud agent."""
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
    seen = _AI_SEEN.setdefault(base, set())
    fresh = []
    for row in comments:
        key = (row["path"], int(row["line"]), row["text"])
        if key not in seen:
            fresh.append(row)
        seen.add(key)
    if base not in _AI_READY:
        _AI_READY.add(base)
        return []
    for row in fresh:
        park_prompt(
            chat_id,
            f"{row['kind']} {row['path']}:{row['line']} {row['text']}",
            delay_sec=1,
            reason="ai",
        )
    return fresh
