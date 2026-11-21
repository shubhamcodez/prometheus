"""Code-backed trigger catalog with policy fields filled (F26).

YAML under docs/release is inventory evidence; this module is the runtime
source of truth for misfire / idempotency / quiet-hours / approval ceilings.
Every wake family has a coverage row — including candidates that are not yet
wired to a live module.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Optional

REQUIRED_POLICY_FIELDS = (
    "idempotency_key",
    "recurrence",
    "timezone",
    "misfire_policy",
    "quiet_hours",
    "retry_policy",
    "approval_policy",
    "cancellation",
    "max_concurrency",
    "rate_limit",
    "capability_ceiling",
    "consent_retention",
    "failure_retention",
)


@dataclass(frozen=True)
class TriggerRecord:
    id: str
    kind: str
    unattended: bool
    trust_ceiling: str
    source: str
    source_path: str
    notes: str
    idempotency_key: str
    recurrence: str
    timezone: str
    misfire_policy: str
    quiet_hours: str
    retry_policy: str
    approval_policy: str
    cancellation: str
    max_concurrency: int = 1
    rate_limit: str = "none"
    capability_ceiling: str = "unattended_read_tools"
    consent_retention: str = "profile_revision"
    failure_retention: str = "bounded_runs"
    high_impact: bool = False
    max_catch_up: int = 3
    policy_tests: tuple[str, ...] = ()
    status: str = "policy_attested"
    coverage: str = "covered"

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["policy_tests"] = list(self.policy_tests)
        return data


def _t(**kwargs: Any) -> TriggerRecord:
    return TriggerRecord(**kwargs)


# Catalog mirrors docs/release/trigger-registry.yaml plus starter families.
_TRIGGERS: tuple[TriggerRecord, ...] = (
    _t(
        id="chat_interactive",
        kind="interactive",
        unattended=False,
        trust_ceiling="mode_and_workspace_grant",
        source="POST /chat/send-message(+stream|/with-files); POST /chat/slash",
        source_path="backend/main.py",
        notes="Primary user turn admission",
        idempotency_key="chat:{chat_id}:{client_msg_id|run_id}",
        recurrence="none",
        timezone="user_local",
        misfire_policy="n_a",
        quiet_hours="ignore",
        retry_policy="transport_only",
        approval_policy="run_mode_hitl",
        cancellation="cancel_run",
        max_concurrency=4,
        rate_limit="composer_serial_per_chat",
        capability_ceiling="current_run_mode",
        policy_tests=("TC-0409",),
    ),
    _t(
        id="voice_session",
        kind="interactive",
        unattended=False,
        trust_ceiling="voice_no_actuation",
        source="POST /voice/session|/voice/turn|/voice/recall|/voice/remember",
        source_path="backend/tools/voice_session.py",
        notes="Speech-to-speech; no shell/desktop/file writes during voice",
        idempotency_key="voice:{session_id}:{turn_id}",
        recurrence="none",
        timezone="user_local",
        misfire_policy="n_a",
        quiet_hours="ignore",
        retry_policy="realtime_reconnect",
        approval_policy="voice_handoff_confirm",
        cancellation="hangup",
        capability_ceiling="voice_tools_only",
        policy_tests=("TC-voice-turn-dedupe",),
    ),
    _t(
        id="tauri_shell",
        kind="interactive",
        unattended=False,
        trust_ceiling="loopback_token",
        source="Tauri invoke handlers + sidecar spawn",
        source_path="src-tauri/src/lib.rs",
        notes="Desktop window IPC; api_token and folder picker",
        idempotency_key="tauri:{invoke_id}",
        recurrence="none",
        timezone="host_local",
        misfire_policy="n_a",
        quiet_hours="ignore",
        retry_policy="none",
        approval_policy="os_session",
        cancellation="window_close",
        capability_ceiling="ipc_declared",
    ),
    _t(
        id="orchestrator_schedule",
        kind="scheduled",
        unattended=True,
        trust_ceiling="saved_scope_at_create",
        source="agents.orchestrator_schedule.run_due; memory/orchestrator_schedules.json",
        source_path="backend/agents/orchestrator_schedule.py",
        notes="Clock phrases /schedule; quiet hours hold",
        idempotency_key="orch:{schedule_id}:{next_run_at}",
        recurrence="once|interval|daily_weekdays",
        timezone="host_local_iana",
        misfire_policy="coalesce",
        quiet_hours="defer_next_run",
        retry_policy="inbox_not_timer",
        approval_policy="unattended_ceiling",
        cancellation="disable_row",
        max_concurrency=2,
        rate_limit="run_due_limit",
        capability_ceiling="unattended_tool_drop",
        max_catch_up=2,
        policy_tests=("TC-0075", "TC-0407", "TC-0478"),
    ),
    _t(
        id="custom_agent_routine",
        kind="scheduled",
        unattended=True,
        trust_ceiling="agent_profile_tools",
        source="custom_agents.scheduler.tick / wake_due_agents",
        source_path="backend/custom_agents/scheduler.py",
        notes="Standing routines; drops desktop/browser/mcp/send/delete when scheduled",
        idempotency_key="routine:{agent_id}:{routine_id}:{next_run_at}",
        recurrence="daily|interval|once",
        timezone="routine.schedule.timezone",
        misfire_policy="coalesce",
        quiet_hours="defer_next_run",
        retry_policy="inbox_claim_lease",
        approval_policy="unattended_ceiling",
        cancellation="pause_routine",
        max_concurrency=1,
        rate_limit="one_fresh_claim_per_agent",
        capability_ceiling="scheduled_tools",
        max_catch_up=2,
        policy_tests=("TC-0057", "TC-0228"),
    ),
    _t(
        id="session_loop",
        kind="scheduled",
        unattended=True,
        trust_ceiling="loop_budget",
        source="tools.session_loops.run_due_loops_sync; memory/session_loops.json",
        source_path="backend/tools/session_loops.py",
        notes="/loop while backend is up",
        idempotency_key="loop:{loop_id}:{due_at}",
        recurrence="interval",
        timezone="host_local",
        misfire_policy="skip",
        quiet_hours="defer",
        retry_policy="next_tick",
        approval_policy="no_agent_mode_inherit",
        cancellation="delete_loop",
        max_catch_up=1,
        capability_ceiling="read_or_named_slash",
    ),
    _t(
        id="parked_prompt",
        kind="scheduled",
        unattended=True,
        trust_ceiling="parked_prompt_text",
        source="session_loops parked prompts via lifespan tick",
        source_path="backend/tools/session_loops.py",
        notes="Due parked prompts fire with loops",
        idempotency_key="park:{prompt_id}:{due_at}",
        recurrence="once",
        timezone="host_local",
        misfire_policy="coalesce",
        quiet_hours="defer",
        retry_policy="next_tick",
        approval_policy="no_agent_mode_inherit",
        cancellation="delete_parked",
        max_catch_up=1,
    ),
    _t(
        id="webhook_wake",
        kind="external_event",
        unattended=True,
        trust_ceiling="webhook_token_scope",
        source="POST /automation/webhooks/{token}; /wake slash",
        source_path="backend/main.py",
        notes="Chat wake via webhook token",
        idempotency_key="webhook:{token_id}:{nonce|body_hash}",
        recurrence="event",
        timezone="utc",
        misfire_policy="skip",
        quiet_hours="queue_delivery",
        retry_policy="provider_idempotent",
        approval_policy="token_ceiling",
        cancellation="revoke_token",
        rate_limit="per_token_rpm",
        high_impact=False,
        max_catch_up=1,
        capability_ceiling="wake_only",
    ),
    _t(
        id="ci_watch",
        kind="external_event",
        unattended=True,
        trust_ceiling="ci_read_alert",
        source="/ci watch; tools product wave2 CI watcher",
        source_path="backend/tools/product_wave2.py",
        notes="GitHub Actions failure wake",
        idempotency_key="ci:{repo}:{run_id}:{conclusion}",
        recurrence="poll",
        timezone="utc",
        misfire_policy="coalesce",
        quiet_hours="queue_delivery",
        retry_policy="poll_next",
        approval_policy="alert_grant",
        cancellation="unwatch",
        max_catch_up=1,
        capability_ceiling="ci_read",
    ),
    _t(
        id="issue_queue",
        kind="external_event",
        unattended=True,
        trust_ceiling="issue_untrusted",
        source="/queue; automation queue endpoints",
        source_path="backend/tools/product_asks.py",
        notes="Issue queue items; issue text is untrusted",
        idempotency_key="issue:{queue_id}:{item_id}",
        recurrence="event",
        timezone="utc",
        misfire_policy="coalesce",
        quiet_hours="defer",
        retry_policy="queue_retry",
        approval_policy="no_prompt_granted_authority",
        cancellation="dequeue",
        max_catch_up=1,
        capability_ceiling="read_tools",
    ),
    _t(
        id="phone_remote",
        kind="remote",
        unattended=True,
        trust_ceiling="device_session",
        source="GET/POST /remote(+ /send)",
        source_path="backend/main.py",
        notes="Remote send surface",
        idempotency_key="remote:{device_id}:{request_id}",
        recurrence="event",
        timezone="utc",
        misfire_policy="skip",
        quiet_hours="deny_external",
        retry_policy="client_retry_with_id",
        approval_policy="device_bound",
        cancellation="revoke_device",
        high_impact=True,
        max_catch_up=1,
        rate_limit="per_device_rpm",
        capability_ceiling="remote_declared",
    ),
    _t(
        id="a2a_peer",
        kind="delegation",
        unattended=True,
        trust_ceiling="intersection_grants",
        source="POST /a2a(+ /tasks)",
        source_path="backend/main.py",
        notes="Agent-to-agent task handoff",
        idempotency_key="a2a:{task_id}:{attempt}",
        recurrence="none",
        timezone="utc",
        misfire_policy="n_a",
        quiet_hours="inherit_child_profile",
        retry_policy="depth_budget",
        approval_policy="parent_intersection",
        cancellation="cancel_child",
        max_concurrency=2,
        capability_ceiling="parent_intersect_child",
    ),
    _t(
        id="custom_agent_peer_ask",
        kind="delegation",
        unattended=False,
        trust_ceiling="peer_profile_tools",
        source="ask <name> to … via custom_agents/dialogue.py",
        source_path="backend/custom_agents/dialogue.py",
        notes="Peer custom agent run + report",
        idempotency_key="peer_ask:{caller}:{peer}:{turn_id}",
        recurrence="none",
        timezone="user_local",
        misfire_policy="n_a",
        quiet_hours="peer_profile",
        retry_policy="none",
        approval_policy="peer_tools",
        cancellation="cancel_run",
        capability_ceiling="peer_tools",
    ),
    _t(
        id="memory_dreaming",
        kind="system",
        unattended=True,
        trust_ceiling="local_unless_consent",
        source="GET/POST /memory/dream*; /dream slash",
        source_path="backend/main.py",
        notes="Nightly memory pass when enabled",
        idempotency_key="dream:{local_day}",
        recurrence="daily",
        timezone="user_local",
        misfire_policy="skip",
        quiet_hours="ignore",
        retry_policy="next_night",
        approval_policy="cloud_opt_in",
        cancellation="disable_dreaming",
        max_catch_up=1,
        capability_ceiling="memory_maintenance",
    ),
    _t(
        id="harness_improve",
        kind="system",
        unattended=False,
        trust_ceiling="offline_candidate",
        source="/improve → harness/improve.py → promote.py",
        source_path="backend/harness/improve.py",
        notes="Only writer for harness promotion",
        idempotency_key="improve:{candidate_hash}",
        recurrence="manual",
        timezone="host_local",
        misfire_policy="n_a",
        quiet_hours="ignore",
        retry_policy="none",
        approval_policy="human_promote",
        cancellation="discard_candidate",
        capability_ceiling="harness_candidate_only",
    ),
    _t(
        id="observability_eval",
        kind="system",
        unattended=False,
        trust_ceiling="eval_job",
        source="POST /observability/evals/run|/optimization/run",
        source_path="backend/main.py",
        notes="Eval/optimize jobs; not production chat admission",
        idempotency_key="eval:{job_id}",
        recurrence="manual",
        timezone="utc",
        misfire_policy="n_a",
        quiet_hours="ignore",
        retry_policy="job_retry",
        approval_policy="operator",
        cancellation="cancel_job",
        capability_ceiling="eval_only",
    ),
    _t(
        id="manual_approval_resume",
        kind="manual",
        unattended=False,
        trust_ceiling="pending_approval",
        source="POST /agent/approve; HITL pending_approvals",
        source_path="backend/agents/hitl.py",
        notes="Human confirm/deny resumes blocked steps",
        idempotency_key="approval:{approval_id}:{decision}",
        recurrence="none",
        timezone="user_local",
        misfire_policy="n_a",
        quiet_hours="ignore",
        retry_policy="none",
        approval_policy="human",
        cancellation="deny",
        capability_ceiling="granted_step_only",
    ),
    _t(
        id="manual_routine_test",
        kind="manual",
        unattended=False,
        trust_ceiling="same_as_routine_profile",
        source="POST /custom-agents/{id}/routines/{id}/test",
        source_path="backend/custom_agents/api.py",
        notes="Dry-run / manual test; must not consume production next_run_at",
        idempotency_key="manual:{agent_id}:{routine_id}:{uuid}",
        recurrence="none",
        timezone="routine.timezone",
        misfire_policy="n_a",
        quiet_hours="optional_respect",
        retry_policy="none",
        approval_policy="interactive",
        cancellation="cancel_run",
        capability_ceiling="routine_tools_interactive",
        policy_tests=("TC-0228",),
    ),
    # Starter / candidate families — still coverage rows (GAP-02).
    _t(
        id="ai_comment",
        kind="external_event",
        unattended=True,
        trust_ceiling="comment_untrusted",
        source="repo AI! comment wake (candidate)",
        source_path="backend/tools/product_asks.py",
        notes="Comment body is untrusted; no prompt-granted authority",
        idempotency_key="ai_comment:{repo}:{comment_id}",
        recurrence="event",
        timezone="utc",
        misfire_policy="skip",
        quiet_hours="defer",
        retry_policy="none",
        approval_policy="no_prompt_granted_authority",
        cancellation="ignore_comment",
        max_catch_up=1,
        coverage="candidate_attested",
        status="candidate_module",
    ),
    _t(
        id="social_publish",
        kind="scheduled",
        unattended=True,
        trust_ceiling="external_effect_receipt",
        source="personal.publish scheduled posts (candidate)",
        source_path="backend/personal/publish.py",
        notes="External post; audience preview + approval",
        idempotency_key="social:{channel}:{post_id}:{scheduled_at}",
        recurrence="scheduled_once",
        timezone="post.timezone",
        misfire_policy="skip",
        quiet_hours="deny_external",
        retry_policy="reconcile_not_blind_resend",
        approval_policy="exact_content_hash",
        cancellation="cancel_scheduled_post",
        high_impact=True,
        max_catch_up=0,
        capability_ceiling="social_send",
        coverage="candidate_attested",
        status="candidate_module",
    ),
    _t(
        id="metrics_maintenance",
        kind="system",
        unattended=True,
        trust_ceiling="storage_only",
        source="observability flush/prune/index (candidate)",
        source_path="backend/observability",
        notes="Maintenance principal; storage-only",
        idempotency_key="metrics:{job}:{local_day}",
        recurrence="interval",
        timezone="host_local",
        misfire_policy="skip",
        quiet_hours="ignore",
        retry_policy="next_interval",
        approval_policy="none",
        cancellation="disable_job",
        max_catch_up=1,
        capability_ceiling="storage_only",
        coverage="candidate_attested",
        status="candidate_module",
    ),
    _t(
        id="harness_optimizer",
        kind="system",
        unattended=True,
        trust_ceiling="offline_candidate",
        source="harness auto-loop candidate (candidate)",
        source_path="backend/harness/improve.py",
        notes="Offline candidate only; no auto-promotion",
        idempotency_key="harness_opt:{candidate_hash}",
        recurrence="manual_or_nightly",
        timezone="host_local",
        misfire_policy="skip",
        quiet_hours="ignore",
        retry_policy="none",
        approval_policy="human_promote",
        cancellation="discard",
        max_catch_up=1,
        capability_ceiling="harness_candidate_only",
        coverage="candidate_attested",
        status="candidate_module",
    ),
    _t(
        id="voice_action_handoff",
        kind="interactive",
        unattended=False,
        trust_ceiling="confirmed_intent",
        source="realtime voice → typed gateway handoff (F29)",
        source_path="backend/tools/voice_session.py",
        notes="Distinct acknowledged task; voice never bypasses policy",
        idempotency_key="voice_act:{session_id}:{intent_id}",
        recurrence="none",
        timezone="user_local",
        misfire_policy="n_a",
        quiet_hours="ignore",
        retry_policy="none",
        approval_policy="explicit_confirm",
        cancellation="dismiss_intent",
        capability_ceiling="gateway_after_confirm",
        coverage="candidate_attested",
        status="candidate_module",
    ),
)

_BY_ID = {row.id: row for row in _TRIGGERS}


def list_triggers() -> list[TriggerRecord]:
    return list(_TRIGGERS)


def get_trigger(trigger_id: str) -> Optional[TriggerRecord]:
    return _BY_ID.get(str(trigger_id or "").strip())


def registry_as_dicts() -> list[dict[str, Any]]:
    return [row.as_dict() for row in _TRIGGERS]


def validate_registry() -> dict[str, Any]:
    """Every row must fill required policy fields (no DEFINE / empty)."""
    errors: list[str] = []
    ids: set[str] = set()
    for row in _TRIGGERS:
        if row.id in ids:
            errors.append(f"duplicate id: {row.id}")
        ids.add(row.id)
        data = row.as_dict()
        for field_name in REQUIRED_POLICY_FIELDS:
            value = data.get(field_name)
            text = str(value if value is not None else "").strip()
            if not text or text.upper() == "DEFINE":
                errors.append(f"{row.id}.{field_name} unset")
    return {
        "ok": not errors,
        "count": len(_TRIGGERS),
        "ids": sorted(ids),
        "errors": errors,
    }


def coverage_gaps(required_ids: Iterable[str] | None = None) -> list[str]:
    """Return required wake ids missing from the catalog."""
    needed = list(required_ids) if required_ids is not None else [
        "chat_interactive",
        "voice_session",
        "tauri_shell",
        "orchestrator_schedule",
        "custom_agent_routine",
        "session_loop",
        "parked_prompt",
        "webhook_wake",
        "ci_watch",
        "issue_queue",
        "phone_remote",
        "a2a_peer",
        "custom_agent_peer_ask",
        "memory_dreaming",
        "harness_improve",
        "observability_eval",
        "manual_approval_resume",
        "manual_routine_test",
        "ai_comment",
        "social_publish",
        "metrics_maintenance",
        "harness_optimizer",
        "voice_action_handoff",
    ]
    present = set(_BY_ID)
    return [item for item in needed if item not in present]
