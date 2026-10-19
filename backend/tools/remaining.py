"""Extra repos, hunk approval, profiles, worktree fan-out, and a workspace watch."""
from __future__ import annotations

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


_HUNKS: dict[str, list[dict[str, Any]]] = {}


def stage_hunks(path: str, diff: str) -> list[dict[str, Any]]:
    """Split a unified diff into hunks. Writes stay blocked until each hunk is approved."""
    hunks: list[dict[str, Any]] = []
    current: list[str] = []
    for line in (diff or "").splitlines():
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
        dest.write_text("run_mode: plan\n", encoding="utf-8")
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


_STAMPS: dict[str, str] = {}
_EVENTS: list[dict[str, str]] = []


def watch_workspace(root: Path | str) -> list[dict[str, str]]:
    """Record an event when a file under root changes. Returns new events."""
    base = Path(root)
    key = str(base)
    parts: list[str] = []
    if base.is_dir():
        for path in base.rglob("*"):
            if len(parts) >= 400:
                break
            if not path.is_file():
                continue
            if any(part in {".git", "node_modules", "dist"} for part in path.parts):
                continue
            try:
                parts.append(
                    f"{path.relative_to(base)}:{path.stat().st_mtime_ns}:{path.stat().st_size}:{path.read_bytes()[:64]!r}"
                )
            except OSError:
                continue
    stamp = str(len(parts)) + ":" + str(hash(tuple(parts)))
    previous = _STAMPS.get(key)
    _STAMPS[key] = stamp
    if previous is None or previous == stamp:
        return []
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


def export_handoff(root: Path | str, rel_paths: list[str]) -> dict[str, Any]:
    """Pack file contents so a cloud agent can work, then send them back."""
    base = Path(root)
    files: dict[str, str] = {}
    for rel in rel_paths:
        path = base / rel
        if path.is_file():
            files[rel.replace("\\", "/")] = path.read_text(encoding="utf-8", errors="replace")
    return {"ok": True, "files": files}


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
    if status.stdout.strip():
        added = _git(base, "add", "-A")
        if added.returncode != 0:
            return {"ok": False, "error": added.stderr.strip() or "git add failed"}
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
    return {"ok": True, "branch": branch, "remote": remote}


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
        park_prompt(chat_id, f"{row['kind']} {row['path']}:{row['line']} {row['text']}", delay_sec=1)
    return fresh
