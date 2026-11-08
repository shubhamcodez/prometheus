"""Hard run-mode gates. Prompt instructions cannot bypass these."""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Optional

from config import get_run_mode
from agents.lifecycles.desktop import DesktopArm, parse_desktop_arm
from agents.lifecycles.mode import RunMode, parse_run_mode, run_mode_blocks_writes, run_mode_force_hitl

_HARNESS_WRITES: ContextVar[bool] = ContextVar("coding_harness_writes", default=False)

WRITE_KINDS = frozenset({"shell", "workspace_write", "google_write", "desktop", "browser"})

_BLOCK_MSG = {
    RunMode.ASK: "Ask mode is on — Prometheus will not {kind}. Switch to Agent to make changes.",
    RunMode.PLAN: "Plan mode is on — Prometheus will not {kind}. Switch to Draft or Agent to execute.",
    RunMode.ARCHITECT: "Architect mode is on — Prometheus will not {kind}. Switch to Draft or Agent to execute.",
    RunMode.DRAFT: "Draft mode is on — {kind} needs your confirmation first.",
}


def mode_label(mode: Optional[str] = None) -> str:
    return parse_run_mode(mode or get_run_mode() or RunMode.AGENT, default=RunMode.AGENT).value


def harness_writes_enabled() -> bool:
    return bool(_HARNESS_WRITES.get())


class harness_write_scope:
    """Coding mode may write the linked folder while Ask is still the chat default."""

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


def coding_harness_may_write(mode: Optional[str] = None) -> bool:
    """Ask and Agent apply coding-harness edits. Plan, Architect, and Draft do not."""
    return parse_run_mode(mode_label(mode)) in (RunMode.ASK, RunMode.AGENT)


def assert_allowed(kind: str) -> Optional[str]:
    """Return an error string if this action is blocked, else None."""
    mode = parse_run_mode(mode_label())
    k = (kind or "").strip().lower()
    if k == "workspace_write" and harness_writes_enabled():
        return None
    if run_mode_blocks_writes(mode) and k in WRITE_KINDS:
        return _BLOCK_MSG[mode].format(kind=k.replace("_", " "))
    return None


def deny_if_blocked(kind: str) -> Optional[dict[str, Any]]:
    err = assert_allowed(kind)
    if not err:
        return None
    return {
        "ok": False,
        "blocked": True,
        "run_mode": mode_label(),
        "error": err,
    }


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


def mcp_call_block() -> Optional[dict[str, Any]]:
    """Ask, Plan, and Architect do not call plugins. A custom agent must list mcp."""
    mode = parse_run_mode(mode_label())
    if run_mode_blocks_writes(mode):
        return {
            "ok": False,
            "blocked": True,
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


def gui_is_armed() -> bool:
    try:
        from config import is_desktop_armed

        return parse_desktop_arm(armed=bool(is_desktop_armed())) == DesktopArm.ARMED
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
