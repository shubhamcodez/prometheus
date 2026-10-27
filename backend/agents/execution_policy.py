"""Hard run-mode gates. Prompt instructions cannot bypass these."""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Optional

from config import get_run_mode

_HARNESS_WRITES: ContextVar[bool] = ContextVar("coding_harness_writes", default=False)

WRITE_KINDS = frozenset({"shell", "workspace_write", "google_write", "desktop", "browser"})

_BLOCK_MSG = {
    "ask": "Ask mode is on — Prometheus will not {kind}. Switch to Agent to make changes.",
    "plan": "Plan mode is on — Prometheus will not {kind}. Switch to Draft or Agent to execute.",
    "architect": "Architect mode is on — Prometheus will not {kind}. Switch to Draft or Agent to execute.",
    "draft": "Draft mode is on — {kind} needs your confirmation first.",
}


def mode_label(mode: Optional[str] = None) -> str:
    return (mode or get_run_mode() or "agent").strip().lower()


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
    return mode_label(mode) in ("ask", "agent")


def assert_allowed(kind: str) -> Optional[str]:
    """Return an error string if this action is blocked, else None."""
    mode = mode_label()
    k = (kind or "").strip().lower()
    if k == "workspace_write" and harness_writes_enabled():
        return None
    if mode in ("ask", "plan", "architect") and k in WRITE_KINDS:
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
    if mode_label() == "draft" and (kind or "").strip().lower() in WRITE_KINDS | {"write", "high_impact"}:
        return True
    return False


def plan_mode_system_note() -> str:
    mode = mode_label()
    if mode == "ask":
        return (
            "RUN MODE: ASK. Answer the question. Do not edit files, run shell, send email, or use the desktop. "
            "Reading files in the linked folder is allowed. When extracted text is attached, answer from that text. "
            "Do not say Ask mode blocks reading the disk. "
            "Market data lookups and web search (when Prometheus marks the turn) are allowed. New chats open in Ask."
        )
    if mode == "plan":
        return (
            "RUN MODE: PLAN ONLY. Describe the plan, files, and commands you would use. "
            "Do not claim you executed anything. Shell, desktop, email send, and file writes are blocked."
        )
    if mode == "architect":
        return (
            "RUN MODE: ARCHITECT. Describe the change and save the proposal. "
            "Do not edit project files, run shell, send email, or use the desktop. "
            "The editor writes only after /editor."
        )
    if mode == "draft":
        return (
            "RUN MODE: DRAFT. Propose actions and wait for confirmation. "
            "Do not send email, run destructive shell, or write files until the user confirms."
        )
    return ""


def gui_is_armed() -> bool:
    try:
        from config import is_desktop_armed

        return bool(is_desktop_armed())
    except Exception:
        return False


def gui_policy_for_prompt() -> str:
    """Chat/supervisor must follow Settings → Desktop GUI control, not a blanket claim."""
    armed = gui_is_armed()
    mode = mode_label()
    if mode == "ask":
        return (
            "GUI POLICY: Ask mode is on, so mouse and keyboard will not run. "
            "Do not claim you clicked."
        )
    if mode == "plan":
        return (
            "GUI POLICY: Plan mode is on, so mouse and keyboard will not run. "
            "Do not claim you clicked. Settings → Desktop GUI control must also be Armed to use the desktop agent."
        )
    if mode == "architect":
        return (
            "GUI POLICY: Architect mode is on, so mouse and keyboard will not run. "
            "Do not claim you clicked."
        )
    if mode == "draft":
        return (
            "GUI POLICY: Draft mode asks before mouse and keyboard run. "
            "Do not claim you clicked until the user confirms. "
            "Settings → Desktop GUI control must also be Armed."
        )
    if not armed:
        return (
            "GUI POLICY: Settings → Desktop GUI control is Off. "
            "You cannot see or click the user's screen this session. "
            "If they ask to click, play a site, or control the GUI, tell them to set "
            "Desktop GUI control to Armed in Settings, then retry. "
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
        "GUI POLICY: Settings → Desktop GUI control is Armed. "
        "The desktop specialist can screenshot and click/type. "
        "Do not say you cannot see or interact with the screen. "
        "Unfinished desktop goals resume with that specialist, not a chat refusal."
        + confirm
    )
