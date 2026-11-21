"""Shared turn admission — F08 transport order + F22 execution-pin freeze.

Streaming, non-streaming, schedule fires, and peer-delegation must share one
order and one write-gate entry. TaskSpec/SQLite admission outbox foundations
live in ``agents.admission_task_spec`` + ``runtime.admission_store`` (PR-08);
this module freezes the semantic order, policy lookup, and per-run pin.

S1 launch-slice transport enrollment:
``stream`` / ``non_stream`` use ``admit_turn_preamble``; ``schedule_wake``,
``peer_ask``, and ``custom_agent_routine`` use ``enroll_internal_transport``.
Both paths share ``admit_write_kind`` and ``start_admitted_run``. Enrolled
internal wakes best-effort persist a durable TaskSpec + outbox row.
Interactive durable ``admit_task_spec`` is opt-in
(``PROMETHEUS_ADMIT_TASK_SPEC`` / settings ``admit_task_spec``, default **off**).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from agents.run_control import (
    capture_execution_pin,
    finish_run,
    start_run,
)

Transport = Literal[
    "stream",
    "non_stream",
    "multipart",
    "internal",
    "schedule_wake",
    "peer_ask",
    "custom_agent_routine",
]
Trigger = Literal["interactive", "scheduled", "delegated", "system"]

# Fixed order for every interactive transport (stream and non-stream).
# Schedule detection before peer/scope so a clocked "ask Ada to … in 30m" defers.
ADMISSION_ORDER = ("schedule", "preamble", "supervisor")

# Interactive + internal adapters that must share write-gate / pin freeze (S1).
ENROLLED_TRANSPORTS = frozenset(
    {
        "stream",
        "non_stream",
        "multipart",
        "schedule_wake",
        "peer_ask",
        "custom_agent_routine",
    }
)

# Clock / peer / routine adapters — skip interactive schedule+preamble re-entry.
INTERNAL_TRANSPORTS = frozenset(
    {"schedule_wake", "peer_ask", "custom_agent_routine"}
)

_UNATTENDED_INTERNAL = frozenset({"schedule_wake", "custom_agent_routine"})


@dataclass
class AdmissionResult:
    """Outcome of the shared pre-supervisor admission steps."""

    action: Literal["continue", "scheduled", "dialogue", "denied"] = "continue"
    reply: str = ""
    deferred: Optional[dict[str, Any]] = None
    route: str = ""
    transport: str = "non_stream"
    trigger: str = "interactive"
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class EnrolledTurn:
    """Admitted internal transport: pin frozen, run started, write-gate shared."""

    transport: str
    trigger: str
    action: Literal["continue", "denied"] = "continue"
    reply: str = ""
    run: dict[str, Any] = field(default_factory=dict)
    pin: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    orchestrator_fire: bool = True
    unattended: bool = False

    @property
    def run_id(self) -> str:
        return str((self.run or {}).get("run_id") or "")

    def apply_to_state(self, state: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Stamp graph state so schedule re-parse stays skipped and run is bound."""
        out = dict(state or {})
        out["orchestrator_fire"] = bool(self.orchestrator_fire)
        out["admission_transport"] = self.transport
        out["admission_trigger"] = self.trigger
        if self.run_id:
            out["run_id"] = self.run_id
        return out

    def finish(self, status: str = "complete") -> None:
        if self.run_id:
            try:
                finish_run(self.run_id, status=status)
            except Exception:
                pass


def trigger_for(
    *,
    orchestrator_fire: bool = False,
    scheduled_routine: bool = False,
    delegated: bool = False,
) -> Trigger:
    if orchestrator_fire or scheduled_routine:
        return "scheduled"
    if delegated:
        return "delegated"
    return "interactive"


def freeze_execution_pin(
    *,
    unattended: bool = False,
    trigger: str = "",
    run_mode: Optional[str] = None,
    provider: Optional[str] = None,
    model_id: Optional[str] = None,
    autonomy: Optional[str] = None,
) -> dict[str, Any]:
    """Snapshot the execution pin at admission time (F22)."""
    return capture_execution_pin(
        unattended=unattended,
        trigger=trigger or ("scheduled" if unattended else "interactive"),
        run_mode=run_mode,
        provider=provider,
        model_id=model_id,
        autonomy=autonomy,
    )


def start_admitted_run(
    *,
    chat_id: str = "",
    task_id: str = "",
    run_id: Optional[str] = None,
    unattended: bool = False,
    trigger: str = "",
    pin: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Admit a run with a frozen pin. Schedules pass ``unattended=True``."""
    frozen = pin if isinstance(pin, dict) else freeze_execution_pin(
        unattended=unattended,
        trigger=trigger,
    )
    return start_run(
        chat_id=chat_id,
        task_id=task_id,
        run_id=run_id,
        pin=frozen,
        unattended=unattended,
        trigger=trigger,
    )


def admit_write_kind(kind: str) -> Optional[dict[str, Any]]:
    """Same deny entry for interactive and scheduled transports (F08).

    Callers that fire a schedule must enter ``unattended_scope`` first so the
    clock cannot inherit interactive Agent write power.
    """
    from agents.execution_policy import deny_if_blocked

    return deny_if_blocked(kind)


def shared_deny_rules(kind: str, *, unattended: bool) -> Optional[dict[str, Any]]:
    """Test/helper: evaluate a write kind under an explicit attended mode."""
    from agents.execution_policy import unattended_scope

    with unattended_scope(unattended):
        return admit_write_kind(kind)


def admit_turn_preamble(
    *,
    message: str,
    chat_id: str = "",
    custom_profile: Optional[dict] = None,
    api_key: str = "",
    provider: str = "openai",
    transport: Transport = "non_stream",
    coding_mode: bool = False,
    custom_agent_tools: Optional[list] = None,
    google_session_id: str = "",
    orchestrator_fire: bool = False,
    resume_task_id: str = "",
    has_attachments: bool = False,
    scope_open: Optional[bool] = None,
) -> AdmissionResult:
    """Run schedule detection then custom-agent preamble in a fixed order.

    Transport is recorded only; it must not reorder schedule vs peer-delegation.
    ``orchestrator_fire`` skips schedule parsing (the clock already woke).
    """
    trigger = trigger_for(orchestrator_fire=orchestrator_fire)
    result = AdmissionResult(transport=transport, trigger=trigger)
    text = (message or "").strip()
    if not text and not has_attachments:
        return result

    open_scope = scope_open
    if open_scope is None:
        open_scope = bool(custom_profile) and not custom_profile.get("scope_ready", True)

    # 1) Schedule — unless this is already a fire, a resume, or scope Q&A.
    if (
        not orchestrator_fire
        and not open_scope
        and not has_attachments
        and not (resume_task_id or "").strip()
    ):
        from agents.orchestrator_schedule import schedule_from_turn

        try:
            deferred = schedule_from_turn(
                {
                    "message": text,
                    "chat_id": chat_id or "",
                    "coding_mode": bool(coding_mode),
                    "custom_agent_id": (custom_profile or {}).get("id") or "",
                    "custom_agent_tools": list(
                        custom_agent_tools
                        if custom_agent_tools is not None
                        else ((custom_profile or {}).get("tools") or [])
                    ),
                    "google_session_id": google_session_id or "",
                }
            )
        except Exception:
            deferred = None
        if deferred:
            result.action = "scheduled"
            result.deferred = deferred
            result.reply = deferred.get("reply") or "Scheduled."
            result.route = "scheduled"
            result.meta["schedule_id"] = deferred.get("id")
            return result

    # 2) Custom-agent scope questions or peer delegation.
    if custom_profile:
        from custom_agents.dialogue import agent_preamble

        early = agent_preamble(
            custom_profile, text, api_key=api_key, provider=provider
        )
        if early:
            result.action = "dialogue"
            result.reply = early
            result.route = "agent_dialogue"
            result.trigger = "delegated" if "reports:" in early else trigger
            return result

    _maybe_persist_interactive_admit(
        result,
        message=text,
        chat_id=chat_id or "",
        transport=str(transport or "non_stream"),
        resume_task_id=(resume_task_id or "").strip(),
        custom_profile=custom_profile,
    )
    return result


def _maybe_persist_interactive_admit(
    result: AdmissionResult,
    *,
    message: str,
    chat_id: str,
    transport: str,
    resume_task_id: str = "",
    custom_profile: Optional[dict] = None,
) -> None:
    """Opt-in durable TaskSpec for continue-path interactive turns (default off)."""
    if result.action != "continue":
        return
    try:
        from config import admit_task_spec_enabled

        if not admit_task_spec_enabled():
            return
    except Exception:
        return
    try:
        from agents.admission_task_spec import persist_interactive_admission

        profile_id = ""
        if isinstance(custom_profile, dict):
            profile_id = str(custom_profile.get("id") or "")
        admitted = persist_interactive_admission(
            transport=transport,
            trigger=result.trigger or "interactive",
            message=message,
            chat_id=chat_id,
            profile_id=profile_id,
            resume_task_id=resume_task_id,
        )
        if admitted is not None:
            result.meta["durable_task_id"] = admitted.task_id
            result.meta["durable_deduped"] = bool(admitted.deduped)
            result.meta["durable_outbox_id"] = admitted.outbox_id
    except Exception:
        return


def enrollment_write_gate(kind: str, *, transport: str) -> Optional[dict[str, Any]]:
    """Same ``admit_write_kind`` for every enrolled transport (F08 / S1).

    Schedule wake and custom-agent routine evaluate under the unattended ceiling;
    interactive and peer_ask stay attended.
    """
    name = (transport or "").strip()
    if name not in ENROLLED_TRANSPORTS:
        raise ValueError(f"unenrolled transport: {name!r}")
    return shared_deny_rules(kind, unattended=name in _UNATTENDED_INTERNAL)


def enroll_internal_transport(
    *,
    transport: str,
    message: str = "",
    chat_id: str = "",
    task_id: str = "",
    run_id: Optional[str] = None,
    custom_profile: Optional[dict] = None,
) -> EnrolledTurn:
    """Admit schedule wake / peer ask / custom-agent routine into shared admission.

    Does **not** re-run interactive schedule detection or peer preamble (those
    already happened, or the clock woke). Records transport + trigger, freezes
    the F22 pin, starts a run, and stamps ``orchestrator_fire`` so the graph
    skips schedule re-parse. Write effects still call ``admit_write_kind``.
    """
    name = (transport or "").strip()
    if name not in INTERNAL_TRANSPORTS:
        raise ValueError(
            f"internal enrollment expects one of {sorted(INTERNAL_TRANSPORTS)}, got {name!r}"
        )

    unattended = name in _UNATTENDED_INTERNAL
    delegated = name == "peer_ask"
    trigger = trigger_for(
        orchestrator_fire=name == "schedule_wake",
        scheduled_routine=name == "custom_agent_routine",
        delegated=delegated,
    )
    pin = freeze_execution_pin(unattended=unattended, trigger=trigger)
    run = start_admitted_run(
        chat_id=chat_id or "",
        task_id=task_id or "",
        run_id=run_id,
        unattended=unattended,
        trigger=trigger,
        pin=pin,
    )
    profile_id = ""
    if isinstance(custom_profile, dict):
        profile_id = str(custom_profile.get("id") or "")
    run_dict = run if isinstance(run, dict) else {}
    durable_meta: dict[str, Any] = {}
    try:
        from agents.admission_task_spec import persist_enrolled_admission

        admitted = persist_enrolled_admission(
            transport=name,
            trigger=trigger,
            message=message or "",
            chat_id=chat_id or "",
            task_id=task_id or "",
            run_id=str(run_dict.get("run_id") or run_id or ""),
            profile_id=profile_id,
        )
        if admitted is not None:
            durable_meta = {
                "durable_task_id": admitted.task_id,
                "durable_deduped": bool(admitted.deduped),
                "durable_outbox_id": admitted.outbox_id,
            }
    except Exception:
        durable_meta = {}
    meta = {
        "enrolled": True,
        "admission_order": list(ADMISSION_ORDER),
        "write_gate": "admit_write_kind",
        "profile_id": profile_id,
        "message_preview": (message or "").strip()[:80],
    }
    meta.update(durable_meta)
    return EnrolledTurn(
        transport=name,
        trigger=trigger,
        run=run_dict,
        pin=pin,
        orchestrator_fire=True,
        unattended=unattended,
        meta=meta,
    )


def finish_enrolled_turn(enrolled: Optional[EnrolledTurn], status: str = "complete") -> None:
    """Best-effort run teardown for an enrolled internal transport."""
    if enrolled is None:
        return
    enrolled.finish(status=status)
