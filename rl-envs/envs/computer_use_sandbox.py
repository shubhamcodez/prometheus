"""Gymnasium-style wrapper around Prometheus ``sandbox://`` browser tasks.

No Docker, no Playwright, no model. Observations are text snapshots with
element refs; actions are the same browser JSON dicts the product loop uses.
Success is scored from page state (booking confirmation, help desk, docs).
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(__file__).resolve().parents[1]
_REPO = _ROOT.parent
_BACKEND = _REPO / "backend"
_DATA = _ROOT / "data" / "computer-use-lite.jsonl"

if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


@dataclass(frozen=True)
class TaskSpec:
    id: str
    goal: str
    success: str
    max_steps: int = 12
    kind: str = "browser_sandbox"
    notes: str = ""


def load_tasks(path: Optional[Path] = None) -> list[TaskSpec]:
    """Load the lite task catalog. Missing file → built-in defaults."""
    source = Path(path) if path else _DATA
    if not source.is_file():
        return list(_DEFAULT_TASKS)
    out: list[TaskSpec] = []
    for line in source.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            continue
        out.append(
            TaskSpec(
                id=str(row.get("id") or f"task-{len(out)+1}"),
                goal=str(row.get("goal") or ""),
                success=str(row.get("success") or "booked"),
                max_steps=int(row.get("max_steps") or 12),
                kind=str(row.get("kind") or "browser_sandbox"),
                notes=str(row.get("notes") or ""),
            )
        )
    return out or list(_DEFAULT_TASKS)


_DEFAULT_TASKS = (
    TaskSpec(
        id="book-sfo-jfk",
        goal="Book a flight from SFO to JFK on 2026-11-02 for Ada Lovelace ada@example.com",
        success="booked",
        max_steps=12,
        notes="Full booking on sandbox:// with fare rules and passenger form.",
    ),
    TaskSpec(
        id="help-desk-hours",
        goal="Find the help desk hours",
        success="help",
        max_steps=6,
        notes="Directory → Help desk.",
    ),
    TaskSpec(
        id="open-docs",
        goal="Open the Docs page on the practice site",
        success="docs",
        max_steps=6,
        notes="Directory → Docs.",
    ),
)


class ComputerUseSandbox:
    """One browser-sandbox episode. Matches the local GridWorld reset/step shape."""

    ACTIONS = ("browser_batch",)  # free-form action dicts, not discrete indices

    def __init__(
        self,
        task: TaskSpec | str | dict[str, Any] | None = None,
        *,
        step_penalty: float = -0.04,
        success_reward: float = 1.0,
    ) -> None:
        self.step_penalty = float(step_penalty)
        self.success_reward = float(success_reward)
        self.task = self._coerce_task(task)
        self._session = None
        self._steps = 0
        self._done = False
        self._last_results: list[str] = []
        self.reset()

    @staticmethod
    def _coerce_task(task: TaskSpec | str | dict[str, Any] | None) -> TaskSpec:
        if isinstance(task, TaskSpec):
            return task
        catalog = {row.id: row for row in load_tasks()}
        if task is None:
            return catalog.get("book-sfo-jfk") or _DEFAULT_TASKS[0]
        if isinstance(task, str):
            if task in catalog:
                return catalog[task]
            return TaskSpec(id="custom", goal=task, success="booked")
        return TaskSpec(
            id=str(task.get("id") or "custom"),
            goal=str(task.get("goal") or ""),
            success=str(task.get("success") or "booked"),
            max_steps=int(task.get("max_steps") or 12),
            kind=str(task.get("kind") or "browser_sandbox"),
            notes=str(task.get("notes") or ""),
        )

    def reset(self, task: TaskSpec | str | dict[str, Any] | None = None) -> dict[str, Any]:
        from agents.browser_use.sandbox import SandboxSession

        if task is not None:
            self.task = self._coerce_task(task)
        self._session = SandboxSession()
        self._steps = 0
        self._done = False
        self._last_results = []
        return self.observe()

    def observe(self) -> dict[str, Any]:
        snap = self._session.snapshot()
        return {
            "task_id": self.task.id,
            "goal": self.task.goal,
            "url": snap.url,
            "title": snap.title,
            "version": snap.version,
            "snapshot": snap.text(limit=8000),
            "page": self._session.page,
            "steps": self._steps,
            "max_steps": self.task.max_steps,
            "success": self.succeeded(),
        }

    def succeeded(self) -> bool:
        session = self._session
        if session is None:
            return False
        kind = (self.task.success or "").strip().lower()
        if kind in {"booked", "book", "confirmation"}:
            return bool(session.confirmation) and session.page == "done"
        if kind in {"help", "help_desk", "hours"}:
            text = session.snapshot().text(limit=2000).lower()
            return session.page == "help" and "weekdays 9 to 5" in text
        if kind in {"docs", "documentation"}:
            return session.page == "docs"
        if kind.startswith("page:"):
            return session.page == kind.split(":", 1)[1].strip()
        return False

    def score(self) -> float:
        """Binary success for the current episode (1.0 / 0.0)."""
        return 1.0 if self.succeeded() else 0.0

    def step(
        self,
        action: dict[str, Any] | list[dict[str, Any]] | None,
        *,
        allow_high_impact: bool = False,
    ) -> tuple[dict[str, Any], float, bool]:
        """Apply one browser action or a batch. Returns ``(obs, reward, done)``."""
        from agents.browser_use.actions import apply_actions

        if self._done:
            return self.observe(), 0.0, True

        self._steps += 1
        actions = self._normalize_actions(action)
        if not actions:
            reward = self.step_penalty
            done = self._steps >= self.task.max_steps
            self._done = done
            return self.observe(), reward, done

        if len(actions) == 1 and str(actions[0].get("action") or "").lower() in {"", "done"}:
            self._done = True
            reward = self.success_reward if self.succeeded() else self.step_penalty
            return self.observe(), reward, True

        self._last_results = [
            str(item) for item in apply_actions(self._session, actions, allow_high_impact=allow_high_impact)
        ]
        won = self.succeeded()
        hit_cap = self._steps >= self.task.max_steps
        self._done = won or hit_cap
        reward = self.success_reward if won else self.step_penalty
        obs = self.observe()
        obs["last_results"] = list(self._last_results)
        return obs, reward, self._done

    @staticmethod
    def _normalize_actions(
        action: dict[str, Any] | list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        if action is None:
            return []
        if isinstance(action, list):
            return [a for a in action if isinstance(a, dict)]
        if not isinstance(action, dict):
            return []
        nested = action.get("actions")
        if isinstance(nested, list):
            return [a for a in nested if isinstance(a, dict)]
        return [action]

    def run_scripted(self) -> dict[str, Any]:
        """Drive one episode with the product's scripted sandbox traveler."""
        from agents.browser_use.loop import run_browser_loop
        from agents.browser_use.sandbox import scripted_planner

        self.reset()
        max_steps = self.task.max_steps
        reward_total = 0.0

        def _on_step(step, note, kind, desc, result, done, screenshot_base64=None):
            nonlocal reward_total
            self._steps = int(step)
            if done and self.succeeded():
                reward_total = self.success_reward + self.step_penalty * max(0, step - 1)
            else:
                reward_total += self.step_penalty

        trace = run_browser_loop(
            self.task.goal,
            self._session,
            planner=scripted_planner,
            max_steps=max_steps,
            on_step=_on_step,
        )
        self._done = True
        if self.succeeded() and reward_total <= 0:
            # Scripted path may mark done without per-step accounting; score from success.
            reward_total = self.success_reward + self.step_penalty * max(0, self._steps - 1)
        return {
            "task_id": self.task.id,
            "success": self.succeeded(),
            "score": self.score(),
            "steps": self._steps,
            "return": reward_total,
            "trace": trace,
            "obs": self.observe(),
        }
