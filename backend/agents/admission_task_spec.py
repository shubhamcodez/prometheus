"""Admission TaskSpec + durable persist helpers (S1 / PR-08 foundations).

Builds the Master Spec §3.2-shaped TaskSpec used by the SQLite admission
outbox. Distinct from ``coding_v2.contracts.TaskSpec`` (coding-only) and
``agents.task_spec.build_task_spec`` (prompt success criteria).

Interactive stream/non_stream durable admit is opt-in via
``PROMETHEUS_ADMIT_TASK_SPEC`` / settings ``admit_task_spec`` (default **off**).
Enrollment wakes still best-effort persist. Does **not** claim S1 Go;
leap/Actions and JSON-off cutover remain open.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

from runtime.admission_store import (
    AdmissionStore,
    AdmitResult,
    TASK_ADMITTED,
    close_all_for_tests,
    open_store,
)

AdmissionSource = Literal[
    "chat",
    "ide",
    "voice_handoff",
    "schedule",
    "webhook",
    "ci",
    "manual",
    "delegated",
    "a2a",
    "remote",
    "system",
]

SOURCE_BY_TRANSPORT = {
    "stream": "chat",
    "non_stream": "chat",
    "multipart": "chat",
    "schedule_wake": "schedule",
    "custom_agent_routine": "schedule",
    "peer_ask": "delegated",
    "internal": "system",
}


@dataclass
class TaskBudget:
    max_steps: int = 20
    max_specialists: int = 5
    max_replans: int = 2
    max_cost_tokens: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "max_steps": int(self.max_steps),
            "max_specialists": int(self.max_specialists),
            "max_replans": int(self.max_replans),
            "max_cost_tokens": int(self.max_cost_tokens),
        }


@dataclass
class AdmissionTaskSpec:
    """Immutable admission snapshot (Master Spec §3.2 subset)."""

    task_id: str
    version: int
    principal_id: str
    source: str
    profile_id: Optional[str]
    profile_revision: Optional[str]
    conversation_id: Optional[str]
    objective: str
    acceptance_criteria: list[str]
    policy_snapshot_id: str
    context_refs: list[str]
    model_manifest_id: str
    prompt_bundle_hash: str
    workspace_refs: list[str]
    budget: dict[str, int]
    idempotency_key: str
    created_at: str
    transport: str = ""
    trigger: str = ""
    status: str = TASK_ADMITTED

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_admission_task_spec(
    *,
    objective: str,
    source: str = "chat",
    principal_id: str = "local",
    conversation_id: str = "",
    profile_id: str = "",
    profile_revision: str = "",
    transport: str = "",
    trigger: str = "",
    acceptance_criteria: Optional[list[str]] = None,
    policy_snapshot_id: str = "",
    context_refs: Optional[list[str]] = None,
    model_manifest_id: str = "",
    prompt_bundle_hash: str = "",
    workspace_refs: Optional[list[str]] = None,
    budget: Optional[dict[str, Any]] = None,
    idempotency_key: str = "",
    task_id: str = "",
) -> AdmissionTaskSpec:
    """Assemble a durable TaskSpec. Does not authorize effects by itself."""
    goal = (objective or "").strip() or "Respond to the user"
    src = (source or "").strip() or SOURCE_BY_TRANSPORT.get((transport or "").strip(), "system")
    if src not in {
        "chat",
        "ide",
        "voice_handoff",
        "schedule",
        "webhook",
        "ci",
        "manual",
        "delegated",
        "a2a",
        "remote",
        "system",
    }:
        src = "system"
    tid = (task_id or "").strip() or ("tsk_" + uuid.uuid4().hex[:16])
    criteria = [str(c).strip() for c in (acceptance_criteria or []) if str(c).strip()]
    if not criteria:
        criteria = ["User request answered or a clear blocker is reported"]
    bud = TaskBudget()
    if isinstance(budget, dict):
        for key in ("max_steps", "max_specialists", "max_replans", "max_cost_tokens"):
            if budget.get(key) is not None:
                setattr(bud, key, int(budget[key]))
    key = (idempotency_key or "").strip() or _default_idempotency_key(
        source=src,
        conversation_id=conversation_id,
        objective=goal,
        transport=transport,
        profile_id=profile_id,
    )
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return AdmissionTaskSpec(
        task_id=tid,
        version=1,
        principal_id=(principal_id or "local").strip() or "local",
        source=src,
        profile_id=(profile_id or "").strip() or None,
        profile_revision=(profile_revision or "").strip() or None,
        conversation_id=(conversation_id or "").strip() or None,
        objective=goal[:2000],
        acceptance_criteria=criteria[:20],
        policy_snapshot_id=(policy_snapshot_id or "policy:default").strip(),
        context_refs=list(context_refs or [])[:40],
        model_manifest_id=(model_manifest_id or "").strip(),
        prompt_bundle_hash=(prompt_bundle_hash or "").strip(),
        workspace_refs=list(workspace_refs or [])[:40],
        budget=bud.as_dict(),
        idempotency_key=key,
        created_at=created,
        transport=(transport or "").strip(),
        trigger=(trigger or "").strip(),
        status=TASK_ADMITTED,
    )


def admit_task_spec(
    spec: AdmissionTaskSpec | dict[str, Any],
    *,
    store: Optional[AdmissionStore] = None,
    path: Optional[Path] = None,
    destination: str = "task.admitted",
    enqueue_outbox: bool = True,
) -> AdmitResult:
    """Persist TaskSpec into the SQLite admission store (idempotent)."""
    payload = spec.as_dict() if isinstance(spec, AdmissionTaskSpec) else dict(spec or {})
    db = store or open_store(path)
    return db.admit(payload, destination=destination, enqueue_outbox=enqueue_outbox)


def persist_enrolled_admission(
    *,
    transport: str,
    trigger: str,
    message: str = "",
    chat_id: str = "",
    task_id: str = "",
    run_id: str = "",
    profile_id: str = "",
    path: Optional[Path] = None,
) -> Optional[AdmitResult]:
    """Best-effort durable admit for an enrolled internal transport.

    Returns ``None`` when there is nothing meaningful to persist. Failures are
    swallowed so a store outage cannot break schedule/peer wakes.
    """
    text = (message or "").strip()
    if not text and not (task_id or "").strip() and not (run_id or "").strip():
        return None
    try:
        src = SOURCE_BY_TRANSPORT.get((transport or "").strip(), "system")
        key_seed = "|".join(
            [
                (transport or "").strip(),
                (chat_id or "").strip(),
                (task_id or "").strip() or (run_id or "").strip(),
                text[:120],
            ]
        )
        idem = "enroll:" + hashlib.sha256(key_seed.encode("utf-8")).hexdigest()[:24]
        spec = build_admission_task_spec(
            objective=text or f"Enrolled {transport}",
            source=src,
            conversation_id=chat_id,
            profile_id=profile_id,
            transport=transport,
            trigger=trigger,
            task_id=task_id,
            idempotency_key=idem,
            context_refs=[f"run:{run_id}"] if run_id else [],
        )
        return admit_task_spec(spec, path=path)
    except Exception:
        return None


def persist_interactive_admission(
    *,
    transport: str,
    trigger: str = "interactive",
    message: str = "",
    chat_id: str = "",
    profile_id: str = "",
    resume_task_id: str = "",
    path: Optional[Path] = None,
) -> Optional[AdmitResult]:
    """Best-effort durable admit for an interactive stream/non_stream turn.

    Callers must gate on ``admit_task_spec_enabled()`` (default off). Failures
    are swallowed so a store outage cannot break chat admission.
    """
    text = (message or "").strip()
    if not text:
        return None
    try:
        name = (transport or "").strip() or "non_stream"
        src = SOURCE_BY_TRANSPORT.get(name, "chat")
        key_seed = "|".join(
            [
                name,
                (chat_id or "").strip(),
                (resume_task_id or "").strip(),
                text[:160],
            ]
        )
        idem = "interactive:" + hashlib.sha256(key_seed.encode("utf-8")).hexdigest()[:24]
        spec = build_admission_task_spec(
            objective=text,
            source=src,
            conversation_id=chat_id,
            profile_id=profile_id,
            transport=name,
            trigger=(trigger or "interactive").strip() or "interactive",
            task_id=resume_task_id,
            idempotency_key=idem,
        )
        return admit_task_spec(spec, path=path)
    except Exception:
        return None


def clear_admission_stores_for_tests() -> None:
    close_all_for_tests()


def _default_idempotency_key(
    *,
    source: str,
    conversation_id: str,
    objective: str,
    transport: str,
    profile_id: str,
) -> str:
    seed = "|".join(
        [
            source,
            (conversation_id or "").strip(),
            (transport or "").strip(),
            (profile_id or "").strip(),
            (objective or "").strip()[:160],
            f"{time.time_ns()}",
        ]
    )
    return "admit:" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
