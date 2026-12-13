"""Phase 1: Formal Action, Capability & Surface Ontology (ADR-0001).

Defines a canonical lattice over ``runtime.effects.EffectClass``, typed
``ActionSpec`` contracts for built-in capabilities, Google Workspace ops, and
MCP tools, deterministic ``WRITE_KINDS`` / ``UNATTENDED_BLOCKED_KINDS``
derivations, ``EffectLedger`` requirements on irreversible external writes, and
full Gate G0 consistency checks against ``callable-surface-registry.yaml`` and
``trigger-registry.yaml``.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Optional

from ontology.schema import ActionSpec, Reversibility
from runtime.effects import EffectClass

EFFECT_RANK: dict[EffectClass, int] = {
    EffectClass.PURE_READ: 0,
    EffectClass.ACTIVE_READ: 1,
    EffectClass.STAGED_WRITE: 2,
    EffectClass.LOCAL_WRITE: 3,
    EffectClass.EXTERNAL_WRITE: 4,
    EffectClass.UNTRUSTED_EXECUTION: 5,
    EffectClass.HIGH_IMPACT: 6,
}

READ_EFFECT_CLASSES: frozenset[EffectClass] = frozenset(
    {EffectClass.PURE_READ, EffectClass.ACTIVE_READ}
)


def effect_leq(left: EffectClass, right: EffectClass) -> bool:
    return EFFECT_RANK[left] <= EFFECT_RANK[right]


def effect_join(left: EffectClass, right: EffectClass) -> EffectClass:
    return left if EFFECT_RANK[left] >= EFFECT_RANK[right] else right


def effect_meet(left: EffectClass, right: EffectClass) -> EffectClass:
    return left if EFFECT_RANK[left] <= EFFECT_RANK[right] else right


def is_read_effect(effect: EffectClass) -> bool:
    return effect in READ_EFFECT_CLASSES


def _spec(
    action_id: str,
    kind: str,
    effect: EffectClass,
    reversibility: Reversibility,
    *,
    requires_ledger: bool = False,
    surface_id: str = "",
    preconditions: tuple[str, ...] = (),
    consumes: tuple[str, ...] = (),
    mutates: tuple[str, ...] = (),
    unattended_allowed: bool = False,
    ask_plan_admissible: bool = False,
    description: str = "",
) -> ActionSpec:
    # Enforce ledger invariant in constructor helper: irreversible EXTERNAL_WRITE -> requires_ledger.
    mandated_ledger = bool(
        requires_ledger
        or (effect == EffectClass.EXTERNAL_WRITE and reversibility == Reversibility.IRREVERSIBLE)
    )
    return ActionSpec(
        action_id=action_id,
        kind=kind,
        effect_class=effect,
        reversibility=reversibility,
        requires_ledger=mandated_ledger,
        surface_id=surface_id,
        preconditions=preconditions,
        consumes=consumes,
        mutates=mutates,
        unattended_allowed=unattended_allowed,
        ask_plan_admissible=ask_plan_admissible,
        description=description,
    )


BUILTIN_ACTIONS: dict[str, ActionSpec] = {
    "read": _spec(
        "read",
        "read",
        EffectClass.PURE_READ,
        Reversibility.NONE_READ,
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="In-process pure read within granted scope.",
    ),
    "workspace_read": _spec(
        "workspace_read",
        "workspace_read",
        EffectClass.PURE_READ,
        Reversibility.NONE_READ,
        surface_id="http.get.workspace.file",
        preconditions=("WorkspaceLinkedOrGranted",),
        consumes=("WorkspaceFiles",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Read files, directory listings, or symbol index in linked/granted workspace.",
    ),
    "office_check": _spec(
        "office_check",
        "read",
        EffectClass.PURE_READ,
        Reversibility.NONE_READ,
        surface_id="checker.office_check",
        consumes=("OfficeDocument",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Deterministic structural and formula checker for pptx/docx/xlsx.",
    ),
    "finance": _spec(
        "finance",
        "finance",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="data_tool.finance_data",
        consumes=("TickerQuery",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Read-only market quotes, valuation multiples, and YTD series via yfinance.",
    ),
    "web_search": _spec(
        "web_search",
        "web_search",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="chat_tool.web_search",
        consumes=("SearchQuery",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Bounded public web search and snippet/page fetch.",
    ),
    "weather": _spec(
        "weather",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="chat_tool.weather",
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Read-only Open-Meteo weather lookup.",
    ),
    "github_issues": _spec(
        "github_issues",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="chat_tool.github_issues",
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Read-only GitHub issue fetch.",
    ),
    # Google Workspace fine-grained read vs write actions
    "google.calendar.read": _spec(
        "google.calendar.read",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Read-only Google Calendar list / events_list.",
    ),
    "google.calendar.list": _spec(
        "google.calendar.list",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="List calendars on signed-in Google account.",
    ),
    "google.events.list": _spec(
        "google.events.list",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="List calendar events within time window.",
    ),
    "google.gmail.read": _spec(
        "google.gmail.read",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Read-only Gmail message/label listing and metadata/body fetch.",
    ),
    "google.gmail.list": _spec(
        "google.gmail.list",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="List Gmail messages matching search query.",
    ),
    "google.gmail.list_unread": _spec(
        "google.gmail.list_unread",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="List unread Gmail messages.",
    ),
    "google.gmail.get": _spec(
        "google.gmail.get",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="Fetch a single Gmail message by id.",
    ),
    "google.gmail.labels_list": _spec(
        "google.gmail.labels_list",
        "read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        consumes=("GoogleSession",),
        unattended_allowed=True,
        ask_plan_admissible=True,
        description="List Gmail labels.",
    ),
    "google_write": _spec(
        "google_write",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        mutates=("ExternalGoogleWorkspace",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Generic mutating Google Workspace capability.",
    ),
    "google.calendar.write": _spec(
        "google.calendar.write",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.API_COMPENSATABLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        mutates=("ExternalCalendar",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Create or update a Google Calendar event.",
    ),
    "google.calendar.create": _spec(
        "google.calendar.create",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.API_COMPENSATABLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        mutates=("ExternalCalendar",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Create a Google Calendar event.",
    ),
    "google.calendar.update": _spec(
        "google.calendar.update",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.API_COMPENSATABLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        mutates=("ExternalCalendar",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Update fields on a Google Calendar event.",
    ),
    "google.calendar.delete": _spec(
        "google.calendar.delete",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth", "AgentDeleteAllowed"),
        mutates=("ExternalCalendar",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Delete a Google Calendar event.",
    ),
    "google.gmail.send": _spec(
        "google.gmail.send",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth", "AgentSendAllowed"),
        mutates=("ExternalMailbox",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Send an outbound Gmail message.",
    ),
    "google.gmail.modify": _spec(
        "google.gmail.modify",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.API_COMPENSATABLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth",),
        mutates=("ExternalMailbox",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Modify labels on a Gmail message.",
    ),
    "google.gmail.delete": _spec(
        "google.gmail.delete",
        "google_write",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="integration_tool.google_workspace",
        preconditions=("GoogleOAuth", "AgentDeleteAllowed"),
        mutates=("ExternalMailbox",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Trash or delete a Gmail message.",
    ),
    # Browser runtime
    "browser": _spec(
        "browser",
        "browser",
        EffectClass.ACTIVE_READ,
        Reversibility.API_COMPENSATABLE,
        surface_id="skill.browser-task",
        mutates=("BrowserSession",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Interactive browser snapshot and ref actuation (pay/buy/delete refused).",
    ),
    "browser.read": _spec(
        "browser.read",
        "browser",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="skill.browser-task",
        consumes=("WebPageSnapshot",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Browser snapshot inspection (still gated under browser session policy).",
    ),
    "browser.act": _spec(
        "browser.act",
        "browser",
        EffectClass.ACTIVE_READ,
        Reversibility.API_COMPENSATABLE,
        surface_id="skill.browser-task",
        mutates=("BrowserSession",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Browser element ref click/fill/select actuation.",
    ),
    # Local / staged writes
    "staged_write": _spec(
        "staged_write",
        "staged_write",
        EffectClass.STAGED_WRITE,
        Reversibility.CHECKPOINT_REVERSIBLE,
        surface_id="slash.architect",
        mutates=("OverlayTree",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Write inside isolated overlay or architect proposal file only.",
    ),
    "workspace_write": _spec(
        "workspace_write",
        "workspace_write",
        EffectClass.LOCAL_WRITE,
        Reversibility.CHECKPOINT_REVERSIBLE,
        surface_id="swe_tool.apply_patch",
        preconditions=("WorkspaceLinked",),
        mutates=("WorkspaceTree",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Modify files in the linked workspace tree.",
    ),
    # MCP / personal plugins
    "mcp.read": _spec(
        "mcp.read",
        "mcp_read",
        EffectClass.ACTIVE_READ,
        Reversibility.NONE_READ,
        surface_id="skill.plugin-task",
        preconditions=("PluginEnabled", "McpToolApproved"),
        consumes=("McpToolSchema",),
        unattended_allowed=False,
        ask_plan_admissible=True,
        description="Explicitly attested read-only personal MCP tool call.",
    ),
    "mcp": _spec(
        "mcp",
        "mcp",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="skill.plugin-task",
        preconditions=("PluginEnabled", "McpToolApproved"),
        mutates=("ExternalMcpResource",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Default fail-closed personal MCP tool call.",
    ),
    "mcp.write": _spec(
        "mcp.write",
        "mcp",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="skill.plugin-task",
        preconditions=("PluginEnabled", "McpToolApproved"),
        mutates=("ExternalMcpResource",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Mutating personal MCP tool call.",
    ),
    # Social publish
    "social_publish": _spec(
        "social_publish",
        "social_publish",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="http.post.personal.posts",
        preconditions=("ExactContentGrant",),
        mutates=("ExternalSocialFeed",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="External social post governed by single-use exact content grant.",
    ),
    # Execution & Desktop
    "sandbox_exec": _spec(
        "sandbox_exec",
        "sandbox_exec",
        EffectClass.UNTRUSTED_EXECUTION,
        Reversibility.CHECKPOINT_REVERSIBLE,
        surface_id="sandbox_tool.code_exec",
        preconditions=("SandboxEnforced",),
        mutates=("SandboxTempDir",),
        unattended_allowed=False,
        ask_plan_admissible=True,
        description="Confined Python/Node computation inside sandbox worker.",
    ),
    "shell": _spec(
        "shell",
        "shell",
        EffectClass.UNTRUSTED_EXECUTION,
        Reversibility.IRREVERSIBLE,
        surface_id="host_tool.shell_runner",
        preconditions=("ShellEnabled",),
        mutates=("HostProcess", "HostFilesystem"),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Host terminal command execution.",
    ),
    "host_exec": _spec(
        "host_exec",
        "host_exec",
        EffectClass.UNTRUSTED_EXECUTION,
        Reversibility.IRREVERSIBLE,
        surface_id="host_tool.workspace_run",
        preconditions=("WorkspaceLinked",),
        mutates=("HostProcess",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Host interpreter / test runner execution.",
    ),
    "desktop": _spec(
        "desktop",
        "desktop",
        EffectClass.HIGH_IMPACT,
        Reversibility.IRREVERSIBLE,
        surface_id="skill.desktop-control",
        preconditions=("DesktopArmed",),
        mutates=("PhysicalScreen",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Physical screen mouse/keyboard actuation.",
    ),
}

# Primary capability-kind representatives used to derive WRITE_KINDS and UNATTENDED_BLOCKED_KINDS.
_CANONICAL_CAPABILITY_ACTIONS: tuple[str, ...] = (
    "read",
    "workspace_read",
    "finance",
    "web_search",
    "workspace_write",
    "google_write",
    "browser",
    "mcp",
    "social_publish",
    "shell",
    "host_exec",
    "desktop",
)

_GOOGLE_OP_TO_ACTION: dict[str, str] = {
    "calendar_list": "google.calendar.list",
    "events_list": "google.events.list",
    "gmail_list": "google.gmail.list",
    "gmail_get": "google.gmail.get",
    "gmail_labels_list": "google.gmail.labels_list",
    "event_create": "google.calendar.create",
    "create_event": "google.calendar.create",
    "calendar_event_create": "google.calendar.create",
    "event_update": "google.calendar.update",
    "update_event": "google.calendar.update",
    "calendar_event_update": "google.calendar.update",
    "event_delete": "google.calendar.delete",
    "delete_event": "google.calendar.delete",
    "calendar_event_delete": "google.calendar.delete",
    "gmail_send": "google.gmail.send",
    "send_email": "google.gmail.send",
    "send_message": "google.gmail.send",
    "gmail_modify": "google.gmail.modify",
    "modify_message": "google.gmail.modify",
    "gmail_labels_modify": "google.gmail.modify",
    "gmail_delete": "google.gmail.delete",
}

_MCP_LOCK = threading.Lock()
_DYNAMIC_MCP_ACTIONS: dict[str, ActionSpec] = {}

_MCP_MUTATING_TOKENS = frozenset(
    {
        "create",
        "update",
        "delete",
        "remove",
        "drop",
        "send",
        "post",
        "put",
        "patch",
        "write",
        "edit",
        "insert",
        "publish",
        "pay",
        "buy",
        "checkout",
        "transfer",
        "execute",
        "run",
        " trigger",
        "approve",
        "merge",
        "close",
        "assign",
    }
)
_MCP_READ_PREFIXES = ("get_", "list_", "search_", "read_", "fetch_", "lookup_", "describe_")


def clear_dynamic_actions_for_tests() -> None:
    with _MCP_LOCK:
        _DYNAMIC_MCP_ACTIONS.clear()


def classify_mcp_tool_heuristic(tool_name: str) -> EffectClass:
    """Advisory classifier for MCP tool names. Ambiguous names fail closed to EXTERNAL_WRITE."""
    low = (tool_name or "").strip().lower()
    if not low:
        return EffectClass.EXTERNAL_WRITE
    for bad in _MCP_MUTATING_TOKENS:
        if bad.strip() in low:
            return EffectClass.EXTERNAL_WRITE
    if low in {"ping", "health", "status", "whoami"} or low.startswith(_MCP_READ_PREFIXES):
        return EffectClass.ACTIVE_READ
    return EffectClass.EXTERNAL_WRITE


def register_mcp_tool_action(
    server_id: str,
    tool_name: str,
    *,
    effect_class: Optional[EffectClass] = None,
    reversibility: Optional[Reversibility] = None,
    unattended_allowed: bool = False,
    ask_plan_admissible: Optional[bool] = None,
) -> ActionSpec:
    """Register an explicit ActionSpec for ``mcp:<server_id>:<tool_name>``.

    Fail-closed: when ``effect_class`` is omitted, defaults to ``EXTERNAL_WRITE``
    (``IRREVERSIBLE``, ``requires_ledger=True``, ``ask_plan_admissible=False``).
    """
    srv = (server_id or "").strip().lower() or "unknown"
    tool = (tool_name or "").strip().lower() or "unknown"
    aid = f"mcp:{srv}:{tool}"
    eff = effect_class if effect_class is not None else EffectClass.EXTERNAL_WRITE
    is_read = eff in READ_EFFECT_CLASSES
    rev = reversibility if reversibility is not None else (
        Reversibility.NONE_READ if is_read else Reversibility.IRREVERSIBLE
    )
    admit_ask = bool(is_read) if ask_plan_admissible is None else (bool(ask_plan_admissible) and is_read)
    spec = _spec(
        aid,
        "mcp_read" if is_read else "mcp",
        eff,
        rev,
        requires_ledger=(eff == EffectClass.EXTERNAL_WRITE),
        surface_id="skill.plugin-task",
        preconditions=("PluginEnabled", "McpToolApproved"),
        mutates=() if is_read else ("ExternalMcpResource",),
        unattended_allowed=bool(unattended_allowed and is_read),
        ask_plan_admissible=admit_ask,
        description=f"Registered MCP tool {srv}/{tool} ({eff.value}).",
    )
    with _MCP_LOCK:
        _DYNAMIC_MCP_ACTIONS[aid] = spec
    return spec


def resolve_mcp_action(server_id: str, tool_name: str) -> ActionSpec:
    srv = (server_id or "").strip().lower() or "unknown"
    tool = (tool_name or "").strip().lower() or "unknown"
    aid = f"mcp:{srv}:{tool}"
    with _MCP_LOCK:
        hit = _DYNAMIC_MCP_ACTIONS.get(aid)
    if hit is not None:
        return hit
    # Unattested dynamic MCP tools fail closed as EXTERNAL_WRITE.
    return _spec(
        aid,
        "mcp",
        EffectClass.EXTERNAL_WRITE,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        surface_id="skill.plugin-task",
        preconditions=("PluginEnabled", "McpToolApproved"),
        mutates=("ExternalMcpResource",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description=f"Unattested MCP tool {srv}/{tool} (fail-closed external_write).",
    )


def action_id_for_google_op(op: str) -> str:
    key = (op or "").strip().lower()
    return _GOOGLE_OP_TO_ACTION.get(key, "google_write")


def get_action_spec(action_id: str) -> ActionSpec:
    aid = (action_id or "").strip().lower()
    if aid in BUILTIN_ACTIONS:
        return BUILTIN_ACTIONS[aid]
    if aid in _GOOGLE_OP_TO_ACTION:
        return BUILTIN_ACTIONS[_GOOGLE_OP_TO_ACTION[aid]]
    with _MCP_LOCK:
        if aid in _DYNAMIC_MCP_ACTIONS:
            return _DYNAMIC_MCP_ACTIONS[aid]
    if aid.startswith("mcp:"):
        parts = aid.split(":", 2)
        if len(parts) == 3:
            return resolve_mcp_action(parts[1], parts[2])
    # Fail-closed unknown action.
    return _spec(
        aid or "unknown",
        aid or "unknown",
        EffectClass.HIGH_IMPACT,
        Reversibility.IRREVERSIBLE,
        requires_ledger=True,
        mutates=("UnknownTarget",),
        unattended_allowed=False,
        ask_plan_admissible=False,
        description="Unregistered action (fail-closed high_impact).",
    )


def requires_effect_ledger(action_id: str) -> bool:
    spec = get_action_spec(action_id)
    return bool(
        spec.requires_ledger
        or (
            spec.effect_class == EffectClass.EXTERNAL_WRITE
            and spec.reversibility == Reversibility.IRREVERSIBLE
        )
    )


def derive_write_kinds() -> frozenset[str]:
    """Derive interactive mutating capability kinds from canonical ActionSpecs.

    Note: ``mcp`` is governed via its dedicated ``mcp_call_block`` / ``check_mcp``
    ceiling (which blocks Ask/Plan/Architect and enforces per-tool approval), so
    ``WRITE_KINDS`` covers the direct ``evaluate_kind`` mutating kinds.
    """
    out: set[str] = set()
    for aid in _CANONICAL_CAPABILITY_ACTIONS:
        spec = BUILTIN_ACTIONS[aid]
        if spec.kind == "mcp":
            continue
        if not spec.ask_plan_admissible:
            out.add(spec.kind)
    return frozenset(out)


def derive_unattended_blocked_kinds() -> frozenset[str]:
    """Derive capability kinds blocked under unattended scheduled/system wakes."""
    out: set[str] = set()
    for aid in _CANONICAL_CAPABILITY_ACTIONS:
        spec = BUILTIN_ACTIONS[aid]
        if not spec.unattended_allowed:
            out.add(spec.kind)
    return frozenset(out)


def authorize_action(
    action_id: str,
    *,
    source: str = "",
    grant_epoch: Optional[int] = None,
    idempotency_key: str = "",
    enforce_ledger: bool = False,
):
    """Fine-grained ActionSpec authorization (integrates with ``runtime.gateway``).

    - Preserves 100% of Ask / Plan / Architect / Unattended / Revocation ceilings.
    - Admits explicitly registered ``PURE_READ`` / ``ACTIVE_READ`` actions where
      ``spec.ask_plan_admissible`` is True (e.g. ``google.calendar.list``,
      ``google.gmail.list_unread``, or an MCP tool explicitly registered with
      ``effect_class in {PURE_READ, ACTIVE_READ}``), while strictly denying all
      mutating or unattested actions.
    - Enforces ``requires_ledger`` when ``enforce_ledger=True``.
    """
    from agents.execution_policy import (
        _BLOCK_MSG,
        _MCP_TOOLS,
        _UNATTENDED_MSG,
        evaluate_kind,
        is_unattended,
        mode_label,
    )
    from agents.lifecycles.mode import parse_run_mode, run_mode_blocks_writes
    from runtime.gateway import AuthDecision
    from runtime.revocation import current_epoch, revocation_blocks

    spec = get_action_spec(action_id)
    mode_str = mode_label()
    mode = parse_run_mode(mode_str)
    unattended = is_unattended()
    try:
        from agents.run_control import current_execution_pin, pin_is_active, pin_revocation_block

        pin_rev = pin_revocation_block()
        if pin_rev:
            return AuthDecision(
                allowed=False,
                kind=spec.kind,
                effect_class=spec.effect_class,
                reason=pin_rev,
                run_mode=mode_str,
                unattended=unattended,
                revoked=True,
                source=source,
                grant_epoch=current_epoch() if grant_epoch is None else int(grant_epoch),
                extra={"action_id": spec.action_id},
            )
        pin = current_execution_pin()
        if pin_is_active(pin) and pin.get("unattended"):
            unattended = True
    except Exception:
        pass

    epoch = current_epoch() if grant_epoch is None else int(grant_epoch)
    rev_check_kind = "mcp" if spec.kind in {"mcp", "mcp_read"} else spec.kind
    revoked = revocation_blocks(rev_check_kind, grant_epoch=grant_epoch)
    if revoked:
        return AuthDecision(
            allowed=False,
            kind=spec.kind,
            effect_class=spec.effect_class,
            reason=revoked,
            run_mode=mode_str,
            unattended=unattended,
            revoked=True,
            source=source,
            grant_epoch=epoch,
            extra={"action_id": spec.action_id},
        )

    if unattended and not spec.unattended_allowed:
        label = "call plugins" if spec.kind in {"mcp", "mcp_read"} else spec.kind.replace("_", " ")
        return AuthDecision(
            allowed=False,
            kind=spec.kind,
            effect_class=spec.effect_class,
            reason=_UNATTENDED_MSG.format(kind=label),
            run_mode=mode_str,
            unattended=True,
            source=source,
            grant_epoch=epoch,
            extra={"action_id": spec.action_id},
        )

    # Custom-agent MCP scope check applies to both mcp and mcp_read.
    if spec.kind in {"mcp", "mcp_read"}:
        allowed_tools = _MCP_TOOLS.get()
        if allowed_tools is not None and "mcp" not in allowed_tools:
            return AuthDecision(
                allowed=False,
                kind=spec.kind,
                effect_class=spec.effect_class,
                reason="This agent does not have plugins enabled.",
                run_mode=mode_str,
                unattended=unattended,
                source=source,
                grant_epoch=epoch,
                extra={"action_id": spec.action_id},
            )

    if run_mode_blocks_writes(mode):
        if spec.ask_plan_admissible and is_read_effect(spec.effect_class):
            pass
        elif spec.action_id == "sandbox_exec" and mode.value == "ask":
            pass
        else:
            label = "call plugins" if spec.kind in {"mcp", "mcp_read"} else spec.kind.replace("_", " ")
            return AuthDecision(
                allowed=False,
                kind=spec.kind,
                effect_class=spec.effect_class,
                reason=_BLOCK_MSG.get(mode, "Mode blocks {kind}.").format(kind=label),
                run_mode=mode_str,
                unattended=unattended,
                source=source,
                grant_epoch=epoch,
                extra={
                    "action_id": spec.action_id,
                    "reversibility": spec.reversibility.value,
                    "requires_ledger": spec.requires_ledger,
                },
            )
    else:
        if spec.kind not in {"read", "workspace_read", "finance", "web_search", "mcp_read", "sandbox_exec"}:
            if spec.kind == "mcp":
                from agents.execution_policy import evaluate_mcp_call

                mcp_err = evaluate_mcp_call()
                if mcp_err:
                    return AuthDecision(
                        allowed=False,
                        kind="mcp",
                        effect_class=spec.effect_class,
                        reason=str(mcp_err.get("error") or "Plugins are not available."),
                        run_mode=mode_str,
                        unattended=unattended,
                        source=source,
                        grant_epoch=epoch,
                        extra={"action_id": spec.action_id},
                    )
            else:
                err = evaluate_kind(spec.kind)
                if err:
                    return AuthDecision(
                        allowed=False,
                        kind=spec.kind,
                        effect_class=spec.effect_class,
                        reason=err,
                        run_mode=mode_str,
                        unattended=unattended,
                        source=source,
                        grant_epoch=epoch,
                        extra={"action_id": spec.action_id},
                    )

    if enforce_ledger and spec.requires_ledger and not (idempotency_key or "").strip():
        return AuthDecision(
            allowed=False,
            kind=spec.kind,
            effect_class=spec.effect_class,
            reason=f"Action {spec.action_id!r} is an external write and requires an EffectLedger idempotency_key.",
            run_mode=mode_str,
            unattended=unattended,
            source=source,
            grant_epoch=epoch,
            extra={
                "action_id": spec.action_id,
                "requires_ledger": True,
                "reversibility": spec.reversibility.value,
            },
        )

    return AuthDecision(
        allowed=True,
        kind=spec.kind,
        effect_class=spec.effect_class,
        run_mode=mode_str,
        unattended=unattended,
        source=source,
        grant_epoch=epoch,
        extra={
            "action_id": spec.action_id,
            "reversibility": spec.reversibility.value,
            "requires_ledger": spec.requires_ledger,
        },
    )


_VALID_SURFACE_EFFECTS: frozenset[str] = frozenset(
    {
        EffectClass.PURE_READ.value,
        EffectClass.ACTIVE_READ.value,
        EffectClass.STAGED_WRITE.value,
        EffectClass.LOCAL_WRITE.value,
        EffectClass.EXTERNAL_WRITE.value,
        EffectClass.HIGH_IMPACT.value,
        EffectClass.UNTRUSTED_EXECUTION.value,
        # Surface-specific Local/Admission refinements in callable-surface-registry.yaml:
        "conversation_write",
        "file_upload",
    }
)


def audit_surface_registry_consistency(
    *,
    surface_yaml: Optional[Path] = None,
    trigger_yaml: Optional[Path] = None,
) -> dict[str, Any]:
    """Cross-validate Action Ontology laws against execution_policy and G0 YAML registries."""
    import yaml

    from agents.execution_policy import UNATTENDED_BLOCKED_KINDS, WRITE_KINDS
    from surfaces.attestation import POLICY_READ, UNKNOWN
    from surfaces.registry import DEFAULT_TRIGGER_YAML, DEFAULT_YAML, list_surfaces

    errors: list[str] = []

    derived_write = derive_write_kinds()
    if derived_write != WRITE_KINDS:
        errors.append(
            f"write_kinds_mismatch:derived={sorted(derived_write)}!=policy={sorted(WRITE_KINDS)}"
        )

    derived_unattended = derive_unattended_blocked_kinds()
    if derived_unattended != UNATTENDED_BLOCKED_KINDS:
        errors.append(
            f"unattended_kinds_mismatch:derived={sorted(derived_unattended)}!=policy={sorted(UNATTENDED_BLOCKED_KINDS)}"
        )

    for aid, spec in BUILTIN_ACTIONS.items():
        if (
            spec.effect_class == EffectClass.EXTERNAL_WRITE
            and spec.reversibility == Reversibility.IRREVERSIBLE
            and not spec.requires_ledger
        ):
            errors.append(f"missing_ledger_mandate:{aid}")
        if spec.ask_plan_admissible and spec.effect_class not in READ_EFFECT_CLASSES and aid != "sandbox_exec":
            errors.append(f"mutating_action_marked_ask_admissible:{aid}")

    surf_path = surface_yaml or DEFAULT_YAML
    surfaces = list_surfaces(surf_path) if surf_path.is_file() else []
    if not surfaces:
        errors.append(f"surface_registry_empty_or_missing:{surf_path}")
    surface_ids = {str(r.get("surface_id") or "") for r in surfaces}

    for aid, spec in BUILTIN_ACTIONS.items():
        if spec.surface_id and surface_ids and spec.surface_id not in surface_ids:
            errors.append(f"action_surface_missing_from_registry:{aid}:{spec.surface_id}")

    for row in surfaces:
        sid = str(row.get("surface_id") or "")
        att = str(row.get("attestation") or "")
        eff = str(row.get("effect_class") or "")
        pol = str(row.get("current_policy") or "")
        owner = str(row.get("owner") or "")
        if att == "explicit_unknown":
            if not str(row.get("residual") or "").strip():
                errors.append(f"explicit_unknown_without_residual:{sid}")
            continue
        if eff not in _VALID_SURFACE_EFFECTS:
            errors.append(f"invalid_surface_effect_class:{sid}:{eff}")
        if owner == UNKNOWN or pol == UNKNOWN:
            errors.append(f"unattested_owner_or_policy:{sid}")
        # Read-only policy must never govern untrusted_execution, external_write, or high_impact.
        if pol == POLICY_READ and eff in {
            EffectClass.EXTERNAL_WRITE.value,
            EffectClass.HIGH_IMPACT.value,
            EffectClass.UNTRUSTED_EXECUTION.value,
        }:
            errors.append(f"policy_effect_contradiction:{sid}:{pol}:{eff}")

    trig_path = trigger_yaml or DEFAULT_TRIGGER_YAML
    triggers: list[dict[str, Any]] = []
    if trig_path.is_file():
        trig_doc = yaml.safe_load(trig_path.read_text(encoding="utf-8")) or {}
        triggers = list(trig_doc.get("triggers") or [])
    else:
        errors.append(f"trigger_registry_missing:{trig_path}")

    for trig in triggers:
        tid = str(trig.get("id") or "")
        if not tid:
            errors.append("trigger_missing_id")
            continue
        if not str(trig.get("idempotency_key") or "").strip() or trig.get("idempotency_key") == "DEFINE":
            errors.append(f"trigger_missing_idempotency_key:{tid}")
        if not str(trig.get("misfire_policy") or "").strip() or trig.get("misfire_policy") == "DEFINE":
            errors.append(f"trigger_missing_misfire_policy:{tid}")
        if bool(trig.get("unattended")) and str(trig.get("capability_ceiling") or "") == "current_run_mode":
            errors.append(f"unattended_trigger_inherits_interactive_mode:{tid}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "builtin_action_count": len(BUILTIN_ACTIONS),
        "surface_count": len(surfaces),
        "trigger_count": len(triggers),
        "write_kinds_parity": derived_write == WRITE_KINDS,
        "unattended_kinds_parity": derived_unattended == UNATTENDED_BLOCKED_KINDS,
    }
