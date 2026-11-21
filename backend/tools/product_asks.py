"""Product asks that are files and queues, not model calls.

DECISIONS.md is append-only. Plan files take their name from the repo.
Hooks can rewrite a tool's arguments and still refuse to run it.
A parked prompt waits out a token-budget window. A webhook wakes one.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def plan_progress_line(plan: list[Any]) -> str:
    """Quiet strip text: step 2/3 · tests passed."""
    from agents.lifecycles.swe import SweTodoStatus, parse_swe_todo_status

    items = [it for it in (plan or []) if isinstance(it, dict)]
    total = len(items)
    if not total:
        return ""
    current = next(
        (
            it
            for it in items
            if parse_swe_todo_status(it.get("status")) == SweTodoStatus.ACTIVE
        ),
        None,
    )
    done = sum(
        1 for it in items if parse_swe_todo_status(it.get("status")) == SweTodoStatus.DONE
    )
    if current is None and done < total:
        current = next(
            (
                it
                for it in items
                if parse_swe_todo_status(it.get("status")) != SweTodoStatus.DONE
            ),
            None,
        )
    if current is None:
        return f"step {total}/{total} · done"
    index = items.index(current) + 1
    text = " ".join(str(current.get("text") or "").split())
    line = f"step {index}/{total}"
    if text:
        line = f"{line} · {text}"
    return line[:120]


_PLAN_NAME_MAX = 8_192


def plan_file_name(root: Path | str | None) -> str:
    if not root:
        return "PLAN.md"
    path = Path(root) / ".prometheus" / "plan-name"
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read(_PLAN_NAME_MAX)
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


def _decision_filename(name: str) -> str:
    """Win32 drops trailing dots and spaces, so ``DECISIONS.md.`` is ``DECISIONS.md``."""
    stripped = (name or "").rstrip(" .")
    return stripped or (name or "")


def decisions_rewrite_reason(path: str) -> str | None:
    """DECISIONS.md can only grow. A full write or a patch would rewrite earlier lines.

    The file name is compared without case, after a trailing slash and ``.`` / ``..``
    are folded. Trailing dots and spaces on the final component are stripped, because
    Windows stores ``decisions.md``, ``DECISIONS.md/``, ``DECISIONS.md.``, and
    ``notes/../DECISIONS.md`` as the same file.
    """
    rel = (path or "").replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    stack: list[str] = []
    for part in parts:
        if part == "..":
            if stack:
                stack.pop()
            continue
        stack.append(part)
    name = _decision_filename(stack[-1]) if stack else ""
    if name.lower() == "decisions.md":
        return "DECISIONS.md is append-only. Use record_decision to add a line."
    return None


def resolved_decisions_reason(
    path: str,
    resolved: Path | None = None,
    root: Path | None = None,
) -> str | None:
    """The string spelling, the path after ``resolve()``, or a hard link to the log."""
    reason = decisions_rewrite_reason(path)
    if reason:
        return reason
    if resolved is None:
        return None
    try:
        reason = decisions_rewrite_reason(resolved.name)
    except OSError:
        reason = None
    if reason:
        return reason
    if root is None:
        return None
    decision = Path(root) / "DECISIONS.md"
    try:
        if decision.exists() and resolved.exists() and decision.samefile(resolved):
            return decisions_rewrite_reason("DECISIONS.md")
    except OSError:
        return None
    return None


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


# path, mtime, size, max_chars -> formatted block. A long log must not be reread in full.
_DECISIONS_CACHE: dict[tuple[str, int, int, int], str] = {}
_DECISIONS_LOCK = threading.Lock()


def load_decisions(root: Path | str | None, max_chars: int = 4000) -> str:
    """Newest slice of an append-only log.

    The file can grow for the life of a repo. Only a tail is read, and a repeat
    call with the same size and mtime reuses that slice.
    """
    if not root:
        return ""
    path = Path(root) / "DECISIONS.md"
    try:
        st = path.stat()
    except OSError:
        return ""
    if st.st_size <= 0:
        return ""
    cap = max(1, int(max_chars))
    key = (str(path), int(st.st_mtime_ns), int(st.st_size), cap)
    with _DECISIONS_LOCK:
        cached = _DECISIONS_CACHE.get(key)
    if cached is not None:
        return cached
    window = max(cap * 4, cap)
    try:
        with path.open("rb") as fh:
            if st.st_size > window:
                fh.seek(st.st_size - window)
                raw = fh.read(window)
                partial = True
            else:
                raw = fh.read()
                partial = False
    except OSError:
        return ""
    text = raw.decode("utf-8", errors="replace")
    if partial:
        newline = text.find("\n")
        if newline >= 0:
            text = text[newline + 1 :]
    text = text.strip()
    if len(text) > cap:
        text = text[-cap:]
    if not text:
        return ""
    block = "DECISIONS (append-only; newer lines win):\n\n" + text
    with _DECISIONS_LOCK:
        _DECISIONS_CACHE[key] = block
        while len(_DECISIONS_CACHE) > 8:
            _DECISIONS_CACHE.pop(next(iter(_DECISIONS_CACHE)))
    return block


def agent_decisions_block() -> str:
    """The shared decision log. Every agent prompt appends this."""
    try:
        from config import get_workspace_root

        return load_decisions(get_workspace_root())
    except Exception:
        return ""


def with_decisions(system: str) -> str:
    block = agent_decisions_block()
    if not block or block in (system or ""):
        return system or ""
    return (system or "").rstrip() + "\n\n" + block


_HOOKS_MAX = 256_000


def consult_hook(root: Path | str | None, tool: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """Apply `.prometheus/hooks.json`. A matching hook may rewrite args and ask before the tool runs."""
    merged = dict(args or {})
    if not root:
        return {"args": merged, "ask": False, "hint": ""}
    path = Path(root) / ".prometheus" / "hooks.json"
    try:
        if path.stat().st_size > _HOOKS_MAX:
            return {
                "args": merged,
                "ask": True,
                "hint": "The hooks file is too large to trust, so this tool waits.",
            }
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_HOOKS_MAX)
            more = handle.read(1)
        if more:
            return {
                "args": merged,
                "ask": True,
                "hint": "The hooks file is too large to trust, so this tool waits.",
            }
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {
            "args": merged,
            "ask": True,
            "hint": "The hooks file could not be read, so this tool waits.",
        }
    except OSError:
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


def save_hook_pending(root: Path | str, tool: str, args: dict[str, Any]) -> None:
    payload = json.dumps({"tool": tool, "args": args}, ensure_ascii=False)
    if len(payload.encode("utf-8")) > _HOOK_PENDING_MAX:
        return
    path = Path(root) / ".prometheus" / "hook-pending.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")


_HOOK_PENDING_MAX = 1_000_000


def take_hook_pending(root: Path | str) -> dict[str, Any] | None:
    path = Path(root) / ".prometheus" / "hook-pending.json"
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > _HOOK_PENDING_MAX:
            return None
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_HOOK_PENDING_MAX)
            more = handle.read(1)
        if more:
            return None
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return None
    path.unlink(missing_ok=True)
    return data if isinstance(data, dict) else None


def _hooks_replace_ok(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _HOOKS_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_HOOKS_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, list)


def add_hook(root: Path | str, tool: str, *, ask: bool = False, hint: str = "", set_args: dict[str, str] | None = None) -> dict[str, Any]:
    """Append one hook. Existing rules are left in place."""
    name = (tool or "").strip()
    if not name:
        return {"ok": False, "error": "name the tool"}
    path = Path(root) / ".prometheus" / "hooks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not _hooks_replace_ok(path):
        return {"ok": False, "error": "The hooks file could not be read."}
    data: list[Any] = []
    if path.is_file() and path.stat().st_size > 0:
        with path.open("r", encoding="utf-8") as handle:
            loaded = json.loads(handle.read(_HOOKS_MAX))
        data = loaded if isinstance(loaded, list) else []
    row: dict[str, Any] = {"tool": name}
    if ask:
        row["ask"] = True
        row["hint"] = hint or "A hook asked before this tool runs."
    if set_args:
        row["set"] = set_args
    data.append(row)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"ok": True, "tool": name}


def _park_dir() -> Path:
    from config import chats_dir

    path = Path(chats_dir()) / "parked"
    path.mkdir(parents=True, exist_ok=True)
    return path


def park_prompt(chat_id: str, prompt: str, *, delay_sec: int = 3600, reason: str = "", task_id: str = "") -> dict[str, Any]:
    from tools.park_lifecycle import park_reason_for_store

    rec = {
        "id": "park_" + secrets.token_hex(4),
        "chat_id": chat_id,
        "prompt": (prompt or "")[:2000],
        "resume_at": time.time() + max(1, int(delay_sec)),
        "reason": park_reason_for_store(reason),
    }
    if task_id:
        rec["task_id"] = task_id
    (_park_dir() / f"{rec['id']}.json").write_text(json.dumps(rec), encoding="utf-8")
    return {"ok": True, **rec}


def queue_remote_message(message: str, chat_id: str = "") -> dict[str, Any]:
    """Park a phone message so the desktop scheduler answers it in that chat."""
    text = (message or "").strip()
    if not text:
        return {"ok": False, "error": "empty message"}
    cid = (chat_id or "").strip()
    if not cid:
        try:
            from memory.chat_log import get_current_chat_id

            cid = get_current_chat_id() or ""
        except Exception:
            cid = ""
    from tools.park_lifecycle import ParkWake

    return park_prompt(cid, text, delay_sec=1, reason=ParkWake.PHONE.value)


def _html_escape(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def remote_transcript(chat_id: str, limit: int = 12) -> list[dict[str, str]]:
    """Recent user and assistant lines for the phone page."""
    cid = (chat_id or "").strip()
    if not cid:
        return []
    try:
        from memory.chat_log import recent_dialogue_turns

        return recent_dialogue_turns(cid, limit)
    except Exception:
        return []


def route_skips_api_token(path: str, method: str = "GET") -> bool:
    """Health, the Google callback, canvas share pages, and webhook wake URLs.

    GET /ready is intentionally not listed: Tauri readiness requires the loopback
    token plus identity fields (PR-04 / F28). Public /health stays liveness-only.
    """
    text = (path or "").split("?", 1)[0].rstrip("/") or "/"
    if text in {"/health", "/auth/google/callback"}:
        return True
    # Read-only local canvas share links use their own opaque token.
    if method.upper() == "GET" and text.startswith("/canvas/share/"):
        return True
    return is_webhook_wake_path(text, method)


def remote_page_html(chat_id: str = "", notice: str = "", token: str = "") -> str:
    """A phone page for the open session: the recent transcript and a send box."""
    cid = (chat_id or "").strip()
    blocks: list[str] = []
    for row in remote_transcript(cid):
        blocks.append(
            f'<article class="msg {row["role"]}"><strong>{row["role"]}</strong>'
            f'<div>{_html_escape(row["content"])}</div></article>'
        )
    transcript = "\n".join(blocks) or "<p>No messages in this chat yet.</p>"
    note = f"<p>{_html_escape(notice)}</p>" if notice else ""
    # The API token stays in a cookie set by /remote. It must not appear in the HTML.
    refresh = ""
    if notice and cid:
        refresh = f'<meta http-equiv=refresh content="4;url=/remote?chat={_html_escape(cid)}">'
    return f"""<!doctype html>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta name=referrer content=no-referrer>
{refresh}
<title>Prometheus</title>
<style>
body{{font:16px system-ui,sans-serif;margin:1rem;max-width:40rem}}
.msg{{white-space:pre-wrap;margin:.6rem 0;padding:.6rem;border-radius:8px;background:#f3f3f3}}
.user{{background:#e7f6ec}}
textarea,input[name=chat]{{width:100%;box-sizing:border-box}}
button{{margin-top:.5rem;font:inherit;padding:.5rem 1rem}}
</style>
<h1>Prometheus</h1>
{note}
{transcript}
<form method=post action="/remote/send">
<input type=hidden name=view value=page>
<label>Chat <input name=chat value="{_html_escape(cid)}" placeholder="blank uses the open chat"></label>
<textarea name=message rows=5 placeholder="Message this session"></textarea>
<button type=submit>Send</button>
</form>
<p>This page talks to the desktop session on this machine. Leave the chat blank to use the one that is open.</p>
"""


def _a2a_dir() -> Path:
    from config import data_root

    path = Path(data_root()) / "a2a"
    path.mkdir(parents=True, exist_ok=True)
    return path


_A2A_ID = re.compile(r"[A-Za-z0-9_]{1,64}\Z")


def _a2a_file(task_id: str) -> Path | None:
    """A task file inside the a2a directory. Anything else is refused."""
    if _A2A_ID.fullmatch(task_id or "") is None:
        return None
    root = _a2a_dir().resolve()
    path = (root / f"{task_id}.json").resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def submit_a2a_task(message: str, chat_id: str = "") -> dict[str, Any]:
    """Accept a task from another agent and answer it on the next scheduler tick."""
    text = (message or "").strip()
    if not text:
        return {"ok": False, "error": "empty task"}
    cid = (chat_id or "").strip()
    if not cid:
        try:
            from memory.chat_log import get_current_chat_id

            cid = get_current_chat_id() or ""
        except Exception:
            cid = ""
    from agents.lifecycles.product import A2aTaskState, set_a2a_state

    task_id = "task_" + secrets.token_hex(6)
    rec = {
        "id": task_id,
        "chat_id": cid,
        "message": text[:2000],
        "state": set_a2a_state(None, A2aTaskState.SUBMITTED).value,
        "reply": "",
    }
    (_a2a_dir() / f"{task_id}.json").write_text(json.dumps(rec), encoding="utf-8")
    from tools.park_lifecycle import ParkWake

    park_prompt(cid, text, delay_sec=1, reason=ParkWake.A2A.value, task_id=task_id)
    return {"ok": True, "id": task_id, "state": A2aTaskState.SUBMITTED.value}


_A2A_MAX = 64_000


def get_a2a_task(task_id: str) -> dict[str, Any]:
    path = _a2a_file(task_id)
    if path is None or not path.is_file():
        return {"ok": False, "error": "unknown task"}
    try:
        if path.stat().st_size > _A2A_MAX:
            return {"ok": False, "error": "unreadable task"}
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_A2A_MAX)
            more = handle.read(1)
        if more:
            return {"ok": False, "error": "unreadable task"}
        rec = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "error": "unreadable task"}
    if not isinstance(rec, dict):
        return {"ok": False, "error": "unreadable task"}
    rec["ok"] = True
    return rec


def _a2a_text(message: Any) -> str:
    if isinstance(message, str):
        return message.strip()
    if not isinstance(message, dict):
        return ""
    parts = message.get("parts") or []
    texts: list[str] = []
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, str):
                texts.append(part)
            elif isinstance(part, dict):
                texts.append(str(part.get("text") or ""))
    joined = "\n".join(part.strip() for part in texts if str(part).strip()).strip()
    if joined:
        return joined
    return str(message.get("text") or message.get("content") or "").strip()


def a2a_task_view(rec: dict[str, Any]) -> dict[str, Any]:
    """Task object another agent can read: id, state, and the reply when it exists."""
    from agents.lifecycles.product import parse_a2a_state

    state = parse_a2a_state(rec.get("state")).value
    view: dict[str, Any] = {
        "id": rec.get("id"),
        "contextId": rec.get("chat_id") or "",
        "status": {"state": state},
    }
    reply = str(rec.get("reply") or "").strip()
    if reply:
        part = {"kind": "text", "text": reply}
        view["status"]["message"] = {"role": "agent", "parts": [part]}
        view["artifacts"] = [{"parts": [part]}]
    return view


def handle_a2a_rpc(payload: dict[str, Any]) -> dict[str, Any]:
    """JSON-RPC for message/send and tasks/get, the shared agent-to-agent methods."""
    if not isinstance(payload, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    if method in {"message/send", "tasks/send"}:
        message = params.get("message")
        text = _a2a_text(message if message is not None else params.get("text") or "")
        chat_id = str(params.get("contextId") or params.get("chat_id") or "")
        result = submit_a2a_task(text, chat_id)
        if not result.get("ok"):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": result.get("error") or "empty task"},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": a2a_task_view(get_a2a_task(result["id"]))}
    if method == "tasks/get":
        rec = get_a2a_task(str(params.get("id") or params.get("taskId") or ""))
        if not rec.get("ok"):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": "unknown task"}}
        return {"jsonrpc": "2.0", "id": req_id, "result": a2a_task_view(rec)}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown method {method}"}}


def complete_a2a_task(task_id: str, reply: str) -> dict[str, Any]:
    from agents.lifecycles.product import A2aTaskState, set_a2a_state

    rec = get_a2a_task(task_id)
    if not rec.get("ok"):
        return rec
    rec["state"] = set_a2a_state(rec.get("state"), A2aTaskState.COMPLETED).value
    rec["reply"] = (reply or "")[:4000]
    path = _a2a_file(task_id)
    if path is None:
        return {"ok": False, "error": "unknown task"}
    path.write_text(json.dumps({k: v for k, v in rec.items() if k != "ok"}), encoding="utf-8")
    return {"ok": True, "id": task_id, "state": A2aTaskState.COMPLETED.value}


_PARK_MAX = 64_000


def take_due_parked(now: float | None = None) -> list[dict[str, Any]]:
    moment = time.time() if now is None else now
    due: list[dict[str, Any]] = []
    root = _park_dir()
    for path in root.glob("park_*.json"):
        try:
            if path.stat().st_size > _PARK_MAX:
                path.unlink(missing_ok=True)
                continue
            with path.open("r", encoding="utf-8") as handle:
                raw = handle.read(_PARK_MAX)
                more = handle.read(1)
            if more:
                path.unlink(missing_ok=True)
                continue
            rec = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(rec, dict) or float(rec.get("resume_at") or 0) > moment:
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


_WEBHOOK_TOKEN = re.compile(r"[A-Za-z0-9]{1,64}\Z")


def _webhook_path(token: str) -> Path | None:
    """A webhook file inside the automation directory. Anything else is refused."""
    if _WEBHOOK_TOKEN.fullmatch(token or "") is None:
        return None
    root = _hook_dir().resolve()
    path = (root / f"wh_{token}.json").resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def is_webhook_wake_path(path: str, method: str = "POST") -> bool:
    """The wake URL carries its own token, so it does not also need the desktop API header."""
    if (method or "").upper() != "POST":
        return False
    text = (path or "").split("?", 1)[0].rstrip("/")
    prefix = "/automation/webhooks/"
    if not text.startswith(prefix):
        return False
    token = text[len(prefix) :]
    return _WEBHOOK_TOKEN.fullmatch(token) is not None


def create_webhook(chat_id: str, prompt: str) -> dict[str, Any]:
    token = secrets.token_hex(12)
    rec = {"token": token, "chat_id": chat_id, "prompt": (prompt or "")[:2000]}
    (_hook_dir() / f"wh_{token}.json").write_text(json.dumps(rec), encoding="utf-8")
    return {"ok": True, **rec}


_WEBHOOK_MAX = 64_000


def accept_webhook(token: str, note: str = "") -> dict[str, Any]:
    path = _webhook_path(token)
    if path is None or not path.is_file():
        return {"ok": False, "error": "unknown webhook"}
    try:
        if path.stat().st_size > _WEBHOOK_MAX:
            return {"ok": False, "error": "unreadable webhook"}
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_WEBHOOK_MAX)
            more = handle.read(1)
        if more:
            return {"ok": False, "error": "unreadable webhook"}
        rec = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "error": "unreadable webhook"}
    prompt = str(rec.get("prompt") or "webhook")
    if note.strip():
        prompt = f"{prompt}\n\nEvent: {note.strip()[:500]}"
    from tools.park_lifecycle import ParkWake

    parked = park_prompt(str(rec.get("chat_id") or ""), prompt, delay_sec=1, reason=ParkWake.WEBHOOK.value)
    return {"ok": True, "chat_id": rec.get("chat_id") or "", "parked": parked.get("id")}


def _queue_path() -> Path:
    from config import data_root

    return Path(data_root()) / "issue-queue.json"


_QUEUE_MAX = 1_000_000


def _read_issue_queue(path: Path) -> list | None:
    """Queue rows, or None when the file is too large to rewrite safely."""
    try:
        if not path.is_file():
            return []
        if path.stat().st_size > _QUEUE_MAX:
            return None
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_QUEUE_MAX)
            more = handle.read(1)
        if more:
            return None
        data = json.loads(raw)
    except OSError:
        return []
    except (json.JSONDecodeError, UnicodeError):
        return None
    return data if isinstance(data, list) else None


def enqueue_issues(items: list[str]) -> dict[str, Any]:
    path = _queue_path()
    current = _read_issue_queue(path)
    if current is None:
        try:
            if path.is_file() and path.stat().st_size > _QUEUE_MAX:
                return {"ok": False, "error": "The issue queue is too large."}
        except OSError:
            pass
        return {"ok": False, "error": "The issue queue could not be read."}
    from agents.lifecycles.product import IssueQueueStatus, set_issue_status

    added = []
    for item in items:
        text = " ".join(str(item).split())
        if text:
            added.append(
                {
                    "id": "q_" + secrets.token_hex(3),
                    "text": text[:300],
                    "status": set_issue_status(None, IssueQueueStatus.QUEUED).value,
                }
            )
    current.extend(added)
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return {"ok": True, "added": len(added), "queued": len(current)}


def list_issue_queue() -> list[dict[str, Any]]:
    data = _read_issue_queue(_queue_path())
    return data or []


def start_next_issue(chat_id: str = "") -> dict[str, Any]:
    """Mark the next queued issue started and park it for the scheduler."""
    from agents.lifecycles.product import IssueQueueStatus, parse_issue_status, set_issue_status

    path = _queue_path()
    items = _read_issue_queue(path)
    if items is None:
        return {"ok": False, "error": "The issue queue could not be read."}
    chosen = next(
        (
            item
            for item in items
            if parse_issue_status(item.get("status")) == IssueQueueStatus.QUEUED
        ),
        None,
    )
    if not chosen:
        return {"ok": False, "error": "nothing queued"}
    chosen["status"] = set_issue_status(chosen.get("status"), IssueQueueStatus.STARTED).value
    path.write_text(json.dumps(items, indent=2), encoding="utf-8")
    from tools.park_lifecycle import ParkWake

    parked = park_prompt(chat_id, f"Fix: {chosen.get('text')}", delay_sec=1, reason=ParkWake.ISSUE.value)
    return {"ok": True, "item": chosen, "parked": parked.get("id")}


def finish_started_issue(prompt: str, chat_id: str = "") -> dict[str, Any]:
    """Mark the finished issue done and park the next queued one."""
    from agents.lifecycles.product import IssueQueueStatus, parse_issue_status, set_issue_status

    text = " ".join((prompt or "").split())
    if text.lower().startswith("fix:"):
        text = text.split(":", 1)[1].strip()
    path = _queue_path()
    items = _read_issue_queue(path)
    if items is None:
        return {"ok": False, "error": "The issue queue could not be read."}
    matched = False
    for item in items:
        if (
            parse_issue_status(item.get("status")) == IssueQueueStatus.STARTED
            and item.get("text") == text
        ):
            item["status"] = set_issue_status(item.get("status"), IssueQueueStatus.DONE).value
            matched = True
            break
    if not matched:
        return {"ok": False, "error": "no started issue matches that prompt"}
    path.write_text(json.dumps(items, indent=2), encoding="utf-8")
    nxt = start_next_issue(chat_id)
    return {"ok": True, "finished": text, "next": nxt}
