"""Read-only git helpers. No commit/push/reset — localization and /diff only."""
from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

_ALLOWED = frozenset({"log", "blame", "diff", "status", "rev-parse"})
_GIT_OUT_MAX = 12_000


def git_available() -> bool:
    return bool(shutil.which("git"))


def is_git_repo(root: str | Path) -> bool:
    p = Path(root)
    return (p / ".git").exists() or (p / ".git").is_file()


def _read_bounded(stream, limit: int, sink: list[str], flag: dict[str, bool]) -> None:
    if stream is None:
        return
    total = 0
    try:
        while True:
            block = stream.read(8192)
            if not block:
                break
            if total < limit:
                room = limit - total
                sink.append(block[:room])
                total += min(len(block), room)
                if len(block) > room:
                    flag["hit"] = True
            else:
                flag["hit"] = True
            if flag["hit"]:
                while stream.read(8192):
                    pass
                break
    except Exception:
        return


def _bounded_text(parts: list[str], hit: bool) -> str:
    text = "".join(parts)
    if not hit:
        return text
    marker = "\n…[truncated]…"
    keep = max(0, _GIT_OUT_MAX - len(marker))
    return text[:keep] + marker


def _run(root: str | Path, args: list[str], timeout_sec: float = 8.0) -> dict[str, Any]:
    if not args or args[0] not in _ALLOWED:
        return {"ok": False, "error": "unsupported git action"}
    if not git_available():
        return {"ok": False, "error": "git is not on PATH"}
    cwd = Path(root)
    if not cwd.is_dir():
        return {"ok": False, "error": "workspace is not a directory"}
    cmd = ["git", "-c", "safe.directory=*", *args]
    from agents.run_control import active_stop_reason

    halt = active_stop_reason()
    if halt:
        return {"ok": False, "error": halt}
    try:
        from tools.win_subprocess import popen_hidden

        proc = popen_hidden(
            cmd,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
    except OSError as e:
        return {"ok": False, "error": str(e)}
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    stdout_flag = {"hit": False}
    stderr_flag = {"hit": False}
    out_thread = threading.Thread(
        target=_read_bounded, args=(proc.stdout, _GIT_OUT_MAX, stdout_parts, stdout_flag), daemon=True
    )
    err_thread = threading.Thread(
        target=_read_bounded, args=(proc.stderr, _GIT_OUT_MAX, stderr_parts, stderr_flag), daemon=True
    )
    out_thread.start()
    err_thread.start()
    try:
        proc.wait(timeout=max(2.0, min(float(timeout_sec), 20.0)))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=1)
        out_thread.join(timeout=1)
        err_thread.join(timeout=1)
        return {"ok": False, "error": "git timed out"}
    out_thread.join(timeout=2)
    err_thread.join(timeout=2)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
    stdout = _bounded_text(stdout_parts, stdout_flag["hit"])
    stderr = _bounded_text(stderr_parts, stderr_flag["hit"])
    out = (stdout + ("\n" + stderr if stderr else "")).strip()
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "output": out[:_GIT_OUT_MAX],
    }


def git_status(root: str | Path) -> dict[str, Any]:
    return _run(root, ["status", "--short", "--untracked-files=all"])


def git_diff(root: str | Path, *, staged: bool = False, path: str = "") -> dict[str, Any]:
    args = ["diff", "--no-color", "--stat"]
    if staged:
        args.append("--cached")
    detail = _run(root, ["diff", "--no-color", "--cached" if staged else "--", *( [path] if path else [])])
    stat = _run(root, args + ([path] if path else []))
    body = (detail.get("output") or "").strip()
    if not body:
        body = "(no unstaged changes)" if not staged else "(no staged changes)"
    return {
        "ok": True,
        "staged": staged,
        "stat": (stat.get("output") or "")[:2000],
        "diff": body[:10_000],
    }


def git_log(root: str | Path, *, path: str = "", limit: int = 8) -> dict[str, Any]:
    n = max(1, min(int(limit or 8), 20))
    args = ["log", f"-n{n}", "--oneline", "--decorate"]
    if path:
        args.extend(["--", path.replace("\\", "/")])
    return _run(root, args)


def git_blame(root: str | Path, path: str, *, limit: int = 40) -> dict[str, Any]:
    rel = (path or "").replace("\\", "/").strip().lstrip("/")
    if not rel or ".." in Path(rel).parts:
        return {"ok": False, "error": "path required"}
    out = _run(root, ["blame", "-e", "--", rel])
    lines = (out.get("output") or "").splitlines()
    cap = max(1, min(int(limit or 40), 80))
    out["output"] = "\n".join(lines[:cap])
    out["path"] = rel
    return out


def recent_touched_files(root: str | Path, limit: int = 8) -> list[str]:
    """Files touched in recent commits — cheap extra localization signal."""
    if not is_git_repo(root):
        return []
    n = max(1, min(int(limit or 8), 20))
    raw = _run(root, ["log", f"-n{n}", "--name-only", "--pretty=format:"])
    if not raw.get("ok"):
        return []
    seen: list[str] = []
    for line in (raw.get("output") or "").splitlines():
        p = line.strip().replace("\\", "/")
        if not p or p in seen:
            continue
        seen.append(p)
        if len(seen) >= limit:
            break
    return seen


def git_history(
    root: str | Path,
    action: str,
    *,
    path: str = "",
    limit: int = 8,
) -> dict[str, Any]:
    act = (action or "log").strip().lower()
    if act == "log":
        return git_log(root, path=path, limit=limit)
    if act == "blame":
        return git_blame(root, path, limit=max(limit, 20))
    if act == "diff":
        return git_diff(root, path=path)
    if act == "status":
        return git_status(root)
    return {"ok": False, "error": f"unknown action: {act}"}
