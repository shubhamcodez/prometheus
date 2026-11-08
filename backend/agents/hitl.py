"""Human-in-the-loop gates for high-impact writes. The model cannot bypass these."""
from __future__ import annotations

import copy
import threading
import time
import uuid
from typing import Any, Callable, Optional

import json

from config import data_root, get_autonomy_level, is_desktop_armed, set_desktop_armed
from agents.lifecycles.approval import (
    ActionRisk,
    ApprovalStatus,
    classify_risk_label,
    resolve_approval_status,
)
from agents.lifecycles.mode import autonomy_needs_approval, parse_run_mode

_LOCK = threading.Lock()
_PENDING: dict[str, dict[str, Any]] = {}
_LOADED = False


def _pending_path(*, create: bool = False):
    p = data_root() / "memory" / "pending_approvals.json"
    if create:
        p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _pending_replace_ok(path) -> bool:
    """A missing or empty file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return True
    if size == 0:
        return True
    if size > _PENDING_FILE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_PENDING_FILE_MAX)
            if handle.read(1):
                return False
        data = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, list)


def _persist_pending_locked() -> None:
    path = _pending_path()
    if not _pending_replace_ok(path):
        return
    rows = []
    for rec in _PENDING.values():
        if rec.get("status") != ApprovalStatus.PENDING.value:
            continue
        rows.append({k: v for k, v in rec.items() if k != "_execute"})
    try:
        tmp = _pending_path(create=True).with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_pending_path())
    except OSError:
        pass


def _ensure_pending_loaded() -> None:
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    path = _pending_path()
    if not path.exists():
        return
    try:
        if path.stat().st_size > _PENDING_FILE_MAX:
            return
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_PENDING_FILE_MAX)
            more = handle.read(1)
        if more:
            return
        raw = json.loads(text)
    except (OSError, ValueError):
        return
    if not isinstance(raw, list):
        return
    now = time.time()
    for rec in raw:
        if not isinstance(rec, dict) or not rec.get("id"):
            continue
        if rec.get("status") != ApprovalStatus.PENDING.value:
            continue
        rec = dict(rec)
        rec["_execute"] = None
        rec["stale"] = True
        if now - float(rec.get("created_at") or 0) > _PENDING_TTL_SEC:
            continue
        _PENDING.setdefault(rec["id"], rec)

HIGH_IMPACT_GOOGLE_OPS = frozenset(
    {
        "event_create",
        "create_event",
        "calendar_event_create",
        "event_update",
        "update_event",
        "calendar_event_update",
        "event_delete",
        "delete_event",
        "calendar_event_delete",
        "gmail_send",
        "send_email",
        "send_message",
        "gmail_modify",
        "modify_message",
        "gmail_labels_modify",
    }
)

_SHELL_WRITE_HINTS = (
    "rm ",
    "rmdir",
    "del ",
    "remove-item",
    "move ",
    "mv ",
    "ni ",
    "new-item",
    "set-content",
    "out-file",
    ">",
    "mkdir",
    "git commit",
    "git push",
    "npm publish",
    "pip install",
)


_SHELL_HIGH_IMPACT = (
    "rm ",
    "rmdir",
    "rd ",
    "del ",
    "remove-item",
    "ri ",
    "set-content",
    "out-file",
    ">",
    "git push",
    "npm publish",
    "format ",
    "stop-computer",
    "shutdown",
)


def classify_google_op(op: str) -> str:
    o = (op or "").strip().lower()
    if o in HIGH_IMPACT_GOOGLE_OPS:
        return ActionRisk.HIGH_IMPACT.value
    return ActionRisk.READ.value


def classify_shell_command(command: str) -> str:
    low = (command or "").lower()
    if any(h in low for h in _SHELL_HIGH_IMPACT):
        return ActionRisk.HIGH_IMPACT.value
    if any(h in low for h in _SHELL_WRITE_HINTS):
        return ActionRisk.WRITE.value
    return ActionRisk.READ.value


def needs_approval(risk: str, autonomy: Optional[str] = None) -> bool:
    from agents.execution_policy import force_hitl, mode_label

    mode = parse_run_mode(mode_label())
    if mode.value in ("ask", "plan"):
        return True
    level = autonomy or get_autonomy_level()
    r = classify_risk_label(risk)
    if force_hitl("write") and r in (ActionRisk.WRITE, ActionRisk.HIGH_IMPACT):
        return True
    return autonomy_needs_approval(level, r)


def _public_pending(rec: dict[str, Any]) -> dict[str, Any]:
    """A copy without the executor, so a caller cannot change the stored approval."""
    shown = {key: value for key, value in rec.items() if key != "_execute"}
    args = shown.get("args")
    if isinstance(args, dict):
        shown["args"] = copy.deepcopy(args)
    return shown


def enqueue_approval(
    *,
    kind: str,
    summary: str,
    args: dict[str, Any],
    chat_id: Optional[str] = None,
    execute: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    approval_id = str(uuid.uuid4())
    rec = {
        "id": approval_id,
        "kind": kind,
        "summary": (summary or "")[:800],
        "args": copy.deepcopy(args) if isinstance(args, dict) else {},
        "chat_id": chat_id or "",
        "status": ApprovalStatus.PENDING.value,
        "created_at": time.time(),
        "_execute": execute,
    }
    with _LOCK:
        _ensure_pending_loaded()
        _prune_pending_locked()
        _PENDING[approval_id] = rec
        _persist_pending_locked()
    public = _public_pending(rec)
    if chat_id:
        try:
            from agents.agent_state import append_hitl, load_state

            st = load_state(chat_id)
            append_hitl(st, public)
        except Exception:
            pass
    return public


_PENDING_TTL_SEC = 6 * 60 * 60
_PENDING_MAX = 80
_PENDING_FILE_MAX = 1_000_000


def _prune_pending_locked() -> None:
    now = time.time()
    stale = [
        aid
        for aid, rec in _PENDING.items()
        if rec.get("status") != ApprovalStatus.PENDING.value
        or now - float(rec.get("created_at") or 0) > _PENDING_TTL_SEC
    ]
    for aid in stale:
        _PENDING.pop(aid, None)
    if len(_PENDING) > _PENDING_MAX:
        oldest = sorted(_PENDING.items(), key=lambda kv: kv[1].get("created_at") or 0)
        for aid, _ in oldest[: len(_PENDING) - _PENDING_MAX]:
            _PENDING.pop(aid, None)


def list_pending(chat_id: Optional[str] = None) -> list[dict[str, Any]]:
    with _LOCK:
        _ensure_pending_loaded()
        _prune_pending_locked()
        items = []
        for rec in _PENDING.values():
            if rec.get("status") != ApprovalStatus.PENDING.value:
                continue
            rec_chat = rec.get("chat_id") or ""
            if chat_id and rec_chat != chat_id:
                continue
            items.append(_public_pending(rec))
        return sorted(items, key=lambda x: x.get("created_at") or 0)


def resolve_approval(approval_id: str, approve: bool, *, chat_id: Optional[str] = None) -> dict[str, Any]:
    with _LOCK:
        rec = _PENDING.get(approval_id)
        if not rec:
            return {"ok": False, "error": "unknown_approval"}
        rec_chat = rec.get("chat_id") or ""
        want = (chat_id or "").strip()
        if want and rec_chat and rec_chat != want:
            return {"ok": False, "error": "approval_chat_mismatch"}
        if rec.get("status") != ApprovalStatus.PENDING.value:
            return {"ok": False, "error": "already_resolved", "status": rec.get("status")}
        fn = rec.get("_execute")
        if rec.get("stale") or not callable(fn):
            rec["status"] = resolve_approval_status(rec.get("status"), expired=True).value
            _persist_pending_locked()
            return {
                "ok": False,
                "error": "This approval expired after a restart. Ask Prometheus to retry the action.",
                "id": approval_id,
                "stale": True,
            }
        if not approve:
            rec["status"] = resolve_approval_status(rec.get("status"), approve=False).value
            _persist_pending_locked()
            return {"ok": True, "status": ApprovalStatus.DENIED.value, "id": approval_id}
        from agents.execution_policy import assert_allowed

        gate = {
            "shell": "shell",
            "google": "google_write",
            "desktop": "desktop",
            "browser": "browser",
            "workspace_write": "workspace_write",
        }.get(str(rec.get("kind") or ""))
        if gate:
            blocked = assert_allowed(gate)
            if blocked:
                return {
                    "ok": False,
                    "blocked": True,
                    "error": blocked,
                    "id": approval_id,
                    "status": ApprovalStatus.PENDING.value,
                }
        rec["status"] = resolve_approval_status(rec.get("status"), approve=True).value
        _persist_pending_locked()
    result = None
    error = None
    if callable(fn):
        try:
            from config import in_quiet_hours
            from tools.shell_runner import why_command_blocked

            kind = rec.get("kind") or ""
            args = rec.get("args") or {}
            if kind == "shell":
                if in_quiet_hours():
                    raise RuntimeError("Quiet hours are enabled; shell is paused.")
                cmd = str(args.get("command") or "")
                blocked = why_command_blocked(cmd) if cmd else None
                if blocked:
                    raise RuntimeError(f"Command blocked: {blocked}")
            result = fn()
        except Exception as e:
            error = str(e)
    public = {k: v for k, v in rec.items() if k != "_execute"}
    public["result"] = result
    public["error"] = error
    public["ok"] = error is None
    return public


def _custom_agent_google_block(op: str, tools: Optional[list]) -> Optional[dict[str, Any]]:
    """send and delete are allow-list flags, not router specialists."""
    if tools is None:
        return None
    allowed = {str(name).strip().lower() for name in tools if str(name).strip()}
    name = (op or "").strip().lower()
    if name in {"gmail_send", "send_email", "send_message"} and "send" not in allowed:
        return {
            "ok": False,
            "blocked": True,
            "error": "This agent does not have send enabled.",
            "op": name,
        }
    if name in {"event_delete", "delete_event", "calendar_event_delete"} and "delete" not in allowed:
        return {
            "ok": False,
            "blocked": True,
            "error": "This agent does not have delete enabled.",
            "op": name,
        }
    return None


def maybe_gate_google(
    op: str,
    args: dict[str, Any],
    *,
    chat_id: Optional[str] = None,
    execute: Callable[[], Any],
    custom_agent_tools: Optional[list] = None,
) -> dict[str, Any]:
    from agents.execution_policy import deny_if_blocked

    flagged = _custom_agent_google_block(op, custom_agent_tools)
    if flagged:
        return flagged
    blocked = deny_if_blocked("google_write" if classify_google_op(op) != "read" else "read")
    if blocked and classify_google_op(op) != "read":
        return blocked
    risk = classify_google_op(op)
    if not needs_approval(risk):
        return execute()
    pending = enqueue_approval(
        kind="google",
        summary=f"Google {op}: {args}",
        args={"op": op, **(args or {})},
        chat_id=chat_id,
        execute=execute,
    )
    return {
        "ok": False,
        "pending_approval": True,
        "approval_id": pending["id"],
        "error": "Awaiting user confirmation in the Prometheus window.",
        "op": op,
    }


def maybe_gate_shell(
    command: str,
    *,
    chat_id: Optional[str] = None,
    execute: Callable[[], Any],
) -> dict[str, Any]:
    from agents.execution_policy import deny_if_blocked
    from agents.run_control import record_checkpoint

    blocked = deny_if_blocked("shell")
    if blocked:
        return blocked
    from config import in_quiet_hours

    if in_quiet_hours():
        return {"ok": False, "error": "Quiet hours are enabled; shell is paused."}
    risk = classify_shell_command(command)
    if classify_risk_label(risk) in (ActionRisk.WRITE, ActionRisk.HIGH_IMPACT):
        try:
            record_checkpoint(
                None,
                kind="shell",
                summary=f"shell: {(command or '')[:120]}",
                payload={"command": command},
            )
        except Exception:
            pass
    if not needs_approval(risk):
        return execute()
    pending = enqueue_approval(
        kind="shell",
        summary=f"Run host command: {command}",
        args={"command": command},
        chat_id=chat_id,
        execute=execute,
    )
    return {
        "ok": False,
        "pending_approval": True,
        "approval_id": pending["id"],
        "error": "Awaiting user confirmation before running this command.",
        "command": command,
    }


_DESKTOP_OK = threading.local()


def desktop_input_approved() -> bool:
    return bool(getattr(_DESKTOP_OK, "on", False))


class _DesktopGrant:
    def __enter__(self):
        _DESKTOP_OK.on = True
        return self

    def __exit__(self, *_exc):
        _DESKTOP_OK.on = False
        return False


def grant_desktop_input():
    """Allow pointer actions for the duration of an already-approved desktop run."""
    return _DesktopGrant()


def require_desktop_armed() -> Optional[str]:
    """Return an error message if GUI control is not armed."""
    from agents.execution_policy import assert_allowed

    blocked = assert_allowed("desktop")
    if blocked:
        return blocked
    if is_desktop_armed():
        return None
    return (
        "Screen control is not armed. Turn on **Screen control** in Settings "
        "for this session, then retry."
    )


def arm_desktop(armed: bool) -> bool:
    from agents.lifecycles.desktop import DesktopArm, set_desktop_arm

    next_arm = set_desktop_arm(
        DesktopArm.ARMED if is_desktop_armed() else DesktopArm.OFF,
        armed=bool(armed),
    )
    set_desktop_armed(next_arm == DesktopArm.ARMED)
    return is_desktop_armed()
