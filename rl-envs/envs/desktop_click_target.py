"""Thin desktop click-target env (computer-use action schema, no OSWorld).

Default mode is an in-memory panel: observations list labeled hit-boxes;
actions are Prometheus desktop JSON (``click`` / ``type`` / ``press`` / ``done``).
No mss, no pyautogui, no Armed flag — safe for CI.

Optional ``live=True`` opens a tiny Tk window so a real ``computer_use`` loop
can be aimed at it. Live mode needs Settings → Desktop GUI control = Armed
and will refuse pointer actions the same way the product does when disarmed.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


@dataclass(frozen=True)
class HitBox:
    name: str
    x: int
    y: int
    w: int
    h: int

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


class DesktopClickTarget:
    """Fixed UI: type a code into a field, then click Confirm."""

    ACTIONS = ("click", "type", "press", "done", "wait", "move", "note")

    def __init__(
        self,
        *,
        code: str = "OK-42",
        step_penalty: float = -0.04,
        success_reward: float = 1.0,
        max_steps: int = 8,
        live: bool = False,
    ) -> None:
        self.code = str(code or "OK-42")
        self.step_penalty = float(step_penalty)
        self.success_reward = float(success_reward)
        self.max_steps = int(max_steps)
        self.live = bool(live)
        self._field = HitBox("code_field", 40, 40, 220, 36)
        self._button = HitBox("confirm", 40, 100, 120, 40)
        self._focus = "code_field"
        self._typed = ""
        self._confirmed = False
        self._steps = 0
        self._done = False
        self._tk = None
        self.reset()

    @property
    def goal(self) -> str:
        return (
            f"In the Prometheus click-target window, type {self.code} into the code "
            "field and click Confirm."
        )

    def reset(self) -> dict[str, Any]:
        self._focus = "code_field"
        self._typed = ""
        self._confirmed = False
        self._steps = 0
        self._done = False
        if self.live:
            self._open_live()
        return self.observe()

    def observe(self) -> dict[str, Any]:
        return {
            "task_id": "desktop-click-target",
            "goal": self.goal,
            "kind": "desktop_click_target",
            "live": self.live,
            "focus": self._focus,
            "typed": self._typed,
            "confirmed": self._confirmed,
            "steps": self._steps,
            "max_steps": self.max_steps,
            "elements": [
                {
                    "name": self._field.name,
                    "role": "textbox",
                    "x": self._field.x,
                    "y": self._field.y,
                    "w": self._field.w,
                    "h": self._field.h,
                    "value": self._typed,
                },
                {
                    "name": self._button.name,
                    "role": "button",
                    "x": self._button.x,
                    "y": self._button.y,
                    "w": self._button.w,
                    "h": self._button.h,
                    "label": "Confirm",
                },
            ],
            "snapshot": self._snapshot_text(),
            "success": self.succeeded(),
        }

    def _snapshot_text(self) -> str:
        lines = [
            "DESKTOP CLICK TARGET (simulated panel unless live=True).",
            f"GOAL: {self.goal}",
            f"FOCUS: {self._focus}",
            "ELEMENTS:",
            (
                f'[1] textbox "code_field" value="{self._typed}" '
                f"box={self._field.x},{self._field.y},{self._field.w},{self._field.h}"
            ),
            (
                f'[2] button "Confirm" '
                f"box={self._button.x},{self._button.y},{self._button.w},{self._button.h}"
            ),
        ]
        return "\n".join(lines)

    def succeeded(self) -> bool:
        return self._confirmed and self._typed.strip() == self.code

    def score(self) -> float:
        return 1.0 if self.succeeded() else 0.0

    def step(self, action: dict[str, Any] | None) -> tuple[dict[str, Any], float, bool]:
        if self._done:
            return self.observe(), 0.0, True
        self._steps += 1
        act = str((action or {}).get("action") or "").strip().lower()
        if act in {"", "done"}:
            self._done = True
            reward = self.success_reward if self.succeeded() else self.step_penalty
            return self.observe(), reward, True

        if self.live:
            result = self._live_step(action or {})
            if result:
                # Live path still tracks success from the in-memory twin when possible.
                pass
        else:
            self._sim_step(action or {})

        won = self.succeeded()
        hit_cap = self._steps >= self.max_steps
        self._done = won or hit_cap
        reward = self.success_reward if won else self.step_penalty
        return self.observe(), reward, self._done

    def _sim_step(self, action: dict[str, Any]) -> None:
        act = str(action.get("action") or "").strip().lower()
        if act in {"click", "double_click", "move"}:
            try:
                x = float(action.get("x"))
                y = float(action.get("y"))
            except (TypeError, ValueError):
                return
            if self._field.contains(x, y):
                self._focus = "code_field"
            elif self._button.contains(x, y):
                self._focus = "confirm"
                if act.startswith("click") and self._typed.strip() == self.code:
                    self._confirmed = True
            return
        if act == "type":
            text = str(action.get("text") or "")
            if self._focus != "code_field":
                # Click-through: type with coordinates focuses the field first.
                try:
                    x = float(action["x"])
                    y = float(action["y"])
                except (KeyError, TypeError, ValueError):
                    x = y = None
                if x is not None and self._field.contains(x, y):
                    self._focus = "code_field"
            if self._focus == "code_field":
                self._typed = text
            return
        if act == "press":
            key = str(action.get("key") or "").strip().lower()
            if key in {"enter", "return"} and self._focus == "confirm":
                if self._typed.strip() == self.code:
                    self._confirmed = True
            return

    def _open_live(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            self.live = False
            return
        if self._tk is not None:
            try:
                self._tk.destroy()
            except Exception:
                pass
        root = tk.Tk()
        root.title("Prometheus click target")
        root.geometry("320x200+80+80")
        root.attributes("-topmost", True)
        tk.Label(root, text=f"Type {self.code} then Confirm").pack(pady=8)
        entry = tk.Entry(root, width=28)
        entry.pack(pady=4)
        entry.focus_set()

        def _confirm() -> None:
            self._typed = entry.get()
            if self._typed.strip() == self.code:
                self._confirmed = True
                status.config(text="Confirmed")
            else:
                status.config(text="Wrong code")

        tk.Button(root, text="Confirm", command=_confirm, width=14).pack(pady=8)
        status = tk.Label(root, text="")
        status.pack()
        self._tk = root
        root.update()

    def _live_step(self, action: dict[str, Any]) -> Optional[str]:
        """Forward one action through Prometheus desktop motors when Armed."""
        if self._tk is not None:
            try:
                self._tk.update()
            except Exception:
                pass
        try:
            from agents.computer_use.actions import execute_action
        except Exception as exc:
            return f"computer_use unavailable: {exc}"
        # Mirror typed/confirm state from the live widgets when possible.
        try:
            for child in self._tk.winfo_children():
                if child.winfo_class() == "Entry":
                    self._typed = child.get()
        except Exception:
            pass
        return execute_action(action)

    def close(self) -> None:
        if self._tk is not None:
            try:
                self._tk.destroy()
            except Exception:
                pass
            self._tk = None
