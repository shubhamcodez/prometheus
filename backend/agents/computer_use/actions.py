"""Constrained motor primitives. Coordinates are OS mouse pixels after mapping."""
from __future__ import annotations

import sys
import time
from typing import Any, Optional

try:
    import pyautogui

    HAS_PYAUTOGUI = True
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.04
except ImportError:
    HAS_PYAUTOGUI = False
    pyautogui = None  # type: ignore


def _normalize_key(key: str) -> str:
    k = (key or "").strip().lower().replace("_", "").replace(" ", "")
    aliases = {
        "return": "enter",
        "escape": "esc",
        "del": "delete",
        "ins": "insert",
        "pgup": "pageup",
        "pgdn": "pagedown",
        "arrowdown": "down",
        "arrowup": "up",
        "arrowleft": "left",
        "arrowright": "right",
        "control": "ctrl",
        "option": "alt",
    }
    return aliases.get(k, k)


def _xy(action: dict[str, Any], *keys: str) -> Optional[tuple[int, int]]:
    if len(keys) == 2:
        x, y = action.get(keys[0]), action.get(keys[1])
    else:
        x, y = action.get("x"), action.get("y")
    if x is None or y is None:
        return None
    try:
        return int(round(float(x))), int(round(float(y)))
    except (TypeError, ValueError, OverflowError):
        return None


_POINTER_ACTS = frozenset(
    {"click", "double_click", "right_click", "type", "press", "scroll", "hotkey", "drag", "move"}
)


def _point_problem(action: dict[str, Any]) -> str | None:
    """A coordinate that is not a number, or that sits above or left of the screen."""
    for pair in (("x", "y"), ("x2", "y2")):
        raw_x, raw_y = action.get(pair[0]), action.get(pair[1])
        if raw_x is None or raw_y is None:
            continue
        try:
            x = float(raw_x)
            y = float(raw_y)
        except (TypeError, ValueError):
            return "That point is not a coordinate"
        if x != x or y != y or abs(x) == float("inf") or abs(y) == float("inf"):
            return "That point is not a coordinate"
        if x < 0 or y < 0:
            return "That point is off the screen"
    return None


def _pointer_block(act: str) -> Optional[str]:
    if act not in _POINTER_ACTS:
        return None
    from agents.execution_policy import assert_allowed
    from agents.hitl import desktop_input_approved, is_desktop_armed, needs_approval

    blocked = assert_allowed("desktop")
    if blocked:
        return blocked
    if not is_desktop_armed():
        return (
            "Desktop GUI control is not armed. Turn on **Allow GUI control** in Settings "
            "for this session, then retry."
        )
    if needs_approval("write") and not desktop_input_approved():
        return "Awaiting user confirmation before desktop input."
    return None


def execute_action(action: dict[str, Any]) -> Optional[str]:
    """Run one grounded action. Returns a result string or None for done."""
    act = (action.get("action") or "").strip().lower()
    if act in ("done", ""):
        return None
    if act in _POINTER_ACTS:
        problem = _point_problem(action)
        if problem:
            return problem
    held = _pointer_block(act)
    if held:
        return held
    if act == "note":
        return str(action.get("text") or action.get("description") or thought_or_empty(action))[:4000]
    if act == "analyze_chess":
        from .chess import analyze_position

        return analyze_position(action)
    if not HAS_PYAUTOGUI:
        return "pyautogui not installed; skipping execution"
    if act == "wait":
        sec = action.get("seconds")
        if sec is None:
            sec = action.get("scroll_amount") or 1
        try:
            t = max(0.15, min(8.0, float(sec)))
        except (TypeError, ValueError):
            t = 1.0
        time.sleep(t)
        return f"Waited {t:.1f}s"
    if act == "click":
        pt = _xy(action)
        if not pt:
            return "Click requires x and y"
        _modified_click(pt, "click", action.get("modifiers"))
        held = hotkey_names(action.get("modifiers")) if isinstance(action.get("modifiers"), list) else []
        suffix = f" with {'+'.join(held)}" if held else ""
        return f"Clicked at {pt}{suffix}"
    if act == "double_click":
        pt = _xy(action)
        if not pt:
            return "double_click requires x and y"
        _modified_click(pt, "double", action.get("modifiers"))
        return f"Double-clicked at {pt}"
    if act == "right_click":
        pt = _xy(action)
        if not pt:
            return "right_click requires x and y"
        _modified_click(pt, "right", action.get("modifiers"))
        return f"Right-clicked at {pt}"
    if act == "move":
        pt = _xy(action)
        if not pt:
            return "move requires x and y"
        pyautogui.moveTo(*pt, duration=0.12)
        return f"Moved cursor to {pt}"
    if act == "drag":
        a = _xy(action)
        b = _xy(action, "x2", "y2")
        if not a or not b:
            return "drag requires x,y and x2,y2"
        pyautogui.moveTo(*a, duration=0.08)
        pyautogui.dragTo(b[0], b[1], duration=0.22, button="left")
        return f"Dragged {a} → {b}"
    if act == "type":
        text = str(action.get("text") or "").strip()
        if not text:
            return "type requires text"
        point = _xy(action)
        if point:
            pyautogui.click(*point)
            if sys.platform == "darwin":
                pyautogui.hotkey("command", "a")
            else:
                pyautogui.hotkey("ctrl", "a")
        if any(ord(ch) > 127 for ch in text) or len(text) > 24:
            pasted = _paste_text(text)
            if pasted:
                return pasted
        pyautogui.write(text, interval=0.02)
        return f"Typed: {text}"
    if act == "press":
        key = action.get("key")
        if key is None or str(key).strip() == "":
            return 'press requires "key" (e.g. enter, tab, esc, space)'
        point = _xy(action)
        if point:
            pyautogui.click(*point)
        nk = _normalize_key(str(key))
        try:
            pyautogui.press(nk)
        except Exception as e:
            return f"press failed for key {nk!r}: {e}"
        return f"Pressed key: {nk}"
    if act == "scroll":
        amount = action.get("scroll_amount") or 3
        try:
            n = int(amount)
        except (TypeError, ValueError):
            n = 3
        n = max(-20, min(20, n))
        point = _xy(action)
        if point:
            pyautogui.moveTo(*point, duration=0.05)
        pyautogui.scroll(-n)
        return f"Scrolled {n}"
    if act == "hotkey":
        keys = action.get("keys")
        if not isinstance(keys, list) or not keys:
            return 'hotkey requires non-empty keys array, e.g. ["ctrl","t"]'
        normalized = hotkey_names(keys)
        if not normalized:
            return 'hotkey requires non-empty keys array, e.g. ["ctrl","t"]'
        point = _xy(action)
        if point:
            pyautogui.click(*point)
        pyautogui.hotkey(*normalized)
        return f"Hotkey: {'+'.join(normalized)}"
    return f"Unknown action: {act}"


def _paste_text(text: str) -> str | None:
    """Paste a long or non-ASCII string, then put the clipboard back."""
    try:
        import pyperclip
    except ImportError:
        return None
    try:
        try:
            prev = pyperclip.paste()
        except Exception:
            prev = ""
        pyperclip.copy(text)
        if sys.platform == "darwin":
            pyautogui.hotkey("command", "v")
        else:
            pyautogui.hotkey("ctrl", "v")
        time.sleep(0.05)
        try:
            pyperclip.copy(prev)
        except Exception:
            pass
    except Exception:
        return None
    return f"Pasted: {text[:80]}"


def hotkey_names(keys: list) -> list[str]:
    """Desktop chord names. Arrow Down and Control become down and ctrl."""
    normalized: list[str] = []
    for key in keys:
        name = _normalize_key(str(key))
        if not name:
            continue
        if name in ("cmd", "command", "meta"):
            name = "command" if sys.platform == "darwin" else "win"
        normalized.append(name)
    return normalized


def _modified_click(point: tuple[int, int], kind: str, modifiers) -> None:
    """Click while holding modifiers, then release those keys even if the click fails."""
    names = hotkey_names(modifiers) if isinstance(modifiers, list) else []
    held: list[str] = []
    try:
        for name in names:
            pyautogui.keyDown(name)
            held.append(name)
        if kind == "double":
            pyautogui.doubleClick(*point)
        elif kind == "right":
            pyautogui.rightClick(*point)
        else:
            pyautogui.click(*point)
    finally:
        for name in reversed(held):
            try:
                pyautogui.keyUp(name)
            except Exception:
                pass


def thought_or_empty(action: dict[str, Any]) -> str:
    return str(action.get("thought") or "")


def click_screen(x: int, y: int) -> str:
    return execute_action({"action": "click", "x": x, "y": y}) or f"Clicked at ({x}, {y})"


def drag_screen(x1: int, y1: int, x2: int, y2: int) -> str:
    return (
        execute_action({"action": "drag", "x": x1, "y": y1, "x2": x2, "y2": y2})
        or f"Dragged ({x1},{y1})→({x2},{y2})"
    )
