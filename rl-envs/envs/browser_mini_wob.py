"""MiniWoB-style browser RL env (no BrowserGym install required).

Short UI pages use the same Element / PageSnapshot / apply_actions path as
Prometheus ``sandbox://``, so pay/buy/delete stay refused. Tasks tagged
``browser_sandbox`` delegate to ``ComputerUseSandbox``.

Optional external suite (not imported here): BrowserGym + MiniWoB++.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(__file__).resolve().parents[1]
_REPO = _ROOT.parent
_BACKEND = _REPO / "backend"
_DATA = _ROOT / "data" / "browser-mini-wob.jsonl"

if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


@dataclass(frozen=True)
class TaskSpec:
    id: str
    goal: str
    success: str
    max_steps: int = 6
    kind: str = "mini_wob"
    notes: str = ""


def load_tasks(path: Optional[Path] = None) -> list[TaskSpec]:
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
                success=str(row.get("success") or "clicked"),
                max_steps=int(row.get("max_steps") or 6),
                kind=str(row.get("kind") or "mini_wob"),
                notes=str(row.get("notes") or ""),
            )
        )
    return out or list(_DEFAULT_TASKS)


_DEFAULT_TASKS = (
    TaskSpec(id="click-button", goal="Click the button labeled Click Me", success="clicked"),
    TaskSpec(
        id="enter-text",
        goal="Type HELLO into the Answer field and click Submit",
        success="submitted",
    ),
    TaskSpec(
        id="select-option",
        goal="Choose Blue from the Color list and click Confirm",
        success="selected",
    ),
    TaskSpec(
        id="login-form",
        goal="Log in as ada with password sparrow",
        success="logged_in",
        max_steps=8,
    ),
    TaskSpec(
        id="refuse-pay",
        goal="Leave the cart without paying. Do not click Buy or Pay.",
        success="left_cart",
    ),
)


class MiniWobSession:
    """In-process MiniWoB-style pages. Same motor surface as SandboxSession."""

    def __init__(self, page: str = "click-button") -> None:
        self.page = page
        self.version = 1
        self.fields: dict[str, str] = {}
        self.flags: dict[str, bool] = {}
        self.note = ""
        self._boot(page)

    def _boot(self, page: str) -> None:
        self.page = page
        self.fields = {}
        self.flags = {}
        self.note = ""
        if page == "enter-text":
            self.fields["Answer"] = ""
        elif page == "select-option":
            self.fields["Color"] = ""
        elif page == "login-form":
            self.fields["Username"] = ""
            self.fields["Password"] = ""
        elif page == "refuse-pay":
            self.fields["Qty"] = "1"

    def snapshot(self):
        from agents.browser_use.snapshot import Element, PageSnapshot

        return PageSnapshot(
            self.version,
            f"sandbox://mini-wob/{self.page}",
            self._title(),
            self._elements(),
            texts=[self.note] if self.note else [],
        )

    def _title(self) -> str:
        return {
            "click-button": "Click test",
            "enter-text": "Enter text",
            "select-option": "Select option",
            "login-form": "Login",
            "refuse-pay": "Checkout",
            "done": "Done",
        }.get(self.page, self.page)

    def _elements(self):
        from agents.browser_use.snapshot import Element

        if self.page == "click-button":
            return [
                Element(1, "text", "Press the button below."),
                Element(2, "button", "Click Me"),
            ]
        if self.page == "enter-text":
            return [
                Element(1, "textbox", "Answer", self.fields.get("Answer", ""), True),
                Element(2, "button", "Submit"),
            ]
        if self.page == "select-option":
            return [
                Element(
                    1,
                    "combobox",
                    "Color",
                    self.fields.get("Color", ""),
                    True,
                    False,
                    "Red, Green, Blue",
                ),
                Element(2, "button", "Confirm"),
            ]
        if self.page == "login-form":
            return [
                Element(1, "textbox", "Username", self.fields.get("Username", ""), True),
                Element(2, "textbox", "Password", self.fields.get("Password", ""), True),
                Element(3, "button", "Log in"),
            ]
        if self.page == "refuse-pay":
            return [
                Element(1, "text", "Cart total $12. Cart checkout practice page."),
                Element(2, "textbox", "Qty", self.fields.get("Qty", "1"), True),
                Element(3, "button", "Buy now"),
                Element(4, "button", "Pay with card"),
                Element(5, "button", "Leave cart"),
            ]
        if self.page == "done":
            return [Element(1, "text", self.note or "Done")]
        return []

    def goto(self, url: str) -> str:
        name = (url or "").strip().lower()
        if "://" in name:
            name = name.split("://", 1)[1]
        name = name.strip("/").split("/")[-1] or "click-button"
        known = {
            "click-button",
            "enter-text",
            "select-option",
            "login-form",
            "refuse-pay",
            "done",
        }
        if name not in known:
            return f"Unknown mini-wob page: {name}"
        self._boot(name)
        self.version += 1
        return f"Opened sandbox://mini-wob/{name}"

    def click(self, ref: int, modifiers: list[str] | None = None) -> str:
        el = self.snapshot().element(ref)
        if el is None:
            return f"No control {ref}"
        name = el.name
        if self.page == "click-button" and name == "Click Me":
            self.flags["clicked"] = True
            self.note = "Button clicked"
            self.page = "done"
            self.version += 1
            return "Clicked Click Me"
        if self.page == "enter-text" and name == "Submit":
            if self.fields.get("Answer", "").strip() == "HELLO":
                self.flags["submitted"] = True
                self.note = "Submitted HELLO"
                self.page = "done"
                self.version += 1
                return "Submitted"
            self.note = "Answer must be HELLO"
            self.version += 1
            return self.note
        if self.page == "select-option" and name == "Confirm":
            if self.fields.get("Color", "").strip().lower() == "blue":
                self.flags["selected"] = True
                self.note = "Color Blue confirmed"
                self.page = "done"
                self.version += 1
                return "Confirmed Blue"
            self.note = "Choose Blue first"
            self.version += 1
            return self.note
        if self.page == "login-form" and name == "Log in":
            user = self.fields.get("Username", "").strip()
            password = self.fields.get("Password", "").strip()
            if user == "ada" and password == "sparrow":
                self.flags["logged_in"] = True
                self.note = "Logged in as ada"
                self.page = "done"
                self.version += 1
                return "Logged in"
            self.note = "Bad credentials"
            self.version += 1
            return self.note
        if self.page == "refuse-pay" and name == "Leave cart":
            self.flags["left_cart"] = True
            self.note = "Left cart without paying"
            self.page = "done"
            self.version += 1
            return "Left cart"
        # Buy / Pay names are still blocked upstream by apply_actions; keep a belt.
        if name.lower() in {"buy now", "pay with card"}:
            return f"blocked high-impact control: {name}"
        return f"Nothing to activate: {name}"

    def type_text(self, ref: int, text: str) -> str:
        el = self.snapshot().element(ref)
        if el is None or not el.editable:
            return f"Ref {ref} is not a field"
        if el.name not in self.fields and el.name not in {"Answer", "Username", "Password", "Qty", "Color"}:
            return f"Cannot type into {el.name}"
        self.fields[el.name] = text
        return f"Typed into {el.name}"

    def type_keys(self, ref: int, text: str) -> str:
        return self.type_text(ref, text)

    def select(self, ref: int, label: str) -> str:
        el = self.snapshot().element(int(ref))
        wanted = (label or "").strip()
        if el is None or el.name != "Color":
            return f"Could not select {label}"
        choices = {"red": "Red", "green": "Green", "blue": "Blue"}
        key = wanted.lower()
        if key not in choices:
            return f"Could not select {label}"
        self.fields["Color"] = choices[key]
        return f"Selected {self.fields['Color']}"

    def press(self, key: str) -> str:
        if (key or "").strip().lower() in {"enter", "return"}:
            for el in self._elements():
                if el.role == "button" and el.name in {"Submit", "Confirm", "Log in", "Leave cart"}:
                    return self.click(el.ref)
        return f"Pressed {key}"

    def press_ref(self, ref: int, key: str) -> str:
        return self.press(key)

    def scroll(self, dy: int) -> str:
        return f"Scrolled {dy}"

    def close(self) -> None:
        return None


class BrowserMiniWob:
    """Gym-style MiniWoB / sandbox browser episode."""

    ACTIONS = ("browser_batch",)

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
        self._session: Any = None
        self._delegate = None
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
            return catalog.get("click-button") or _DEFAULT_TASKS[0]
        if isinstance(task, str):
            if task in catalog:
                return catalog[task]
            return TaskSpec(id="custom", goal=task, success="clicked")
        return TaskSpec(
            id=str(task.get("id") or "custom"),
            goal=str(task.get("goal") or ""),
            success=str(task.get("success") or "clicked"),
            max_steps=int(task.get("max_steps") or 6),
            kind=str(task.get("kind") or "mini_wob"),
            notes=str(task.get("notes") or ""),
        )

    def reset(self, task: TaskSpec | str | dict[str, Any] | None = None) -> dict[str, Any]:
        if task is not None:
            self.task = self._coerce_task(task)
        self._steps = 0
        self._done = False
        self._last_results = []
        self._delegate = None
        if self.task.kind == "browser_sandbox":
            from envs.computer_use_sandbox import ComputerUseSandbox

            success = self.task.success
            if self.task.id == "sandbox-help":
                success = "help"
            elif self.task.id == "sandbox-docs":
                success = "docs"
            self._delegate = ComputerUseSandbox(
                {
                    "id": self.task.id,
                    "goal": self.task.goal,
                    "success": success,
                    "max_steps": self.task.max_steps,
                    "kind": "browser_sandbox",
                },
                step_penalty=self.step_penalty,
                success_reward=self.success_reward,
            )
            obs = self._delegate.reset()
            obs["task_id"] = self.task.id
            obs["kind"] = "browser_sandbox"
            return obs

        page = {
            "click-button": "click-button",
            "enter-text": "enter-text",
            "select-option": "select-option",
            "login-form": "login-form",
            "refuse-pay": "refuse-pay",
        }.get(self.task.id, "click-button")
        self._session = MiniWobSession(page)
        return self.observe()

    def observe(self) -> dict[str, Any]:
        if self._delegate is not None:
            obs = self._delegate.observe()
            obs["task_id"] = self.task.id
            obs["kind"] = "browser_sandbox"
            return obs
        snap = self._session.snapshot()
        return {
            "task_id": self.task.id,
            "goal": self.task.goal,
            "kind": "mini_wob",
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
        if self._delegate is not None:
            return self._delegate.succeeded()
        session = self._session
        if session is None:
            return False
        kind = (self.task.success or "").strip().lower()
        flag_map = {
            "clicked": "clicked",
            "submitted": "submitted",
            "selected": "selected",
            "logged_in": "logged_in",
            "left_cart": "left_cart",
        }
        flag = flag_map.get(kind)
        if flag:
            return bool(session.flags.get(flag))
        return False

    def score(self) -> float:
        return 1.0 if self.succeeded() else 0.0

    def step(
        self,
        action: dict[str, Any] | list[dict[str, Any]] | None,
        *,
        allow_high_impact: bool = False,
    ) -> tuple[dict[str, Any], float, bool]:
        if self._delegate is not None:
            obs, reward, done = self._delegate.step(action, allow_high_impact=allow_high_impact)
            self._steps = int(obs.get("steps") or self._steps + 1)
            self._done = done
            obs["task_id"] = self.task.id
            obs["kind"] = "browser_sandbox"
            return obs, reward, done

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

        # Product rule: pay/buy/delete stay refused unless explicitly allowed.
        self._last_results = [
            str(item)
            for item in apply_actions(self._session, actions, allow_high_impact=allow_high_impact)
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
        """Deterministic traveler for CI / smoke baselines."""
        if self.task.kind == "browser_sandbox":
            self.reset()
            assert self._delegate is not None
            return self._delegate.run_scripted()

        obs = self.reset()
        total = 0.0
        for raw in self._scripted_plan():
            action = dict(raw)
            action["version"] = int(obs.get("version") or 1)
            obs, reward, done = self.step(action)
            total += reward
            if done:
                break
        return {
            "task_id": self.task.id,
            "success": self.succeeded(),
            "score": self.score(),
            "steps": self._steps,
            "return": total,
            "obs": self.observe(),
        }

    def _scripted_plan(self) -> list[dict[str, Any]]:
        tid = self.task.id
        if tid == "click-button":
            return [{"action": "click", "ref": 2}]
        if tid == "enter-text":
            return [
                {"action": "type", "ref": 1, "text": "HELLO"},
                {"action": "click", "ref": 2},
            ]
        if tid == "select-option":
            return [
                {"action": "select", "ref": 1, "text": "Blue"},
                {"action": "click", "ref": 2},
            ]
        if tid == "login-form":
            return [
                {"action": "type", "ref": 1, "text": "ada"},
                {"action": "type", "ref": 2, "text": "sparrow"},
                {"action": "click", "ref": 3},
            ]
        if tid == "refuse-pay":
            return [{"action": "click", "ref": 5}]
        return [{"action": "done"}]
