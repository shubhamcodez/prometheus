"""In-flight run registry: spend caps, cancel, steer, checkpoints, child specialists."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Optional

from config import chats_dir, get_spend_limits
from agents.lifecycles.run import (
    ChildRunStatus,
    RunStatus,
    cancel_run_status,
    finish_child_status,
    finish_run_status,
    parse_run_status,
    start_run_status,
)

_LOCK = threading.Lock()
_RUNS: dict[str, dict[str, Any]] = {}
_CURRENT_RUN: ContextVar[Optional[str]] = ContextVar("prometheus_run_id", default=None)
_CURRENT_CHAT: ContextVar[Optional[str]] = ContextVar("prometheus_chat_id", default=None)
# (root, run filter, limit, file count, newest mtime) -> public rows.
# The poll reads this instead of parsing checkpoint payloads again.
_CP_LIST_CACHE: tuple | None = None
_CP_CACHE_LOCK = threading.Lock()
_CP_WRITES: dict[str, int] = {}

# F22: frozen per-run execution pin. Global /model or settings must not mutate it.
EXECUTION_PIN_VERSION = 1


def set_current_ids(*, run_id: Optional[str] = None, chat_id: Optional[str] = None) -> None:
    if run_id is not None:
        _CURRENT_RUN.set(run_id or None)
    if chat_id is not None:
        _CURRENT_CHAT.set(chat_id or None)


def reset_for_tests() -> None:
    """Drop in-memory runs and context ids so suites cannot bleed pins (S0/CI)."""
    global _CP_LIST_CACHE
    with _LOCK:
        _RUNS.clear()
        _RECENT_COSTS.clear()
        _CP_WRITES.clear()
    with _CP_CACHE_LOCK:
        _CP_LIST_CACHE = None
    set_current_ids(run_id="", chat_id="")


def current_run_id() -> Optional[str]:
    return _CURRENT_RUN.get()


def current_chat_id() -> Optional[str]:
    return _CURRENT_CHAT.get()


def bind_turn_run(*, run_id: Optional[str] = None, chat_id: Optional[str] = None) -> None:
    """Align the context run with this turn before supervisor gates (F22).

    A prior ``start_run`` must not leave its pin current when the turn carries a
    different ``run_id`` — otherwise that pin's Ask/Plan mode leaks into Agent
    gates and can re-enter or drop coding incorrectly. Unknown run ids clear the
    current run so ``mode_label`` falls back to settings until admission freezes
    a fresh pin.
    """
    rid = (run_id or "").strip() or None
    kwargs: dict[str, Optional[str]] = {}
    if chat_id is not None:
        kwargs["chat_id"] = (chat_id or "").strip() or ""
    if not rid:
        kwargs["run_id"] = ""
        set_current_ids(**kwargs)
        return
    if rid == current_run_id():
        if kwargs:
            set_current_ids(**kwargs)
        return
    with _LOCK:
        known = rid in _RUNS
    kwargs["run_id"] = rid if known else ""
    set_current_ids(**kwargs)


def estimate_tokens(text: str) -> int:
    return max(0, len(text or "") // 4)


def _capture_billing_pin() -> dict[str, Any]:
    """Freeze provider/model used for pricing for the life of this run (F18)."""
    provider = ""
    model_id = ""
    try:
        from agents.models.effort import capability
        from config import get_llm_provider, get_local_model_id

        provider = str(get_llm_provider() or "").strip().lower()
        if provider == "local":
            model_id = str(get_local_model_id() or "local")
        else:
            model_id = str((capability(provider) or {}).get("model") or "")
    except Exception:
        provider = provider or "openai"
    return {
        "provider": provider or "openai",
        "model_id": model_id,
        "pinned_at": time.time(),
    }


def _prompt_bundle_hash() -> str:
    """Lightweight stamp of identity prompt files. Not a full TaskSpec hash."""
    try:
        from config import data_root

        root = data_root() / "identity"
        parts: list[str] = []
        for name in ("SOUL.md", "USER.md", "MEMORY.md"):
            path = root / name
            try:
                st = path.stat()
                parts.append(f"{name}:{int(st.st_mtime_ns)}:{int(st.st_size)}")
            except OSError:
                parts.append(f"{name}:missing")
        raw = "|".join(parts).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]
    except Exception:
        return ""


def capture_execution_pin(
    *,
    unattended: Optional[bool] = None,
    trigger: str = "",
    run_mode: Optional[str] = None,
    provider: Optional[str] = None,
    model_id: Optional[str] = None,
    autonomy: Optional[str] = None,
) -> dict[str, Any]:
    """Snapshot mode/provider/model/autonomy for one admitted run (F22).

    Values are frozen at capture time. Later ``set_run_mode`` / ``/model`` /
    settings writes must not change this dict for an in-flight run.
    """
    from config import (
        get_autonomy_level,
        get_llm_provider,
        get_local_model_id,
        get_routing_model,
        get_run_mode,
    )

    if unattended is None:
        try:
            from agents.execution_policy import is_unattended

            unattended = bool(is_unattended())
        except Exception:
            unattended = False
    else:
        unattended = bool(unattended)

    prov = (provider or get_llm_provider() or "openai").strip().lower()
    mid = (model_id or "").strip()
    if not mid:
        mid = get_routing_model(prov)
        if prov == "local":
            local = (get_local_model_id() or "").strip()
            if local:
                mid = local
    mode = (run_mode or get_run_mode() or "ask").strip().lower()
    auto = (autonomy or get_autonomy_level() or "gated").strip().lower()
    trig = (trigger or "").strip().lower()
    if not trig:
        trig = "scheduled" if unattended else "interactive"

    return {
        "version": EXECUTION_PIN_VERSION,
        "run_mode": mode,
        "provider": prov,
        "model_id": mid,
        "autonomy": auto,
        "prompt_bundle_hash": _prompt_bundle_hash(),
        "unattended": unattended,
        "trigger": trig,
        "revoked": False,
        "revoked_at": None,
        "revoke_reason": "",
        "captured_at": time.time(),
    }


def _freeze_pin(pin: Optional[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(pin, dict):
        return capture_execution_pin()
    return copy.deepcopy(pin)


def current_execution_pin() -> Optional[dict[str, Any]]:
    """Frozen pin for the current context run, or None."""
    rid = current_run_id()
    if not rid:
        return None
    with _LOCK:
        rec = _RUNS.get(rid)
        pin = rec.get("pin") if rec else None
        return copy.deepcopy(pin) if isinstance(pin, dict) else None


def get_execution_pin(run_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    rid = (run_id or current_run_id() or "").strip()
    if not rid:
        return None
    with _LOCK:
        rec = _RUNS.get(rid)
        pin = rec.get("pin") if rec else None
        return copy.deepcopy(pin) if isinstance(pin, dict) else None


def pin_is_active(pin: Optional[dict[str, Any]]) -> bool:
    """True while the frozen pin still governs an in-flight run.

    Revoked pins never govern. A latched cancel also ends the grant: the next
    turn must not inherit that run's mode/provider via a stale current_run_id
    (F22 + stopped-coding resume).
    """
    if not (isinstance(pin, dict) and pin and not pin.get("revoked")):
        return False
    rid = current_run_id()
    if rid and is_cancelled(rid):
        return False
    return True


def revoke_execution_pin(
    run_id: Optional[str] = None,
    *,
    reason: str = "",
) -> Optional[dict[str, Any]]:
    """Mark the run pin revoked. Revocation always wins over the frozen grant."""
    rid = (run_id or current_run_id() or "").strip()
    if not rid:
        return None
    with _LOCK:
        rec = _RUNS.get(rid)
        if not rec:
            return None
        pin = rec.get("pin")
        if not isinstance(pin, dict):
            pin = capture_execution_pin()
            rec["pin"] = pin
        pin["revoked"] = True
        pin["revoked_at"] = time.time()
        pin["revoke_reason"] = (reason or "")[:400]
        rec["updated_at"] = time.time()
        return public_run(rec)


def effective_run_mode() -> str:
    """Pinned run_mode while the run is live; else global config."""
    pin = current_execution_pin()
    if pin_is_active(pin) and pin.get("run_mode"):
        return str(pin["run_mode"]).strip().lower()
    from config import get_run_mode

    return get_run_mode()


def effective_provider() -> str:
    pin = current_execution_pin()
    if pin_is_active(pin) and pin.get("provider"):
        return str(pin["provider"]).strip().lower()
    from config import get_llm_provider

    return get_llm_provider()


def effective_model_id() -> str:
    pin = current_execution_pin()
    if pin_is_active(pin) and pin.get("model_id"):
        return str(pin["model_id"]).strip()
    from config import get_llm_provider, get_local_model_id, get_routing_model

    prov = get_llm_provider()
    if prov == "local":
        local = (get_local_model_id() or "").strip()
        if local:
            return local
    return get_routing_model(prov)


def effective_autonomy() -> str:
    pin = current_execution_pin()
    if pin_is_active(pin) and pin.get("autonomy"):
        return str(pin["autonomy"]).strip().lower()
    from config import get_autonomy_level

    return get_autonomy_level()


def pin_revocation_block() -> Optional[str]:
    pin = current_execution_pin()
    if isinstance(pin, dict) and pin.get("revoked"):
        why = (pin.get("revoke_reason") or "").strip()
        if why:
            return f"This run's execution pin was revoked: {why}"
        return "This run's execution pin was revoked."
    return None


def _checkpoints_dir(run_id: str) -> Path:
    d = Path(chats_dir()) / "checkpoints" / "".join(
        c if c.isalnum() or c in "-_" else "_" for c in (run_id or "run")
    )
    d.mkdir(parents=True, exist_ok=True)
    return d


def start_run(
    *,
    chat_id: str = "",
    task_id: str = "",
    run_id: Optional[str] = None,
    pin: Optional[dict[str, Any]] = None,
    unattended: Optional[bool] = None,
    trigger: str = "",
) -> dict[str, Any]:
    rid = run_id or str(uuid.uuid4())
    with _LOCK:
        existing = _RUNS.get(rid)
        if existing:
            existing["chat_id"] = chat_id or existing.get("chat_id") or ""
            if task_id:
                existing["task_id"] = task_id
            existing["updated_at"] = time.time()
            # Do not uncancel an in-flight Stop, and do not reset stop_reason.
            # Do not refresh the execution pin — admission snapshot stays frozen.
            existing["status"] = start_run_status(existing.get("status")).value
            # Billing pin stays frozen for the life of the run.
            if not isinstance(existing.get("billing_pin"), dict):
                existing["billing_pin"] = _capture_billing_pin()
            _prune_runs_locked()
            return public_run(existing)
    frozen = (
        _freeze_pin(pin)
        if pin is not None
        else capture_execution_pin(unattended=unattended, trigger=trigger)
    )
    rec = {
        "run_id": rid,
        "chat_id": chat_id or "",
        "task_id": task_id or "",
        "status": RunStatus.RUNNING.value,
        "tokens_in": 0,
        "tokens_out": 0,
        "reserved_tokens": 0,
        "usage_source": "estimated",
        "billing_pin": _capture_billing_pin(),
        "started_at": time.time(),
        "updated_at": time.time(),
        "cancel": threading.Event(),
        "steer": [],
        "children": [],
        "checkpoints": [],
        "stop_reason": "",
        "pin": frozen,
    }
    with _LOCK:
        _prune_runs_locked()
        _RUNS[rid] = rec
    set_current_ids(run_id=rid, chat_id=chat_id or None)
    if task_id:
        try:
            from agents.tasks import update_task

            update_task(task_id, pin=copy.deepcopy(frozen), run_id=rid)
        except Exception:
            pass
    return public_run(rec)


def _prune_runs_locked() -> None:
    """Keep every running run and only the newest finished runs."""
    finished = [
        rid
        for rid, rec in _RUNS.items()
        if parse_run_status(rec.get("status")) != RunStatus.RUNNING
    ]
    if len(finished) <= 8:
        return
    finished.sort(key=lambda rid: float(_RUNS[rid].get("updated_at") or 0))
    for rid in finished[:-8]:
        _RUNS.pop(rid, None)


def public_run(rec: dict[str, Any]) -> dict[str, Any]:
    from agents.lifecycles.spend import classify_spend_phase
    from agents.models.pricing import price_usage

    limits = get_spend_limits()
    used = int(rec.get("tokens_in") or 0) + int(rec.get("tokens_out") or 0)
    reserved = int(rec.get("reserved_tokens") or 0)
    # Reservations count against the cap so a parallel call cannot overbook.
    budget_used = used + reserved
    cap = int(limits["max_tokens_per_run"])
    warn = int(limits["warn_tokens"])
    children = []
    for c in rec.get("children") or []:
        children.append({k: v for k, v in c.items() if k != "_cancel"})
    pin = rec.get("pin")
    billing_pin = rec.get("billing_pin") if isinstance(rec.get("billing_pin"), dict) else {}
    priced = price_usage(
        int(rec.get("tokens_in") or 0),
        int(rec.get("tokens_out") or 0),
        provider=billing_pin.get("provider"),
        model_id=billing_pin.get("model_id"),
        source=str(rec.get("usage_source") or "estimated"),
        cached_tokens=int(rec.get("cached_tokens") or 0),
    )
    pub = {
        "run_id": rec.get("run_id"),
        "chat_id": rec.get("chat_id"),
        "task_id": rec.get("task_id"),
        "status": rec.get("status"),
        "live_status": rec.get("live_status") or "",
        "tokens_in": rec.get("tokens_in") or 0,
        "tokens_out": rec.get("tokens_out") or 0,
        "tokens_used": used,
        "reserved_tokens": reserved,
        "usd": priced["usd"],
        "cost_basis": priced.get("cost_basis") or "estimated",
        "usage_source": priced.get("usage_source") or "estimated",
        "billing_pin": dict(billing_pin) if billing_pin else None,
        "cost_rates": {
            "usd_per_million_in": priced.get("usd_per_million_in"),
            "usd_per_million_out": priced.get("usd_per_million_out"),
        },
        "max_tokens": cap,
        "warn_tokens": warn,
        "spend_phase": classify_spend_phase(budget_used, cap, warn).value,
        "started_at": rec.get("started_at"),
        "updated_at": rec.get("updated_at"),
        "children": children,
        "checkpoints": [
            dict(item) if isinstance(item, dict) else item
            for item in list(rec.get("checkpoints") or [])[-12:]
        ],
        "stop_reason": rec.get("stop_reason") or "",
        "cancelled": bool(rec.get("cancel") and rec["cancel"].is_set()),
        "pin": copy.deepcopy(pin) if isinstance(pin, dict) else None,
    }
    if "verified" in rec:
        pub["verified"] = bool(rec.get("verified"))
        pub["verification"] = str(rec.get("verification") or "")
    return pub


def get_run(run_id: Optional[str]) -> Optional[dict[str, Any]]:
    if not run_id:
        return None
    with _LOCK:
        rec = _RUNS.get(run_id)
        return public_run(rec) if rec else None


def list_active(chat_id: Optional[str] = None) -> list[dict[str, Any]]:
    with _LOCK:
        items = [
            r for r in _RUNS.values() if parse_run_status(r.get("status")) == RunStatus.RUNNING
        ]
    if chat_id:
        items = [r for r in items if r.get("chat_id") == chat_id]
    return [public_run(r) for r in items]


def add_tokens(run_id: Optional[str], tin: int = 0, tout: int = 0) -> Optional[dict[str, Any]]:
    """Charge estimated tokens. Prefer ``record_usage`` when provider counts exist."""
    return record_usage(run_id, tin, tout, source="estimated")


def record_usage(
    run_id: Optional[str],
    tin: int = 0,
    tout: int = 0,
    *,
    source: str = "estimated",
    cached_tokens: int = 0,
    consume_reservation: int = 0,
) -> Optional[dict[str, Any]]:
    """Add usage. ``source='provider'`` marks counts as actual provider fields."""
    if not run_id:
        return None
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        rec["tokens_in"] = int(rec.get("tokens_in") or 0) + max(0, int(tin))
        rec["tokens_out"] = int(rec.get("tokens_out") or 0) + max(0, int(tout))
        if cached_tokens:
            rec["cached_tokens"] = int(rec.get("cached_tokens") or 0) + max(0, int(cached_tokens))
        if consume_reservation:
            held = int(rec.get("reserved_tokens") or 0)
            rec["reserved_tokens"] = max(0, held - max(0, int(consume_reservation)))
        # Once any provider usage lands, the run reports actual basis.
        if source == "provider":
            rec["usage_source"] = "provider"
        elif not rec.get("usage_source"):
            rec["usage_source"] = "estimated"
        rec["updated_at"] = time.time()
        return public_run(rec)


def reserve_tokens(run_id: Optional[str], tokens: int) -> Optional[dict[str, Any]]:
    """Hold tokens against the spend cap before a model call completes."""
    if not run_id:
        return None
    amount = max(0, int(tokens or 0))
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        rec["reserved_tokens"] = int(rec.get("reserved_tokens") or 0) + amount
        rec["updated_at"] = time.time()
        return public_run(rec)


def release_reservation(run_id: Optional[str], tokens: int | None = None) -> Optional[dict[str, Any]]:
    """Drop a reservation (cancel / unused). Does not invent charged progress."""
    if not run_id:
        return None
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        held = int(rec.get("reserved_tokens") or 0)
        if tokens is None:
            rec["reserved_tokens"] = 0
        else:
            rec["reserved_tokens"] = max(0, held - max(0, int(tokens)))
        rec["updated_at"] = time.time()
        return public_run(rec)


def spend_ok(run_id: Optional[str]) -> tuple[bool, dict[str, Any]]:
    """True unless the allowance phase is capped. Warn and critical do not halt."""
    from agents.lifecycles.spend import SpendPhase, classify_spend_phase

    limits = get_spend_limits()
    info = get_run(run_id) or {
        "tokens_used": 0,
        "max_tokens": limits["max_tokens_per_run"],
        "warn_tokens": limits["warn_tokens"],
    }
    phase = info.get("spend_phase")
    if phase not in {item.value for item in SpendPhase}:
        used = int(info.get("tokens_used") or 0)
        cap = int(info.get("max_tokens") or limits["max_tokens_per_run"])
        warn = int(info.get("warn_tokens") or limits["warn_tokens"])
        phase = classify_spend_phase(used, cap, warn).value
    return phase != SpendPhase.CAPPED.value, info


def is_cancelled(run_id: Optional[str]) -> bool:
    if not run_id:
        return False
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return False
        ev = rec.get("cancel")
        return bool(ev and ev.is_set())


def halt_if_over_budget(run_id: Optional[str]) -> Optional[dict[str, Any]]:
    """When a streaming reply has used the allowance, park a resume and report the cap."""
    if not run_id:
        return None
    ok, info = spend_ok(run_id)
    if ok:
        return None
    stop_reason(run_id)
    return {**info, "capped": True}


def charge_model_call(
    run_id: Optional[str],
    prompt: str,
    reply: str,
    *,
    provider_usage: Any = None,
) -> Optional[str]:
    """Count one model call. Prefer provider usage fields when present (F18)."""
    if not run_id:
        return None
    from agents.models.pricing import extract_provider_usage

    extracted = extract_provider_usage(provider_usage)
    if extracted:
        record_usage(
            run_id,
            extracted["tokens_in"],
            extracted["tokens_out"],
            source="provider",
            cached_tokens=int(extracted.get("cached_tokens") or 0),
        )
    else:
        add_tokens(run_id, estimate_tokens(prompt), estimate_tokens(reply))
    return stop_reason(run_id)


def stop_reason(run_id: Optional[str]) -> Optional[str]:
    """User-facing halt reason, or None if the run may continue."""
    if not run_id:
        return None
    if is_cancelled(run_id):
        return "Stopped by user."
    ok, _info = spend_ok(run_id)
    if not ok:
        _park_budget_once(run_id)
        return "Stopped: token budget exceeded."
    return None


def active_stop_reason() -> Optional[str]:
    """Halt text for the current run. None when this call has no run."""
    try:
        return stop_reason(current_run_id())
    except Exception:
        return None


def _park_budget_once(run_id: str) -> None:
    chat_id = ""
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec or rec.get("budget_parked"):
            return
        rec["budget_parked"] = True
        chat_id = str(rec.get("chat_id") or "")
        task_id = str(rec.get("task_id") or "")
        live = str(rec.get("live_status") or "")
    goal = ""
    if task_id:
        try:
            from agents.tasks import get_task

            task = get_task(task_id) or {}
            goal = str(task.get("goal") or task.get("title") or "").strip()
        except Exception:
            goal = ""
    prompt = "Resume the task that hit the token budget."
    if goal:
        prompt += f"\n\nTask: {goal}"
    if live:
        prompt += f"\nLast status: {live}"
    try:
        from tools.product_asks import park_prompt

        park_prompt(chat_id, prompt, delay_sec=3600, reason="token budget")
    except Exception:
        pass


def cancel_run(run_id: str, reason: str = "user_stop") -> Optional[dict[str, Any]]:
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        if parse_run_status(rec.get("status")) != RunStatus.RUNNING:
            return public_run(rec)
        ev = rec.get("cancel")
        if ev:
            ev.set()
        # Drop unused reservation so cancel does not look like spent budget (F18).
        rec["reserved_tokens"] = 0
        rec["status"] = cancel_run_status(rec.get("status")).value
        rec["stop_reason"] = reason
        rec["updated_at"] = time.time()
        public = public_run(rec)
    # Return a local generation slot held by this run. Does not stop llama-server.
    try:
        from agents.local_models import release_local_generation_for_run

        release_local_generation_for_run(run_id)
    except Exception:
        pass
    return public


def set_live_status(run_id: Optional[str], status: str) -> None:
    if not run_id:
        return
    with _LOCK:
        rec = _RUNS.get(run_id)
        if rec is not None:
            rec["live_status"] = (status or "")[:120]
            rec["updated_at"] = time.time()


_RECENT_COSTS: list[dict[str, Any]] = []


def recent_costs(limit: int = 4) -> list[dict[str, Any]]:
    with _LOCK:
        return list(_RECENT_COSTS[-max(1, limit) :])


_SUCCESS_FINISH = frozenset(
    {
        "complete",
        "completed",
        "done",
        "success",
        "verified",
        "verified-complete",
    }
)


_CODING_TOOL_NAMES = frozenset(
    {
        "swe_loop",
        "swe",
        "python_sandbox",
        "coding_harness",
        "workspace_file_proposal",
    }
)


def _verification_flag(payload: dict) -> tuple[bool, str] | None:
    """Bool `verified` from a completion record. A non-bool is not verified."""
    if "verified" not in payload and "verification" not in payload:
        return None
    reason = payload.get("verification")
    text = "" if reason is None else str(reason)
    flag = payload.get("verified")
    if isinstance(flag, bool):
        return flag, text
    return False, text


def _verification_from_result(result: object) -> tuple[bool, str] | None:
    if isinstance(result, dict):
        return _verification_flag(result)
    if not isinstance(result, str):
        return None
    raw = result.strip()
    if not raw.startswith("{"):
        return None
    try:
        parsed = json.loads(raw)
    except Exception:
        return None
    if isinstance(parsed, dict):
        return _verification_flag(parsed)
    return None


def coding_tool_verification(tool_used: object) -> dict[str, Any] | None:
    """Coding/SWE completion, or None when this result is not one.

    `verified` is read from the tool payload. Prose that says the work passed
    does not count. A coding result with no boolean stays unverified.
    """
    if isinstance(tool_used, list):
        found = None
        for item in tool_used:
            info = coding_tool_verification(item)
            if info is None:
                continue
            if not info["verified"]:
                return info
            found = info
        return found
    if not isinstance(tool_used, dict):
        return None
    name = str(tool_used.get("name") or tool_used.get("tool") or "").strip().lower()
    flag = _verification_flag(tool_used)
    if flag is None and name in _CODING_TOOL_NAMES:
        flag = _verification_from_result(tool_used.get("result"))
    if flag is None and name not in _CODING_TOOL_NAMES:
        return None
    if flag is None:
        return {"verified": False, "verification": ""}
    return {"verified": flag[0], "verification": flag[1]}


def _unverified_run_status(info: dict[str, Any], tool_used: object) -> str:
    """A failed check is an error. A pause stays blocked. Cancel stays cancelled."""
    reason = str(info.get("verification") or "").strip().lower()
    if reason == "cancelled":
        return RunStatus.CANCELLED.value
    waiting = reason == "paused"
    if isinstance(tool_used, dict) and (tool_used.get("ask") or tool_used.get("pending_approval")):
        waiting = True
    if waiting:
        return RunStatus.BLOCKED.value
    return RunStatus.ERROR.value


def coding_finish_status(requested: object, tool_used: object) -> str:
    """Status stored for a success finish.

    A coding or SWE tool that is not verified becomes ``error``, ``blocked``,
    or ``cancelled``. A non-success request, including an approval ``blocked``,
    is left as it is. A tool that is not a coding result is left as it is.
    """
    text = str(requested if requested is not None else "").strip()
    if text.lower() not in _SUCCESS_FINISH:
        return text or RunStatus.COMPLETE.value
    info = coding_tool_verification(tool_used)
    if info is None or info.get("verified"):
        return text or RunStatus.COMPLETE.value
    return _unverified_run_status(info, tool_used)


def status_after_interrupt(requested: object, *, cancelled: bool) -> str:
    """A latched cancel cannot be stored as a successful completion."""
    text = str(requested if requested is not None else "").strip()
    if cancelled and text.lower() in _SUCCESS_FINISH:
        return RunStatus.CANCELLED.value
    return text or RunStatus.COMPLETE.value


def _over_budget_locked(rec: dict) -> bool:
    """True when this run is already past the token cap. Caller holds `_LOCK`."""
    from agents.lifecycles.spend import SpendPhase, classify_spend_phase

    limits = get_spend_limits()
    used = (
        int(rec.get("tokens_in") or 0)
        + int(rec.get("tokens_out") or 0)
        + int(rec.get("reserved_tokens") or 0)
    )
    cap = int(limits["max_tokens_per_run"])
    warn = int(limits["warn_tokens"])
    return classify_spend_phase(used, cap, warn) == SpendPhase.CAPPED


def finish_run(
    run_id: Optional[str],
    status: str = "complete",
    *,
    tool_used: Any = None,
) -> Optional[dict[str, Any]]:
    if not run_id:
        return None
    info = coding_tool_verification(tool_used)
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        ev = rec.get("cancel")
        requested = status_after_interrupt(status, cancelled=bool(ev and ev.is_set()))
        capped = _over_budget_locked(rec)
        if capped and str(requested).strip().lower() in _SUCCESS_FINISH:
            requested = RunStatus.ERROR.value
        elif str(requested).strip().lower() in _SUCCESS_FINISH:
            requested = coding_finish_status(requested, tool_used)
        if info is not None:
            rec["verified"] = bool(info["verified"])
            rec["verification"] = str(info.get("verification") or "")[:200]
        rec["status"] = finish_run_status(rec.get("status"), requested).value
        rec["updated_at"] = time.time()
        _prune_runs_locked()
        pub = public_run(rec)
        publish_cost = int(pub.get("tokens_used") or 0) > 0 and (
            pub.get("status") == RunStatus.COMPLETE.value
            or (capped and pub.get("status") == RunStatus.ERROR.value)
        )
        if publish_cost:
            _RECENT_COSTS.append(
                {
                    "run_id": pub.get("run_id"),
                    "chat_id": pub.get("chat_id") or "",
                    "task_id": rec.get("task_id") or "",
                    "usd": pub.get("usd") or 0,
                    "tokens_used": pub.get("tokens_used") or 0,
                    "finished_at": pub.get("updated_at"),
                }
            )
            del _RECENT_COSTS[:-8]
    if publish_cost and rec.get("task_id"):
        try:
            from agents.tasks import update_task

            update_task(
                str(rec["task_id"]),
                cost_usd=pub.get("usd") or 0,
                tokens_used=int(pub.get("tokens_used") or 0),
            )
        except Exception:
            pass
    return pub


def push_steer(run_id: str, note: str) -> Optional[dict[str, Any]]:
    note = (note or "").strip()[:800]
    if not note:
        return get_run(run_id)
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        rec.setdefault("steer", []).append(note)
        rec["updated_at"] = time.time()
        return public_run(rec)


def pop_steer(run_id: Optional[str]) -> str:
    if not run_id:
        return ""
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return ""
        notes = rec.get("steer") or []
        if not notes:
            return ""
        rec["steer"] = []
        return " ".join(str(n) for n in notes)


def register_child(run_id: Optional[str], *, name: str, agent: str, line: str = "") -> Optional[str]:
    if not run_id:
        return None
    cid = "sub_" + uuid.uuid4().hex[:8]
    shown = " ".join((line or "").split())[:180]
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        rec.setdefault("children", []).append(
            {
                "id": cid,
                "name": name,
                "agent": agent,
                "line": shown,
                "status": ChildRunStatus.RUNNING.value,
                "started_at": time.time(),
            }
        )
        rec["updated_at"] = time.time()
    return cid


def finish_child(
    run_id: Optional[str],
    child_id: Optional[str],
    status: str = "complete",
    *,
    tool_used: Any = None,
) -> Optional[str]:
    """Store one child row. This is the only writer of that row's status.

    A latched cancel turns a success finish into ``cancelled`` before the
    coding check. An approval that is already ``blocked`` stays ``blocked``.
    A coding or SWE success is stored ``complete`` only when ``verified`` is
    true. Returns the stored status, or None when the row is missing.
    """
    if not run_id or not child_id:
        return None
    with _LOCK:
        rec = _RUNS.get(run_id)
        if not rec:
            return None
        ev = rec.get("cancel")
        requested = status_after_interrupt(status, cancelled=bool(ev and ev.is_set()))
        requested = coding_finish_status(requested, tool_used)
        stored = None
        for c in rec.get("children") or []:
            if c.get("id") == child_id:
                stored = finish_child_status(c.get("status"), requested).value
                c["status"] = stored
                c["ended_at"] = time.time()
                break
        rec["updated_at"] = time.time()
        return stored


def record_checkpoint(
    run_id: Optional[str],
    *,
    kind: str,
    summary: str,
    payload: dict[str, Any],
) -> Optional[dict[str, Any]]:
    rid = run_id or current_run_id() or "orphan"
    cid = "cp_" + uuid.uuid4().hex[:10]
    safe_summary = (summary or "")[:300]
    safe_payload = payload if isinstance(payload, dict) else {}
    try:
        from observability.redact import redact_for_checkpoint

        safe_summary, safe_payload = redact_for_checkpoint(kind, safe_summary, safe_payload)
    except Exception:
        # Fail closed on the summary line only; keep payload for undo if redact breaks.
        safe_summary = (summary or "")[:300]
        safe_payload = payload if isinstance(payload, dict) else {}
    rec = {
        "id": cid,
        "run_id": rid,
        "kind": kind,
        "summary": safe_summary[:300],
        "created_at": time.time(),
        "payload": safe_payload,
    }
    path = _checkpoints_dir(rid) / f"{cid}.json"
    try:
        from observability.secure_persist import (
            KIND_CHECKPOINT,
            checkpoints_encrypted,
            wrap_record,
        )

        disk = wrap_record(
            KIND_CHECKPOINT,
            rec,
            encrypt=checkpoints_encrypted(),
        )
        path.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        return None
    _CP_WRITES[path.parent.name] = _CP_WRITES.get(path.parent.name, 0) + 1
    if len(_CP_WRITES) > 200:
        _CP_WRITES.pop(next(iter(_CP_WRITES)))
    public = {k: rec[k] for k in ("id", "run_id", "kind", "summary", "created_at")}
    with _LOCK:
        live = _RUNS.get(rid)
        if live:
            live.setdefault("checkpoints", []).append(public)
            live["checkpoints"] = live["checkpoints"][-24:]
    return public


def _checkpoint_folders(root: Path, run_id: Optional[str]) -> list[Path]:
    from tools.workspace_io import linked_dir

    if run_id:
        folder = root / "".join(c if c.isalnum() or c in "-_" else "_" for c in run_id)
        if not folder.is_dir() or linked_dir(str(folder)):
            return []
        return [folder]
    try:
        found = []
        for path in root.iterdir():
            if path.is_dir() and not linked_dir(str(path)):
                found.append(path)
        return found
    except OSError:
        return []


def _checkpoint_stamp(folders: list[Path]) -> tuple:
    """One row per run directory. A new file usually changes the directory time.

    Two checkpoints saved in the same instant may not, so the in-process write
    count is part of the stamp too. The idle poll does not list the files.
    """
    rows = []
    for folder in folders:
        try:
            modified = folder.stat().st_mtime_ns
        except OSError:
            continue
        rows.append((folder.name, int(modified), int(_CP_WRITES.get(folder.name, 0))))
    rows.sort()
    return tuple(rows)


_CP_HEAD = 8_192


def _checkpoint_header(path: Path, size: int) -> dict[str, Any] | None:
    """Public checkpoint fields. A large payload is not loaded for the list."""
    keys = ("id", "run_id", "kind", "summary", "created_at")
    try:
        if size <= _CP_HEAD:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            try:
                from observability.secure_persist import is_sealed_envelope

                if is_sealed_envelope(data):
                    return {
                        "id": data.get("id"),
                        "run_id": data.get("run_id"),
                        "kind": data.get("record_kind") or data.get("kind"),
                        "summary": data.get("summary"),
                        "created_at": data.get("created_at"),
                    }
            except Exception:
                pass
            return {key: data.get(key) for key in keys}
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_CP_HEAD)
    except (OSError, json.JSONDecodeError):
        return None
    try:
        # Sealed envelopes keep public fields at the top; prefer them when present.
        if '"prometheus_sealed"' in text[:200]:
            out_sealed: dict[str, Any] = {}
            for name in ("id", "run_id", "summary"):
                match = re.search(rf'"{name}"\s*:\s*"((?:\\.|[^"\\])*)"', text)
                if not match:
                    return None
                try:
                    out_sealed[name] = json.loads(f'"{match.group(1)}"')
                except json.JSONDecodeError:
                    return None
            kind_match = re.search(r'"record_kind"\s*:\s*"((?:\\.|[^"\\])*)"', text)
            if not kind_match:
                return None
            try:
                out_sealed["kind"] = json.loads(f'"{kind_match.group(1)}"')
            except json.JSONDecodeError:
                return None
            created = re.search(
                r'"created_at"\s*:\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)', text
            )
            if not created:
                return None
            out_sealed["created_at"] = float(created.group(1))
            return out_sealed
    except Exception:
        pass
    out: dict[str, Any] = {}
    for name in ("id", "run_id", "kind", "summary"):
        match = re.search(rf'"{name}"\s*:\s*"((?:\\.|[^"\\])*)"', text)
        if not match:
            return None
        try:
            out[name] = json.loads(f'"{match.group(1)}"')
        except json.JSONDecodeError:
            return None
    created = re.search(r'"created_at"\s*:\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)', text)
    if not created:
        return None
    out["created_at"] = float(created.group(1))
    return out


def list_checkpoints(run_id: Optional[str] = None, limit: int = 30) -> list[dict[str, Any]]:
    """Public checkpoint rows. Payloads stay on disk until a restore reads one file.

    An idle refresh only stats the run directories. The JSON is opened when a
    directory's time or file count changes.
    """
    global _CP_LIST_CACHE
    root = Path(chats_dir()) / "checkpoints"
    if not root.is_dir():
        return []
    cap = max(1, min(80, int(limit)))
    folders = _checkpoint_folders(root, run_id)
    stamp = _checkpoint_stamp(folders)
    key = (str(root), run_id or "", cap, stamp)
    with _CP_CACHE_LOCK:
        if _CP_LIST_CACHE is not None and _CP_LIST_CACHE[0] == key:
            return [dict(row) for row in _CP_LIST_CACHE[1]]
    stamped: list[tuple[int, Path]] = []
    for folder in folders:
        for path in folder.glob("cp_*.json"):
            try:
                st = path.stat()
            except OSError:
                continue
            stamped.append((st.st_mtime_ns, st.st_size, path))
    stamped.sort(key=lambda item: item[0], reverse=True)
    out: list[dict[str, Any]] = []
    for _mtime, size, path in stamped[:cap]:
        header = _checkpoint_header(path, size)
        if header is not None:
            out.append(header)
    with _CP_CACHE_LOCK:
        _CP_LIST_CACHE = (key, [dict(row) for row in out])
    return [dict(row) for row in out]


def restore_checkpoint(checkpoint_id: str) -> dict[str, Any]:
    cid = (checkpoint_id or "").strip()
    if not cid or not cid.replace("_", "").replace("-", "").isalnum() or ".." in cid:
        return {"ok": False, "error": "invalid checkpoint id"}
    root = Path(chats_dir()) / "checkpoints"
    path = None
    if root.is_dir():
        for d in root.iterdir():
            if not d.is_dir():
                continue
            candidate = (d / f"{cid}.json").resolve()
            try:
                candidate.relative_to(root.resolve())
            except ValueError:
                continue
            if candidate.is_file():
                path = candidate
                break
    if path is None or not path.exists():
        return {"ok": False, "error": "unknown checkpoint"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    try:
        from observability.secure_persist import is_sealed_envelope, unwrap_record

        if is_sealed_envelope(data):
            opened = unwrap_record(data)
            if not isinstance(opened, dict):
                return {"ok": False, "error": "sealed checkpoint unreadable"}
            data = opened
    except Exception as e:
        return {"ok": False, "error": f"sealed checkpoint: {e}"}
    payload = data.get("payload") or {}
    kind = data.get("kind")
    if kind == "workspace_write":
        if payload.get("skipped"):
            return {"ok": False, "error": "That file was too large to snapshot.", "id": cid, "kind": kind}
        rel = payload.get("path") or ""
        before = payload.get("before")
        if rel is None or before is None:
            return {"ok": False, "error": "checkpoint has no file snapshot"}
        from agents.execution_policy import deny_if_blocked
        from tools.workspace_io import write_file_raw

        blocked = deny_if_blocked("workspace_write")
        if blocked:
            return {**blocked, "id": cid, "kind": kind}
        try:
            written = write_file_raw(rel, before)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        if isinstance(written, dict) and not written.get("ok") and "append-only" in str(written.get("error") or ""):
            return {"ok": True, "restored": "", "skipped": rel, "kind": kind, "id": cid}
        return {"ok": True, "restored": rel, "kind": kind, "id": cid}
    if kind == "overlay_turn":
        from agents.execution_policy import deny_if_blocked
        from tools.workspace_io import resolve_under_root, write_file_raw

        blocked = deny_if_blocked("workspace_write")
        if blocked:
            return {**blocked, "id": cid, "kind": kind}
        files = payload if isinstance(payload, dict) else {}
        restored: list[str] = []
        for rel, rec in files.items():
            if not isinstance(rec, dict):
                continue
            if rec.get("skipped"):
                continue
            try:
                target = resolve_under_root(str(rel))
            except (OSError, ValueError):
                continue
            from tools.product_asks import decisions_rewrite_reason, resolved_decisions_reason

            if decisions_rewrite_reason(str(rel)):
                continue
            root = None
            try:
                from config import get_workspace_root

                raw_root = get_workspace_root()
                if raw_root:
                    root = Path(raw_root)
            except Exception:
                root = None
            if resolved_decisions_reason(str(rel), target, root):
                continue
            before = rec.get("before")
            try:
                if rec.get("binary"):
                    import base64

                    raw_b64 = rec.get("before_b64")
                    if raw_b64:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(base64.b64decode(raw_b64))
                        restored.append(str(rel))
                    elif before in ("", None) and target.is_file():
                        target.unlink()
                        restored.append(str(rel))
                    continue
                if rec.get("deleted"):
                    if before is None:
                        continue
                    write_file_raw(str(rel), str(before))
                    restored.append(str(rel))
                elif before == "" and rec.get("after") is not None:
                    if target.is_file():
                        target.unlink()
                        restored.append(str(rel))
                elif before is not None:
                    write_file_raw(str(rel), str(before))
                    restored.append(str(rel))
            except Exception as e:
                return {"ok": False, "error": str(e), "restored": restored, "kind": kind, "id": cid}
        return {"ok": True, "restored": restored, "kind": kind, "id": cid}
    if kind == "shell_files":
        from agents.execution_policy import deny_if_blocked
        from tools.shell_side_effects import restore_shell_files_payload

        blocked = deny_if_blocked("workspace_write")
        if blocked:
            return {**blocked, "id": cid, "kind": kind}
        out = restore_shell_files_payload(payload if isinstance(payload, dict) else {})
        return {
            "ok": bool(out.get("ok")),
            "restored": out.get("restored") or [],
            "error": out.get("error"),
            "kind": kind,
            "id": cid,
            "summary": data.get("summary"),
        }
    if kind == "shell_irreversible":
        return {
            "ok": False,
            "error": "That shell command was recorded but is not reversible.",
            "kind": kind,
            "summary": data.get("summary"),
            "skipped": list((payload or {}).get("skipped") or [])[:12],
            "id": cid,
        }
    return {
        "ok": False,
        "error": f"Cannot automatically undo {kind}. The command was recorded only.",
        "kind": kind,
        "summary": data.get("summary"),
    }


def _checkpoint_records_since(since_ts: float) -> list[dict[str, Any]]:
    root = Path(chats_dir()) / "checkpoints"
    if not root.is_dir():
        return []
    from tools.workspace_io import linked_dir

    out: list[dict[str, Any]] = []
    cutoff = float(since_ts or 0)
    paths: list[Path] = []
    try:
        children = list(root.iterdir())
    except OSError:
        children = []
    for child in children:
        try:
            if not child.is_dir() or linked_dir(str(child)):
                continue
        except OSError:
            continue
        try:
            paths.extend(path for path in child.glob("*.json") if path.is_file())
        except OSError:
            continue
    for path in paths:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > _CP_HEAD:
            header = _checkpoint_header(path, size)
            if header is None:
                continue
            if float(header.get("created_at") or 0) + 0.001 < cutoff:
                continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if float(data.get("created_at") or 0) + 0.001 < cutoff:
            continue
        out.append(data)
    out.sort(key=lambda rec: float(rec.get("created_at") or 0))
    return out


def undo_files_since(since_ts: float, *, apply: bool = False) -> dict[str, Any]:
    """Earliest before-image of each file touched at or after since_ts.

    Files that are not in those checkpoints are left alone. Reversible shell
    file snapshots (`shell_files`) are restored with the same path rules.
    Irreversible shell commands are listed under skipped and not reverted.
    """
    # rel -> (created_at, before, delete_created_file)
    earliest: dict[str, tuple[float, Any, bool]] = {}
    skipped: list[str] = []
    for rec in _checkpoint_records_since(since_ts):
        kind = str(rec.get("kind") or "")
        created = float(rec.get("created_at") or 0)
        payload = rec.get("payload") or {}
        if kind == "workspace_write" and isinstance(payload, dict):
            rel = str(payload.get("path") or "")
            if payload.get("skipped"):
                if rel:
                    skipped.append(rel[:160])
                continue
            if rel and rel not in earliest:
                earliest[rel] = (created, payload.get("before"), False)
        elif kind == "overlay_turn" and isinstance(payload, dict):
            for rel, item in payload.items():
                if not isinstance(item, dict) or str(rel) in earliest:
                    continue
                earliest[str(rel)] = (created, item.get("before"), bool(item.get("deleted")))
        elif kind == "shell_files" and isinstance(payload, dict):
            files = payload.get("files") if isinstance(payload.get("files"), dict) else {}
            for note in payload.get("skipped") or []:
                text = str(note or "").strip()
                if text:
                    skipped.append(text[:160])
            for rel, item in files.items():
                if not isinstance(item, dict) or str(rel) in earliest:
                    continue
                existed = bool(item.get("existed", True))
                # existed False means the shell created the file — undo deletes it.
                earliest[str(rel)] = (created, item.get("before"), not existed)
        elif kind == "shell_irreversible":
            summary = str(rec.get("summary") or "shell (not undoable)")
            skipped.append(summary[:160])
            for note in (payload.get("skipped") or []) if isinstance(payload, dict) else []:
                text = str(note or "").strip()
                if text:
                    skipped.append(text[:160])
        else:
            summary = str(rec.get("summary") or kind or "checkpoint")
            skipped.append(summary[:160])
    files = sorted(earliest)
    if not apply:
        return {"ok": True, "files": files, "skipped": skipped, "applied": False}
    if files:
        from agents.execution_policy import deny_if_blocked

        blocked = deny_if_blocked("workspace_write")
        if blocked:
            return {**blocked, "files": files, "skipped": skipped, "applied": False}
    from tools.product_asks import decisions_rewrite_reason, resolved_decisions_reason
    from tools.workspace_io import resolve_under_root, write_file_raw

    restored: list[str] = []
    decision_root = None
    try:
        from config import get_workspace_root

        raw_root = get_workspace_root()
        if raw_root:
            decision_root = Path(raw_root)
    except Exception:
        decision_root = None
    for rel in files:
        _created, before, delete_created = earliest[rel]
        try:
            if decisions_rewrite_reason(rel):
                skipped.append(rel[:160])
                continue
            target = resolve_under_root(rel)
            if resolved_decisions_reason(rel, target, decision_root):
                skipped.append(rel[:160])
                continue
            if delete_created:
                if target.is_file():
                    target.unlink()
                restored.append(rel)
                continue
            if before is None:
                continue
            if before == "":
                if target.is_file():
                    target.unlink()
                restored.append(rel)
            else:
                write_file_raw(rel, str(before))
                restored.append(rel)
        except Exception as e:
            return {"ok": False, "error": str(e), "files": files, "restored": restored, "skipped": skipped}
    return {"ok": True, "files": files, "restored": restored, "skipped": skipped, "applied": True}
