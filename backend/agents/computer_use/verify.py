"""Action-effect verification without another LLM call.

F14: a readable screen-hash change alone is never verified progress.
Progress requires a task-relevant state change (or an explicit marker),
not pixels alone. Screenshot-only deltas classify as non-progress.
"""
from __future__ import annotations

import base64
import sys
import time
from dataclasses import dataclass
from typing import Optional

from .perception import capture_screen, hashes_close, vision_from_shot

# Verify kinds (deterministic; no LLM).
NO_CHANGE = "no_change"
PIXEL_CHANGE_ONLY = "pixel_change_only"
TASK_PROGRESS = "task_progress"
STABLE = "stable"


@dataclass(frozen=True)
class TaskState:
    """Cheap OS/app identity used for task-relevant verify (not pixels)."""

    focus_key: str = ""
    markers: tuple[str, ...] = ()

    def fingerprint(self) -> str:
        parts: list[str] = []
        key = (self.focus_key or "").strip()
        if key:
            parts.append(f"focus={key}")
        if self.markers:
            parts.append("markers=" + "|".join(self.markers))
        return "\n".join(parts)

    def differs(self, other: Optional["TaskState"]) -> bool:
        if other is None:
            return False
        a, b = self.fingerprint(), other.fingerprint()
        return bool(a and b and a != b)


@dataclass(frozen=True)
class VerifyResult:
    """Outcome of post-action verification."""

    kind: str
    pixel_changed: bool
    task_changed: bool
    verified_progress: bool
    note: str = ""

    @property
    def is_miss(self) -> bool:
        """True when a visual effect was expected but neither pixels nor task state moved."""
        return self.kind == NO_CHANGE


def read_task_state(*, markers: Optional[tuple[str, ...] | list[str]] = None) -> TaskState:
    """Foreground window identity when the OS exposes it; empty if unavailable."""
    marks = tuple(str(m) for m in (markers or ()) if str(m).strip())
    focus = _foreground_focus_key()
    return TaskState(focus_key=focus, markers=marks)


def _foreground_focus_key() -> str:
    try:
        if sys.platform == "win32":
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = int(user32.GetForegroundWindow() or 0)
            if not hwnd:
                return ""
            length = int(user32.GetWindowTextLengthW(hwnd) or 0)
            buf = ctypes.create_unicode_buffer(max(1, length + 1))
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = (buf.value or "").strip()
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return f"win:{hwnd}:pid={int(pid.value)}:{title}"[:240]
        if sys.platform == "darwin":
            import subprocess

            script = (
                'tell application "System Events" to get '
                "{name, unix id} of first application process whose frontmost is true"
            )
            raw = subprocess.check_output(
                ["osascript", "-e", script],
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                text=True,
            ).strip()
            return f"mac:{raw}"[:240] if raw else ""
    except Exception:
        return ""
    return ""


def after_action_hash(*, settle_sec: float = 0.35) -> tuple[str, object, str]:
    time.sleep(max(0.05, settle_sec))
    shot = capture_screen()
    vis, _w, _h, _sx, _sy, digest = vision_from_shot(shot)
    return digest, shot, base64.b64encode(vis).decode("ascii")


def after_action_verify(
    *,
    settle_sec: float = 0.35,
    before_hash: Optional[str] = None,
    before_state: Optional[TaskState] = None,
    expect_change: bool = True,
    markers: Optional[tuple[str, ...] | list[str]] = None,
) -> tuple[VerifyResult, str, object, str, TaskState]:
    """Settle, capture, and classify. Returns result, digest, shot, preview, after_state."""
    digest, shot, preview = after_action_hash(settle_sec=settle_sec)
    after_state = read_task_state(markers=markers)
    result = classify_verify(
        before_hash=before_hash,
        after_hash=digest,
        before_state=before_state,
        after_state=after_state,
        expect_change=expect_change,
    )
    return result, digest, shot, preview, after_state


def classify_verify(
    *,
    before_hash: Optional[str],
    after_hash: Optional[str],
    before_state: Optional[TaskState] = None,
    after_state: Optional[TaskState] = None,
    expect_change: bool = True,
) -> VerifyResult:
    """Classify post-action evidence.

    Pixel hash alone never yields verified_progress (F14 / TC-0281).
    """
    have_hashes = bool(before_hash and after_hash)
    same_pixels = hashes_close(before_hash, after_hash) if have_hashes else True
    pixel_changed = have_hashes and not same_pixels
    task_changed = bool(before_state and after_state and before_state.differs(after_state))

    if task_changed:
        return VerifyResult(
            kind=TASK_PROGRESS,
            pixel_changed=pixel_changed,
            task_changed=True,
            verified_progress=True,
            note="task-relevant state changed",
        )

    if not expect_change:
        if pixel_changed:
            return VerifyResult(
                kind=PIXEL_CHANGE_ONLY,
                pixel_changed=True,
                task_changed=False,
                verified_progress=False,
                note="pixels changed without task-relevant evidence",
            )
        return VerifyResult(
            kind=STABLE,
            pixel_changed=False,
            task_changed=False,
            verified_progress=False,
            note="stable as expected",
        )

    if not pixel_changed:
        return VerifyResult(
            kind=NO_CHANGE,
            pixel_changed=False,
            task_changed=False,
            verified_progress=False,
            note="no visible or task-relevant change",
        )

    return VerifyResult(
        kind=PIXEL_CHANGE_ONLY,
        pixel_changed=True,
        task_changed=False,
        verified_progress=False,
        note="pixels changed without task-relevant evidence",
    )


def effect_happened(
    before: Optional[str],
    after: Optional[str],
    *,
    expect_change: bool,
    before_state: Optional[TaskState] = None,
    after_state: Optional[TaskState] = None,
) -> bool:
    """True only for verified task progress (or stable when no change expected).

    A screen-hash delta alone is not an effect (F14).
    """
    result = classify_verify(
        before_hash=before,
        after_hash=after,
        before_state=before_state,
        after_state=after_state,
        expect_change=expect_change,
    )
    if expect_change:
        return result.verified_progress
    return result.kind == STABLE


def expects_visual_change(action: str) -> bool:
    return (action or "").lower() in {
        "click",
        "double_click",
        "right_click",
        "type",
        "press",
        "hotkey",
        "scroll",
        "drag",
    }


def landmark_markers(landmarks: Optional[dict] = None) -> tuple[str, ...]:
    """Stable marker strings from working-memory landmarks."""
    if not landmarks:
        return ()
    items = []
    for key in sorted(landmarks.keys())[:8]:
        items.append(f"{key}={landmarks[key]}")
    return tuple(items)
