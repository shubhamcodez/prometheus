"""Product asks that are files and queues, not model calls.

DECISIONS.md is append-only. Plan files take their name from the repo.
Hooks can rewrite a tool's arguments and still refuse to run it.
A parked prompt waits out a token-budget window. A webhook wakes one.
"""
from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def plan_file_name(root: Path | str | None) -> str:
    if not root:
        return "PLAN.md"
    path = Path(root) / ".prometheus" / "plan-name"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return "PLAN.md"
    name = ""
    for line in raw.splitlines():
        text = line.strip()
        if text and not text.startswith("#"):
            name = text
            break
    if not name or "/" in name or "\\" in name or not name.endswith(".md") or name == ".md":
        return "PLAN.md"
    return name


def append_decision(root: Path | str, text: str) -> dict[str, Any]:
    line = " ".join((text or "").split())
    if not line:
        return {"ok": False, "error": "empty decision"}
    path = Path(root) / "DECISIONS.md"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = f"- {stamp} {line[:500]}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(entry)
    return {"ok": True, "path": "DECISIONS.md", "entry": entry.strip()}


def load_decisions(root: Path | str | None, max_chars: int = 4000) -> str:
    if not root:
        return ""
    path = Path(root) / "DECISIONS.md"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    text = text.strip()
    if not text:
        return ""
    if len(text) > max_chars:
        text = text[-max_chars:]
    return "DECISIONS (append-only; newer lines win):\n\n" + text


def consult_hook(root: Path | str | None, tool: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """Apply `.prometheus/hooks.json`. A matching hook may rewrite args and ask before the tool runs."""
    merged = dict(args or {})
    if not root:
        return {"args": merged, "ask": False, "hint": ""}
    path = Path(root) / ".prometheus" / "hooks.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"args": merged, "ask": False, "hint": ""}
    if not isinstance(data, list):
        return {"args": merged, "ask": False, "hint": ""}
    ask = False
    hint = ""
    for row in data:
        if not isinstance(row, dict) or str(row.get("tool") or "") != tool:
            continue
        extra = row.get("set") if isinstance(row.get("set"), dict) else {}
        for key, value in extra.items():
            merged[str(key)] = value
        if row.get("ask"):
            ask = True
            hint = str(row.get("hint") or "A hook asked before this tool runs.")
    return {"args": merged, "ask": ask, "hint": hint}


def _park_dir() -> Path:
    from config import chats_dir

    path = Path(chats_dir()) / "parked"
    path.mkdir(parents=True, exist_ok=True)
    return path


def park_prompt(chat_id: str, prompt: str, *, delay_sec: int = 3600) -> dict[str, Any]:
    rec = {
        "id": "park_" + secrets.token_hex(4),
        "chat_id": chat_id,
        "prompt": (prompt or "")[:2000],
        "resume_at": time.time() + max(1, int(delay_sec)),
        "reason": "token budget",
    }
    (_park_dir() / f"{rec['id']}.json").write_text(json.dumps(rec), encoding="utf-8")
    return {"ok": True, **rec}


def queue_remote_message(message: str, chat_id: str = "") -> dict[str, Any]:
    """Park a phone message so the desktop scheduler resumes that chat."""
    text = (message or "").strip()
    if not text:
        return {"ok": False, "error": "empty message"}
    return park_prompt((chat_id or "").strip(), text, delay_sec=1)


def take_due_parked(now: float | None = None) -> list[dict[str, Any]]:
    moment = time.time() if now is None else now
    due: list[dict[str, Any]] = []
    root = _park_dir()
    for path in root.glob("park_*.json"):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if float(rec.get("resume_at") or 0) > moment:
            continue
        due.append(rec)
        try:
            path.unlink()
        except OSError:
            pass
    return due


def _hook_dir() -> Path:
    from config import data_root

    path = Path(data_root()) / "automation"
    path.mkdir(parents=True, exist_ok=True)
    return path


def create_webhook(chat_id: str, prompt: str) -> dict[str, Any]:
    token = secrets.token_hex(12)
    rec = {"token": token, "chat_id": chat_id, "prompt": (prompt or "")[:2000]}
    (_hook_dir() / f"wh_{token}.json").write_text(json.dumps(rec), encoding="utf-8")
    return {"ok": True, **rec}


def accept_webhook(token: str, note: str = "") -> dict[str, Any]:
    path = _hook_dir() / f"wh_{token}.json"
    if not path.is_file():
        return {"ok": False, "error": "unknown webhook"}
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "error": "unreadable webhook"}
    prompt = str(rec.get("prompt") or "webhook")
    if note.strip():
        prompt = f"{prompt}\n\nEvent: {note.strip()[:500]}"
    parked = park_prompt(str(rec.get("chat_id") or ""), prompt, delay_sec=1)
    return {"ok": True, "chat_id": rec.get("chat_id") or "", "parked": parked.get("id")}


def _queue_path() -> Path:
    from config import data_root

    return Path(data_root()) / "issue-queue.json"


def enqueue_issues(items: list[str]) -> dict[str, Any]:
    path = _queue_path()
    try:
        current = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    except (OSError, json.JSONDecodeError):
        current = []
    if not isinstance(current, list):
        current = []
    added = []
    for item in items:
        text = " ".join(str(item).split())
        if text:
            added.append({"id": "q_" + secrets.token_hex(3), "text": text[:300], "status": "queued"})
    current.extend(added)
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return {"ok": True, "added": len(added), "queued": len(current)}


def list_issue_queue() -> list[dict[str, Any]]:
    path = _queue_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def start_next_issue(chat_id: str = "") -> dict[str, Any]:
    """Mark the next queued issue started and park it for the scheduler."""
    items = list_issue_queue()
    chosen = next((item for item in items if item.get("status") == "queued"), None)
    if not chosen:
        return {"ok": False, "error": "nothing queued"}
    chosen["status"] = "started"
    _queue_path().write_text(json.dumps(items, indent=2), encoding="utf-8")
    parked = park_prompt(chat_id, f"Fix: {chosen.get('text')}", delay_sec=1)
    return {"ok": True, "item": chosen, "parked": parked.get("id")}
