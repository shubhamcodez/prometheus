"""Fetch a GitHub issue so 'implement #64' does not require copy-paste."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from typing import Any, Optional

from tools.tool_cache import TtlCache, cache_key

# Issues change, but not between two calls in the same minute. Failures retry.
_ISSUE_CACHE = TtlCache(ttl_sec=600, max_entries=64)
_GH_OUT_MAX = 200_000

_ISSUE_REF = re.compile(
    r"(?:(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#|(?:issue|issues/)?)(?P<num>\d+)",
    re.IGNORECASE,
)


def extract_issue_ref(text: str) -> Optional[dict[str, str]]:
    m = _ISSUE_REF.search(text or "")
    if not m:
        return None
    return {"repo": (m.group("repo") or "").strip(), "number": m.group("num")}


def _read_capped(stream, limit: int) -> str:
    if stream is None:
        return ""
    chunks: list[str] = []
    total = 0
    try:
        while total < limit:
            block = stream.read(8192)
            if not block:
                break
            room = limit - total
            chunks.append(block[:room])
            total += min(len(block), room)
            if len(block) > room:
                while stream.read(8192):
                    pass
                break
    except Exception:
        return "".join(chunks)
    return "".join(chunks)


def _copy_issue(result: dict[str, Any]) -> dict[str, Any]:
    out = dict(result)
    labels = out.get("labels")
    if isinstance(labels, list):
        out["labels"] = list(labels)
    ref = out.get("ref")
    if isinstance(ref, dict):
        out["ref"] = dict(ref)
    return out


def fetch_issue(text: str, *, timeout_sec: float = 20.0) -> dict[str, Any]:
    ref = extract_issue_ref(text)
    if not ref:
        return {"ok": False, "error": "no issue number found"}
    key = cache_key(ref.get("repo") or "", ref.get("number") or "")
    cached = _ISSUE_CACHE.get(key)
    if isinstance(cached, dict) and cached.get("ok"):
        return _copy_issue(cached)
    gh = shutil.which("gh")
    if not gh:
        return {"ok": False, "error": "GitHub CLI (gh) is not installed.", "ref": ref}
    cmd = [gh, "issue", "view", ref["number"], "--json", "title,body,labels,url,state"]
    if ref["repo"]:
        cmd.extend(["--repo", ref["repo"]])
    try:
        from agents.run_control import active_stop_reason
        from tools.win_subprocess import popen_hidden

        halt = active_stop_reason()
        if halt:
            return {"ok": False, "error": halt, "ref": ref}
        proc = popen_hidden(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
    except OSError as e:
        return {"ok": False, "error": str(e), "ref": ref}
    out_box: list[str] = []
    err_box: list[str] = []
    out_thread = threading.Thread(target=lambda: out_box.append(_read_capped(proc.stdout, _GH_OUT_MAX)), daemon=True)
    err_thread = threading.Thread(target=lambda: err_box.append(_read_capped(proc.stderr, 4000)), daemon=True)
    out_thread.start()
    err_thread.start()
    try:
        proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired as e:
        proc.kill()
        proc.wait(timeout=1)
        out_thread.join(timeout=1)
        err_thread.join(timeout=1)
        return {"ok": False, "error": str(e), "ref": ref}
    out_thread.join(timeout=2)
    err_thread.join(timeout=2)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
    stdout = out_box[0] if out_box else ""
    stderr = err_box[0] if err_box else ""
    if proc.returncode != 0:
        return {"ok": False, "error": (stderr or stdout or "gh failed")[:500], "ref": ref}
    try:
        data = json.loads(stdout or "{}")
    except json.JSONDecodeError:
        return {"ok": False, "error": "gh returned non-JSON", "ref": ref}
    if not isinstance(data, dict):
        return {"ok": False, "error": "gh returned an error", "ref": ref}
    message = str(data.get("message") or data.get("error") or "").strip()
    title = str(data.get("title") or "").strip()
    # A document with no title is not an issue. Caching it would skip the retry.
    if data.get("errors") or not title:
        return {"ok": False, "error": (message or "gh returned an error")[:500], "ref": ref}
    labels = [x.get("name") for x in (data.get("labels") or []) if isinstance(x, dict)]
    from observability.redact import redact_for_model

    result = {
        "ok": True,
        "ref": ref,
        "title": redact_for_model(title, 300),
        "body": redact_for_model(str(data.get("body") or ""), 6000),
        "url": redact_for_model(str(data.get("url") or ""), 500),
        "state": data.get("state") or "",
        "labels": labels,
    }
    _ISSUE_CACHE.put(key, result)
    return _copy_issue(result)


def format_issue_for_prompt(result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return ""
    labels = ", ".join(result.get("labels") or []) or "none"
    return (
        "GITHUB ISSUE (authoritative task text):\n"
        f"Title: {result.get('title')}\n"
        f"URL: {result.get('url')}\n"
        f"State: {result.get('state')}  Labels: {labels}\n\n"
        f"{result.get('body')}"
    )
