"""Hard run-mode gates. Prompt instructions cannot bypass these."""
from __future__ import annotations

import os
from contextvars import ContextVar
from typing import Any, Optional

from config import get_run_mode
from agents.lifecycles.desktop import DesktopArm, parse_desktop_arm
from agents.lifecycles.mode import (
    RunMode,
    parse_run_mode,
    run_mode_blocks_host_exec,
    run_mode_blocks_writes,
    run_mode_force_hitl,
)

_HARNESS_WRITES: ContextVar[bool] = ContextVar("coding_harness_writes", default=False)
# Contained coding-desktop script runs (Ask may execute, must not repair/write).
_HARNESS_SCRIPTS: ContextVar[bool] = ContextVar("coding_harness_scripts", default=False)
# Scheduled / system wakes: never inherit interactive Agent + autonomy as write power.
_UNATTENDED: ContextVar[bool] = ContextVar("prometheus_unattended", default=False)

WRITE_KINDS = frozenset(
    {
        "shell",
        "workspace_write",
        "google_write",
        "desktop",
        "browser",
        "social_publish",
        "host_exec",
    }
)

# Effect-site ceiling for unattended triggers (F06/F07). Finance/read stay allowed.
UNATTENDED_BLOCKED_KINDS = frozenset(
    {
        "shell",
        "workspace_write",
        "google_write",
        "desktop",
        "browser",
        "social_publish",
        "mcp",
        "host_exec",
    }
)

_UNATTENDED_MSG = (
    "Unattended scheduled runs cannot {kind}. "
    "Interactive Agent mode and autonomy settings do not apply to the clock."
)

_BLOCK_MSG = {
    RunMode.ASK: "Ask mode is on — Prometheus will not {kind}. Switch to Agent to make changes.",
    RunMode.PLAN: "Plan mode is on — Prometheus will not {kind}. Switch to Draft or Agent to execute.",
    RunMode.ARCHITECT: "Architect mode is on — Prometheus will not {kind}. Switch to Draft or Agent to execute.",
    RunMode.DRAFT: "Draft mode is on — {kind} needs your confirmation first.",
}


def readonly_host_exec_override() -> bool:
    """Escape hatch for PR-03. Off by default; never treat as a product default."""
    return (os.environ.get("PROMETHEUS_ALLOW_READONLY_HOST_EXEC") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def mode_label(mode: Optional[str] = None) -> str:
    """Prefer the in-flight run's frozen pin over global settings (F22).

    No active pin → module ``get_run_mode`` (keeps F08 patch points and settings).
    """
    if mode:
        return parse_run_mode(mode, default=RunMode.AGENT).value
    try:
        from agents.run_control import current_execution_pin, pin_is_active

        pin = current_execution_pin()
        if pin_is_active(pin) and pin.get("run_mode"):
            return parse_run_mode(str(pin["run_mode"]), default=RunMode.AGENT).value
    except Exception:
        pass
    return parse_run_mode(get_run_mode() or RunMode.AGENT, default=RunMode.AGENT).value


def harness_writes_enabled() -> bool:
    return bool(_HARNESS_WRITES.get())


def harness_scripts_enabled() -> bool:
    return bool(_HARNESS_SCRIPTS.get())


def is_unattended() -> bool:
    return bool(_UNATTENDED.get())


def reset_for_tests() -> None:
    """Clear turn-scoped ContextVars left by a prior test (suite isolation)."""
    _HARNESS_WRITES.set(False)
    _HARNESS_SCRIPTS.set(False)
    _UNATTENDED.set(False)
    _MCP_TOOLS.set(None)


class harness_write_scope:
    """Allow workspace writes for this turn when the coding harness may write."""

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled)
        self._token = None

    def __enter__(self):
        self._token = _HARNESS_WRITES.set(self.enabled)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._token is not None:
            _HARNESS_WRITES.reset(self._token)
        return False


class harness_script_scope:
    """Allow contained workspace script runs from the coding desktop (not shell)."""

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled)
        self._token = None

    def __enter__(self):
        self._token = _HARNESS_SCRIPTS.set(self.enabled)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._token is not None:
            _HARNESS_SCRIPTS.reset(self._token)
        return False


class unattended_scope:
    """Mark the current turn as an unattended schedule/system wake (F06 ceiling)."""

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled)
        self._token = None

    def __enter__(self):
        self._token = _UNATTENDED.set(self.enabled)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._token is not None:
            _UNATTENDED.reset(self._token)
        return False


def coding_harness_may_write(mode: Optional[str] = None) -> bool:
    """Live harness writes follow the mode's permission policy.

    Only a policy that sets modify_live_repo is allowed. That is Agent.
    Ask, Plan, Architect, and Draft do not live-write. Unattended wakes never write.
    """
    if is_unattended():
        return False
    from coding_v2.policy import permission_policy_for_mode

    return bool(permission_policy_for_mode(mode_label(mode)).modify_live_repo)


def evaluate_kind(kind: str) -> Optional[str]:
    """Single authorization evaluation shared by legacy gates and the gateway."""
    try:
        from agents.run_control import pin_revocation_block

        revoked = pin_revocation_block()
        if revoked:
            return revoked
    except Exception:
        pass
    k = (kind or "").strip().lower()
    if is_unattended() and k in UNATTENDED_BLOCKED_KINDS:
        return _UNATTENDED_MSG.format(kind=k.replace("_", " "))
    # Pinned unattended runs keep the ceiling even if the context var was cleared.
    try:
        from agents.run_control import current_execution_pin, pin_is_active

        pin = current_execution_pin()
        if pin_is_active(pin) and pin.get("unattended") and k in UNATTENDED_BLOCKED_KINDS:
            return _UNATTENDED_MSG.format(kind=k.replace("_", " "))
    except Exception:
        pass
    mode = parse_run_mode(mode_label())
    if k == "workspace_write" and harness_writes_enabled():
        return None
    if k == "host_exec":
        if readonly_host_exec_override() or harness_scripts_enabled():
            return None
        if run_mode_blocks_host_exec(mode):
            label = "run host code (IDE Run, tests, or scripts)"
            return _BLOCK_MSG[mode].format(kind=label)
        return None
    if run_mode_blocks_writes(mode) and k in WRITE_KINDS:
        return _BLOCK_MSG[mode].format(kind=k.replace("_", " "))
    return None


def assert_allowed(kind: str) -> Optional[str]:
    """Return an error string if this action is blocked, else None."""
    return evaluate_kind(kind)


def evaluate_action(
    action_id: str,
    *,
    idempotency_key: str = "",
    enforce_ledger: bool = False,
) -> Optional[str]:
    """Evaluate a fine-grained ontology ActionSpec; return error string if denied, else None."""
    from ontology.actions import authorize_action

    decision = authorize_action(
        action_id,
        source="execution_policy.evaluate_action",
        idempotency_key=idempotency_key,
        enforce_ledger=enforce_ledger,
    )
    return None if decision.allowed else (decision.reason or "Not authorized.")


def deny_if_blocked_legacy(kind: str) -> Optional[dict[str, Any]]:
    """Pre-gateway blocked payload (parity path when the feature flag is off)."""
    err = evaluate_kind(kind)
    if not err:
        return None
    payload = {
        "ok": False,
        "blocked": True,
        "run_mode": mode_label(),
        "error": err,
    }
    if is_unattended():
        payload["unattended"] = True
    return payload


def deny_if_blocked(kind: str) -> Optional[dict[str, Any]]:
    """Shim: gateway when product-on (default), else legacy parity path.

    Gateway on/off only changes payload shape and revocation typing. Authorization
    still runs through ``evaluate_kind`` (Ask/Plan/unattended ceilings unchanged).
    """
    try:
        from runtime.gateway import capability_gateway_enabled, check_effect

        if capability_gateway_enabled():
            return check_effect(kind, source="deny_if_blocked")
    except Exception:
        pass
    return deny_if_blocked_legacy(kind)


def force_hitl(kind: str = "write") -> bool:
    """Draft mode always requires approval for writes."""
    if run_mode_force_hitl(mode_label()) and (kind or "").strip().lower() in WRITE_KINDS | {"write", "high_impact"}:
        return True
    return False


def plan_mode_system_note() -> str:
    mode = parse_run_mode(mode_label())
    if mode == RunMode.ASK:
        return (
            "RUN MODE: ASK. Answer the question. Do not edit files, run shell, send email, or use the desktop. "
            "Reading files in the linked folder is allowed. When extracted text is attached, answer from that text. "
            "Do not say Ask mode blocks reading the disk. "
            "Market data lookups and web search (when Prometheus marks the turn) are allowed. New chats open in Ask."
        )
    if mode == RunMode.PLAN:
        return (
            "RUN MODE: PLAN ONLY. Describe the plan, files, and commands you would use. "
            "Do not claim you executed anything. Shell, desktop, email send, and file writes are blocked."
        )
    if mode == RunMode.ARCHITECT:
        return (
            "RUN MODE: ARCHITECT. Describe the change and save the proposal. "
            "Do not edit project files, run shell, send email, or use the desktop. "
            "The editor writes only after /editor."
        )
    if mode == RunMode.DRAFT:
        return (
            "RUN MODE: DRAFT. Propose actions and wait for confirmation. "
            "Do not send email, run destructive shell, or write files until the user confirms."
        )
    return ""


_MCP_TOOLS: ContextVar[Optional[frozenset[str]]] = ContextVar("prometheus_mcp_tools", default=None)


class mcp_tool_scope:
    """Limit nested plugin calls to a custom agent's tool list for this turn.

    ``tools is None`` means a normal turn: plugins follow the run mode only.
    A list is the agent's allow-list. Scheduled turns pass that list without mcp.
    """

    def __init__(self, tools: Optional[list]):
        self.tools = tools
        self._token = None

    def __enter__(self):
        if self.tools is None:
            allowed = None
        else:
            allowed = frozenset(
                str(item).strip().lower() for item in self.tools if str(item).strip()
            )
        self._token = _MCP_TOOLS.set(allowed)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._token is not None:
            _MCP_TOOLS.reset(self._token)
        return False


def evaluate_mcp_call() -> Optional[dict[str, Any]]:
    """Shared MCP authorization used by legacy mcp_call_block and the gateway."""
    if is_unattended():
        return {
            "ok": False,
            "blocked": True,
            "unattended": True,
            "error": _UNATTENDED_MSG.format(kind="call plugins"),
        }
    try:
        from agents.run_control import current_execution_pin, pin_is_active, pin_revocation_block

        revoked = pin_revocation_block()
        if revoked:
            return {"ok": False, "blocked": True, "error": revoked}
        pin = current_execution_pin()
        if pin_is_active(pin) and pin.get("unattended"):
            return {
                "ok": False,
                "blocked": True,
                "unattended": True,
                "error": _UNATTENDED_MSG.format(kind="call plugins"),
            }
    except Exception:
        pass
    mode = parse_run_mode(mode_label())
    if run_mode_blocks_writes(mode):
        return {
            "ok": False,
            "blocked": True,
            # Match call_mcp_tool's approval shape so callers that key on ``ask``
            # still see a refusal under Ask/Plan/Architect (CI default is Ask).
            "ask": True,
            "run_mode": mode.value,
            "error": _BLOCK_MSG[mode].format(kind="call plugins"),
        }
    allowed = _MCP_TOOLS.get()
    if allowed is not None and "mcp" not in allowed:
        return {
            "ok": False,
            "blocked": True,
            "error": "This agent does not have plugins enabled.",
        }
    return None


def mcp_call_block_legacy() -> Optional[dict[str, Any]]:
    return evaluate_mcp_call()


def mcp_call_block() -> Optional[dict[str, Any]]:
    """Ask, Plan, and Architect do not call plugins. A custom agent must list mcp."""
    try:
        from runtime.gateway import capability_gateway_enabled, check_mcp

        if capability_gateway_enabled():
            return check_mcp(source="mcp_call_block")
    except Exception:
        pass
    return mcp_call_block_legacy()


def gui_is_armed() -> bool:
    try:
        from config import is_desktop_armed

        return parse_desktop_arm("", armed=bool(is_desktop_armed())) == DesktopArm.ARMED
    except Exception:
        return False


def gui_policy_for_prompt() -> str:
    """Chat/supervisor must follow Settings → Screen control, not a blanket claim."""
    armed = gui_is_armed()
    mode = parse_run_mode(mode_label())
    if mode == RunMode.ASK:
        return (
            "GUI POLICY: Ask mode is on, so mouse and keyboard will not run. "
            "Do not claim you clicked."
        )
    if mode == RunMode.PLAN:
        return (
            "GUI POLICY: Plan mode is on, so mouse and keyboard will not run. "
            "Do not claim you clicked. Settings → Screen control must also be on to use the desktop agent."
        )
    if mode == RunMode.ARCHITECT:
        return (
            "GUI POLICY: Architect mode is on, so mouse and keyboard will not run. "
            "Do not claim you clicked."
        )
    if mode == RunMode.DRAFT:
        return (
            "GUI POLICY: Draft mode asks before mouse and keyboard run. "
            "Do not claim you clicked until the user confirms. "
            "Settings → Screen control must also be on."
        )
    if not armed:
        return (
            "GUI POLICY: Settings → Screen control is Off. "
            "You cannot see or click the user's screen this session. "
            "If they ask to click, play a site, or control the GUI, tell them to set "
            "Screen control on in Settings, then retry. "
            "Do not invent clicks, moves, or pretend you are driving the desktop."
        )
    confirm = ""
    try:
        from agents.hitl import needs_approval

        if needs_approval("write"):
            confirm = " The first desktop action waits for confirmation."
    except Exception:
        confirm = ""
    return (
        "GUI POLICY: Settings → Screen control is on. "
        "The desktop specialist can screenshot and click/type. "
        "Do not say you cannot see or interact with the screen. "
        "Unfinished desktop goals resume with that specialist, not a chat refusal."
        + confirm
    )
