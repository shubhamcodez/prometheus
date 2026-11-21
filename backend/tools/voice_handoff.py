"""F29: typed voice → gateway action handoff (ProposeActionTask).

Realtime voice stays outside the agent graph. Actuation must go through this
module: transcribed intent → read-back → explicit ack (when sensitive) →
authorized task with source ``voice_handoff`` → outcome read-back.

Voice never inherits desktop, shell, or workspace-write ambient rights.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from typing import Any, Optional

SOURCE = "voice_handoff"

# Effects that always need object/recipient/effect read-back + spoken ack.
SENSITIVE_KINDS = frozenset(
    {
        "google_write",
        "shell",
        "desktop",
        "browser",
        "workspace_write",
        "mcp",
        "social_publish",
        "host_exec",
        "send",
        "delete",
    }
)

# Voice itself never carries these rights; a confirmed handoff still goes
# through the normal gateway / execution policy after admission.
VOICE_AMBIENT_DENIED = frozenset(
    {
        "desktop",
        "shell",
        "workspace_write",
        "host_exec",
        "mcp",
        "social_publish",
    }
)

_LOCK = threading.Lock()
_PENDING: dict[str, dict[str, Any]] = {}
_TURN_KEYS: dict[str, str] = {}  # turn_id → proposal/action id (reconnect dedupe)


def _now() -> float:
    return time.time()


def _store_path():
    from config import data_root

    return data_root() / "memory" / "voice_handoff.json"


def _persist_locked() -> None:
    try:
        path = _store_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pending": list(_PENDING.values()),
            "turn_keys": dict(_TURN_KEYS),
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _load_locked() -> None:
    if _PENDING or _TURN_KEYS:
        return
    path = _store_path()
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return
    if not isinstance(data, dict):
        return
    for row in data.get("pending") or []:
        if isinstance(row, dict) and row.get("id"):
            _PENDING[str(row["id"])] = row
    turns = data.get("turn_keys") or {}
    if isinstance(turns, dict):
        for k, v in turns.items():
            _TURN_KEYS[str(k)] = str(v)


def is_sensitive(kind: str) -> bool:
    return (kind or "").strip().lower() in SENSITIVE_KINDS


def voice_ambient_allows(kind: str) -> bool:
    """Realtime voice session tools never imply these capability kinds."""
    return (kind or "").strip().lower() not in VOICE_AMBIENT_DENIED


def readback_complete(readback: Optional[dict[str, Any]]) -> bool:
    if not isinstance(readback, dict):
        return False
    object_ = str(readback.get("object") or "").strip()
    recipient = str(readback.get("recipient") or "").strip()
    effect = str(readback.get("effect") or "").strip()
    return bool(object_ and recipient and effect)


def build_readback_speech(readback: dict[str, Any]) -> str:
    object_ = str(readback.get("object") or "").strip()
    recipient = str(readback.get("recipient") or "").strip()
    effect = str(readback.get("effect") or "").strip()
    return (
        f"I will {effect} {object_} for {recipient}. "
        "Say yes to confirm, or cancel."
    )


def outcome_speech(status: str, *, detail: str = "") -> str:
    """Accessible outcome phrases — never claim success without a receipt."""
    st = (status or "").strip().lower()
    if st in ("completed", "sent", "done", "verified"):
        base = "I completed it and received provider confirmation."
    elif st in ("drafted", "staged"):
        base = "I found the draft. I have not sent it."
    elif st in ("denied", "refused", "cancelled", "canceled"):
        base = "I have not done it. The action was cancelled or refused."
    elif st in ("unknown", "uncertain"):
        base = "I cannot verify whether it finished."
    elif st in ("failed", "error"):
        base = "It failed. I have not claimed success."
    else:
        base = "I cannot verify whether it finished."
    extra = " ".join((detail or "").split())
    if extra:
        return f"{base} {extra}".strip()
    return base


def propose_action(
    *,
    intent: str,
    kind: str,
    chat_id: str = "",
    session_id: str = "",
    turn_id: str = "",
    readback: Optional[dict[str, Any]] = None,
    args: Optional[dict[str, Any]] = None,
    partial: bool = False,
) -> dict[str, Any]:
    """Stage a ProposeActionTask. Sensitive kinds without read-back are refused.

    Partial (interim) transcripts never admit — only a final confirmed intent.
    """
    text = " ".join((intent or "").split())
    k = (kind or "").strip().lower()
    if not text:
        return {"ok": False, "status": "denied", "error": "empty intent", "source": SOURCE}
    if not k:
        return {"ok": False, "status": "denied", "error": "missing kind", "source": SOURCE}
    if partial:
        return {
            "ok": False,
            "status": "denied",
            "error": "partial transcript; wait for final intent",
            "source": SOURCE,
            "speech": "I am still listening. I have not started that yet.",
        }

    tid = (turn_id or "").strip()
    with _LOCK:
        _load_locked()
        if tid and tid in _TURN_KEYS:
            existing = _PENDING.get(_TURN_KEYS[tid])
            if existing:
                return {**existing, "ok": existing.get("status") != "denied", "deduped": True}

        rb = dict(readback or {})
        sensitive = is_sensitive(k)
        if sensitive and not readback_complete(rb):
            rec = {
                "id": uuid.uuid4().hex[:12],
                "status": "denied",
                "intent": text[:4000],
                "kind": k,
                "chat_id": (chat_id or "").strip(),
                "session_id": (session_id or "").strip(),
                "turn_id": tid,
                "source": SOURCE,
                "error": "sensitive action lacks read-back",
                "speech": "I need to confirm what, to whom, and what will change before I do that.",
                "created_at": _now(),
                "ambient_denied": sorted(VOICE_AMBIENT_DENIED),
            }
            _PENDING[rec["id"]] = rec
            if tid:
                _TURN_KEYS[tid] = rec["id"]
            _persist_locked()
            return {**rec, "ok": False}

        proposal_id = uuid.uuid4().hex[:12]
        status = "awaiting_confirmation" if sensitive else "admitted"
        speech = build_readback_speech(rb) if sensitive else (
            f"Starting: {text[:200]}"
        )
        rec = {
            "id": proposal_id,
            "status": status,
            "intent": text[:4000],
            "kind": k,
            "chat_id": (chat_id or "").strip(),
            "session_id": (session_id or "").strip(),
            "turn_id": tid,
            "source": SOURCE,
            "readback": rb if sensitive else rb,
            "args": dict(args or {}),
            "speech": speech,
            "requires_confirmation": sensitive,
            "confirmed": False,
            "created_at": _now(),
            "ambient_denied": sorted(VOICE_AMBIENT_DENIED),
            "task_spec": None,
        }
        if status == "admitted":
            rec["task_spec"] = _task_spec(rec)
            rec["confirmed"] = True
        _PENDING[proposal_id] = rec
        if tid:
            _TURN_KEYS[tid] = proposal_id
        _persist_locked()
        return {**rec, "ok": True}


def confirm_action(
    proposal_id: str,
    *,
    acknowledged: bool,
    ack_text: str = "",
) -> dict[str, Any]:
    """Explicit spoken/UI acknowledgment for a sensitive proposed action."""
    pid = (proposal_id or "").strip()
    with _LOCK:
        _load_locked()
        rec = _PENDING.get(pid)
        if not rec:
            return {"ok": False, "status": "denied", "error": "unknown proposal", "source": SOURCE}
        if rec.get("status") == "denied":
            return {**rec, "ok": False}
        if rec.get("status") in ("completed", "failed", "unknown", "cancelled"):
            return {**rec, "ok": rec.get("status") == "completed", "deduped": True}
        if not rec.get("requires_confirmation"):
            if not rec.get("task_spec"):
                rec["task_spec"] = _task_spec(rec)
                rec["status"] = "admitted"
                rec["confirmed"] = True
                _persist_locked()
            return {**rec, "ok": True}
        if not acknowledged:
            rec["status"] = "cancelled"
            rec["confirmed"] = False
            rec["speech"] = outcome_speech("cancelled")
            rec["ack_text"] = (ack_text or "").strip()[:500]
            _persist_locked()
            return {**rec, "ok": False}
        # Require a prior complete read-back (gateway refuses without it).
        if not readback_complete(rec.get("readback")):
            rec["status"] = "denied"
            rec["error"] = "sensitive action lacks read-back"
            rec["speech"] = "I still need a clear read-back before I can continue."
            _persist_locked()
            return {**rec, "ok": False}
        rec["status"] = "admitted"
        rec["confirmed"] = True
        rec["ack_text"] = (ack_text or "").strip()[:500]
        rec["task_spec"] = _task_spec(rec)
        rec["speech"] = "Confirmed. I am handing this to the task gateway."
        _persist_locked()
        return {**rec, "ok": True}


def record_outcome(
    proposal_id: str,
    *,
    status: str,
    detail: str = "",
    receipt: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Attach an independent outcome and build accessible speech."""
    pid = (proposal_id or "").strip()
    st = (status or "").strip().lower() or "unknown"
    with _LOCK:
        _load_locked()
        rec = _PENDING.get(pid)
        if not rec:
            return {
                "ok": False,
                "status": "unknown",
                "error": "unknown proposal",
                "speech": outcome_speech("unknown"),
                "source": SOURCE,
            }
        if rec.get("status") not in ("admitted", "completed", "failed", "unknown"):
            # Interrupted confirmation must not invent success.
            if st in ("completed", "sent", "done", "verified"):
                st = "unknown"
                detail = (detail or "") + " confirmation was interrupted"
        rec["status"] = st if st not in ("sent", "done", "verified") else "completed"
        if st in ("sent", "done", "verified"):
            rec["status"] = "completed"
        rec["outcome_detail"] = (detail or "").strip()[:2000]
        if receipt is not None:
            rec["receipt"] = receipt
        # No receipt → never claim verified success.
        if rec["status"] == "completed" and not receipt:
            rec["status"] = "unknown"
            detail = (detail or "") + " missing provider receipt"
            rec["outcome_detail"] = detail.strip()[:2000]
        rec["speech"] = outcome_speech(rec["status"], detail=rec.get("outcome_detail") or "")
        _persist_locked()
        return {**rec, "ok": rec["status"] == "completed"}


def barge_in(*, phase: str, turn_id: str = "", cancel_proposal_id: str = "") -> dict[str, Any]:
    """Barge-in during speech: interrupt output without duplicating a turn log."""
    from agents.lifecycles.voice import VoicePhase, set_voice_phase

    next_phase = set_voice_phase(phase, VoicePhase.INTERRUPTED, strict=False)
    if next_phase != VoicePhase.INTERRUPTED:
        # Already not speaking — still allow cancel of an open confirmation.
        next_phase = set_voice_phase(phase, VoicePhase.LISTENING, strict=False)

    cancelled = None
    pid = (cancel_proposal_id or "").strip()
    with _LOCK:
        _load_locked()
        if pid and pid in _PENDING:
            rec = _PENDING[pid]
            if rec.get("status") == "awaiting_confirmation":
                rec["status"] = "cancelled"
                rec["speech"] = outcome_speech("cancelled", detail="interrupted during confirmation")
                cancelled = rec["id"]
                _persist_locked()
        tid = (turn_id or "").strip()
        # Do not invent a second turn key on barge-in.
        deduped = bool(tid and tid in _TURN_KEYS)

    return {
        "ok": True,
        "phase": str(next_phase.value if hasattr(next_phase, "value") else next_phase),
        "cancelled_proposal_id": cancelled,
        "duplicate_log": False,
        "turn_deduped": deduped,
        "source": SOURCE,
    }


def reconnect_session(
    *,
    phase: str,
    turn_id: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    """Mid-session reconnect: move to reconnecting, then listening; dedupe turns."""
    from agents.lifecycles.voice import VoicePhase, set_voice_phase

    mid = set_voice_phase(phase, VoicePhase.RECONNECTING, strict=False)
    if mid != VoicePhase.RECONNECTING and str(phase) not in (
        VoicePhase.RECONNECTING.value,
        "reconnecting",
    ):
        # From idle, reconnect starts at connecting.
        mid = set_voice_phase(VoicePhase.IDLE, VoicePhase.CONNECTING, strict=False)
        mid = set_voice_phase(mid, VoicePhase.RECONNECTING, strict=False)
    restored = set_voice_phase(mid, VoicePhase.LISTENING, strict=False)

    tid = (turn_id or "").strip()
    with _LOCK:
        _load_locked()
        existing = _TURN_KEYS.get(tid) if tid else None
        proposal = _PENDING.get(existing) if existing else None

    return {
        "ok": True,
        "phase": str(restored.value if hasattr(restored, "value") else restored),
        "session_id": (session_id or "").strip(),
        "turn_id": tid,
        "deduped": bool(proposal),
        "proposal_id": (proposal or {}).get("id"),
        "source": SOURCE,
    }


def authorize_handoff_effect(kind: str, *, proposal_id: str = "") -> dict[str, Any]:
    """Gateway check for a voice-admitted effect. Ambient voice rights stay denied."""
    k = (kind or "").strip().lower()
    if not voice_ambient_allows(k) and not proposal_id:
        return {
            "ok": False,
            "allowed": False,
            "kind": k,
            "source": SOURCE,
            "error": "voice session has no ambient grant for this kind; propose+confirm first",
        }
    with _LOCK:
        _load_locked()
        rec = _PENDING.get((proposal_id or "").strip()) if proposal_id else None
    if proposal_id and (not rec or rec.get("status") != "admitted"):
        return {
            "ok": False,
            "allowed": False,
            "kind": k,
            "source": SOURCE,
            "error": "no admitted voice handoff for this effect",
        }
    if rec and rec.get("requires_confirmation") and not rec.get("confirmed"):
        return {
            "ok": False,
            "allowed": False,
            "kind": k,
            "source": SOURCE,
            "error": "sensitive action lacks confirmation",
        }
    if rec and rec.get("requires_confirmation") and not readback_complete(rec.get("readback")):
        return {
            "ok": False,
            "allowed": False,
            "kind": k,
            "source": SOURCE,
            "error": "sensitive action lacks read-back",
        }

    # Prefer capability gateway when present; otherwise execution_policy.
    try:
        from runtime.gateway import authorize

        decision = authorize(k, source=SOURCE)
        return {
            "ok": decision.allowed,
            "allowed": decision.allowed,
            "kind": k,
            "source": SOURCE,
            "reason": decision.reason,
            "effect_class": str(decision.effect_class),
            "proposal_id": (rec or {}).get("id"),
        }
    except Exception:
        pass
    try:
        from agents.execution_policy import evaluate_kind

        err = evaluate_kind(k)
        return {
            "ok": err is None,
            "allowed": err is None,
            "kind": k,
            "source": SOURCE,
            "reason": err or "",
            "proposal_id": (rec or {}).get("id"),
        }
    except Exception as exc:
        return {
            "ok": False,
            "allowed": False,
            "kind": k,
            "source": SOURCE,
            "error": str(exc),
        }


def get_proposal(proposal_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        _load_locked()
        rec = _PENDING.get((proposal_id or "").strip())
        return dict(rec) if rec else None


def _task_spec(rec: dict[str, Any]) -> dict[str, Any]:
    digest = hashlib.sha256(
        json.dumps(
            {
                "intent": rec.get("intent"),
                "kind": rec.get("kind"),
                "readback": rec.get("readback") or {},
                "args": rec.get("args") or {},
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    return {
        "task_id": rec["id"],
        "version": 1,
        "principal_id": "local_user",
        "source": SOURCE,
        "kind": rec.get("kind"),
        "intent": rec.get("intent"),
        "chat_id": rec.get("chat_id") or "",
        "effect_digest": digest,
        "readback": rec.get("readback") or {},
        "capability_ceiling": "explicit_grant_only",
        "ambient_denied": list(rec.get("ambient_denied") or sorted(VOICE_AMBIENT_DENIED)),
    }


def reset_memory_for_tests() -> None:
    """Test helper — clear in-process handoff state."""
    with _LOCK:
        _PENDING.clear()
        _TURN_KEYS.clear()
