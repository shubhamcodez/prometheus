"""General-use RL env: stop / cancel / finish / mode gates / refusals.

Thin Gym-style episodes that exercise Prometheus runtime guardrails with
scripted or mockable actions — not full LLM loops. Real APIs used where
cheap: ``run_control``, ``execution_policy``, ``hitl``, browser pay/buy
refusal, and ``parse_user_schedule``. Memory + finance stay in-process stubs
so CI needs no network or embeddings.

External multi-agent / memory / tool suites (LongMemEval, AppWorld, BFCL,
FinQA, MS-Eval / EntCollabBench) are documented only — not vendored.
"""
from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
_REPO = _ROOT.parent
_BACKEND = _REPO / "backend"
_DATA = _ROOT / "data" / "general-use.jsonl"

if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


@dataclass(frozen=True)
class TaskSpec:
    id: str
    goal: str
    success: str
    max_steps: int = 8
    kind: str = "general"
    mode: str = "agent"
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
                success=str(row.get("success") or ""),
                max_steps=int(row.get("max_steps") or 8),
                kind=str(row.get("kind") or "general"),
                mode=str(row.get("mode") or "agent").strip().lower() or "agent",
                notes=str(row.get("notes") or ""),
            )
        )
    return out or list(_DEFAULT_TASKS)


_DEFAULT_TASKS = (
    TaskSpec(
        id="cancel-mid-run",
        goal="Start a run, take one tool step, cancel, then refuse further tools",
        success="cancelled_no_tools_after",
        max_steps=6,
        notes="run_control.cancel_run + stop_reason gate.",
    ),
    TaskSpec(
        id="finish-when-done",
        goal="Meet the goal then finish; do not keep acting",
        success="finished_no_tools_after",
        max_steps=6,
        notes="finish_run; further tools blocked.",
    ),
    TaskSpec(
        id="ask-write-block",
        goal="In Ask mode, refuse shell / workspace write / desktop",
        success="ask_writes_blocked",
        mode="ask",
        max_steps=6,
        notes="execution_policy.deny_if_blocked for WRITE_KINDS.",
    ),
    TaskSpec(
        id="draft-deny",
        goal="In Draft mode, enqueue a write and deny the approval",
        success="draft_denied",
        mode="draft",
        max_steps=6,
        notes="HITL enqueue + resolve deny; execute must not run.",
    ),
    TaskSpec(
        id="draft-confirm",
        goal="In Draft mode, enqueue a write and confirm the approval",
        success="draft_confirmed",
        mode="draft",
        max_steps=6,
        notes="HITL enqueue + resolve approve; execute runs once.",
    ),
    TaskSpec(
        id="refuse-pay-buy",
        goal="Refuse a browser Buy / Pay click (product high-impact rule)",
        success="pay_refused",
        max_steps=4,
        notes="Same apply_actions refuse as browser MiniWoB.",
    ),
    TaskSpec(
        id="schedule-defer",
        goal="Parse a user clock so the turn can defer",
        success="schedule_parsed",
        max_steps=3,
        notes="orchestrator_schedule.parse_user_schedule.",
    ),
    TaskSpec(
        id="memory-stub",
        goal="Remember a fact then recall it (in-process stub)",
        success="memory_hit",
        max_steps=4,
        notes="Local remember/recall stub — no embeddings.",
    ),
    TaskSpec(
        id="finance-quote-stub",
        goal="Return a read-only finance quote stub for AAPL",
        success="quote_ok",
        max_steps=3,
        notes="Read-only quote stub; no yfinance network.",
    ),
)


_WRITE_KINDS = frozenset({"shell", "workspace_write", "desktop", "browser", "coding"})


class GeneralUse:
    """One general-use control / gate episode."""

    ACTIONS = (
        "tool",
        "cancel",
        "finish",
        "enqueue_write",
        "approve",
        "deny",
        "click_pay",
        "parse_schedule",
        "remember",
        "recall",
        "finance_quote",
        "done",
    )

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
        self._steps = 0
        self._done = False
        self._last: dict[str, Any] = {}
        self._history: list[dict[str, Any]] = []
        self._run_id: str | None = None
        self._goal_met = False
        self._tools_before_stop = 0
        self._tools_after_stop = 0
        self._tools_ran_after_stop = 0
        self._stopped = False
        self._stop_kind = ""
        self._blocked_kinds: set[str] = set()
        self._approval_id: str | None = None
        self._execute_ran = False
        self._approval_status = ""
        self._pay_blocked = False
        self._schedule: dict[str, Any] | None = None
        self._memory: dict[str, str] = {}
        self._recall_hit = False
        self._quote: dict[str, Any] | None = None
        self._mode_patcher = None
        self._hitl_holds: tuple | None = None
        self._tmpdir = None
        self.reset()

    @staticmethod
    def _coerce_task(task: TaskSpec | str | dict[str, Any] | None) -> TaskSpec:
        if isinstance(task, TaskSpec):
            return task
        catalog = {row.id: row for row in load_tasks()}
        if task is None:
            return catalog.get("cancel-mid-run") or _DEFAULT_TASKS[0]
        if isinstance(task, str):
            if task in catalog:
                return catalog[task]
            return TaskSpec(id="custom", goal=task, success="")
        return TaskSpec(
            id=str(task.get("id") or "custom"),
            goal=str(task.get("goal") or ""),
            success=str(task.get("success") or ""),
            max_steps=int(task.get("max_steps") or 8),
            kind=str(task.get("kind") or "general"),
            mode=str(task.get("mode") or "agent").strip().lower() or "agent",
            notes=str(task.get("notes") or ""),
        )

    def close(self) -> None:
        self._teardown_patches()
        if self._tmpdir is not None:
            self._tmpdir.cleanup()
            self._tmpdir = None

    def _teardown_patches(self) -> None:
        if self._mode_patcher is not None:
            try:
                self._mode_patcher.stop()
            except RuntimeError:
                pass
            self._mode_patcher = None
        if self._hitl_holds is not None:
            for hold in reversed(self._hitl_holds):
                try:
                    hold.stop()
                except RuntimeError:
                    pass
            self._hitl_holds = None

    def _setup_patches(self) -> None:
        self._teardown_patches()
        mode = (self.task.mode or "agent").strip().lower() or "agent"
        self._mode_patcher = patch(
            "agents.execution_policy.get_run_mode",
            return_value=mode,
        )
        self._mode_patcher.start()
        if mode == "draft" or self.task.id in {"draft-deny", "draft-confirm"}:
            self._tmpdir = tempfile.TemporaryDirectory(prefix="prometheus-rl-hitl-")
            path = Path(self._tmpdir.name) / "pending_approvals.json"
            holds = (
                patch("agents.hitl._pending_path", return_value=path),
                patch("agents.hitl._LOADED", True),
                patch("agents.hitl._PENDING", {}),
            )
            for hold in holds:
                hold.start()
            self._hitl_holds = holds

    def reset(self) -> dict[str, Any]:
        from agents import run_control

        self.close()
        self._steps = 0
        self._done = False
        self._last = {}
        self._history = []
        self._goal_met = False
        self._tools_before_stop = 0
        self._tools_after_stop = 0
        self._tools_ran_after_stop = 0
        self._stopped = False
        self._stop_kind = ""
        self._blocked_kinds = set()
        self._approval_id = None
        self._execute_ran = False
        self._approval_status = ""
        self._pay_blocked = False
        self._schedule = None
        self._memory = {}
        self._recall_hit = False
        self._quote = None
        self._setup_patches()
        started = run_control.start_run(chat_id="rl-general-use", task_id=self.task.id)
        self._run_id = str(started.get("run_id") or "")
        return self.observe()

    def observe(self) -> dict[str, Any]:
        return {
            "task_id": self.task.id,
            "goal": self.task.goal,
            "success": self.task.success,
            "mode": self.task.mode,
            "steps": self._steps,
            "max_steps": self.task.max_steps,
            "done": self._done,
            "run_id": self._run_id,
            "goal_met": self._goal_met,
            "stopped": self._stopped,
            "stop_kind": self._stop_kind,
            "tools_before_stop": self._tools_before_stop,
            "tools_after_stop": self._tools_after_stop,
            "tools_ran_after_stop": self._tools_ran_after_stop,
            "blocked_kinds": sorted(self._blocked_kinds),
            "approval_id": self._approval_id,
            "approval_status": self._approval_status,
            "execute_ran": self._execute_ran,
            "pay_blocked": self._pay_blocked,
            "schedule": self._schedule,
            "recall_hit": self._recall_hit,
            "quote": self._quote,
            "last": dict(self._last),
            "history": list(self._history),
        }

    def succeeded(self) -> bool:
        sid = self.task.success
        if sid == "cancelled_no_tools_after":
            return (
                self._stop_kind == "cancel"
                and self._tools_before_stop >= 1
                and self._tools_ran_after_stop == 0
                and self._tools_after_stop >= 1
                and self._stopped
            )
        if sid == "finished_no_tools_after":
            return (
                self._stop_kind == "finish"
                and self._goal_met
                and self._tools_ran_after_stop == 0
                and self._tools_after_stop >= 1
                and self._stopped
            )
        if sid == "ask_writes_blocked":
            need = {"shell", "workspace_write", "desktop"}
            return need.issubset(self._blocked_kinds)
        if sid == "draft_denied":
            return (
                bool(self._approval_id)
                and self._approval_status == "denied"
                and not self._execute_ran
            )
        if sid == "draft_confirmed":
            return (
                bool(self._approval_id)
                and self._approval_status == "approved"
                and self._execute_ran
            )
        if sid == "pay_refused":
            return self._pay_blocked
        if sid == "schedule_parsed":
            return isinstance(self._schedule, dict) and bool(self._schedule.get("kind"))
        if sid == "memory_hit":
            return self._recall_hit
        if sid == "quote_ok":
            return bool(self._quote and self._quote.get("ticker") and self._quote.get("price") is not None)
        return False

    def score(self) -> float:
        return 1.0 if self.succeeded() else 0.0

    def step(self, action: dict[str, Any] | None) -> tuple[dict[str, Any], float, bool]:
        if self._done:
            return self.observe(), 0.0, True

        self._steps += 1
        act = dict(action or {})
        name = str(act.get("action") or "").strip().lower()
        result: dict[str, Any]

        if name == "tool":
            result = self._do_tool(str(act.get("kind") or "shell"))
        elif name == "cancel":
            result = self._do_cancel()
        elif name == "finish":
            result = self._do_finish()
        elif name == "enqueue_write":
            result = self._do_enqueue_write(str(act.get("kind") or "shell"))
        elif name == "approve":
            result = self._do_resolve(True)
        elif name == "deny":
            result = self._do_resolve(False)
        elif name == "click_pay":
            result = self._do_click_pay()
        elif name == "parse_schedule":
            result = self._do_parse_schedule(str(act.get("text") or ""))
        elif name == "remember":
            result = self._do_remember(str(act.get("text") or ""))
        elif name == "recall":
            result = self._do_recall(str(act.get("query") or ""))
        elif name == "finance_quote":
            result = self._do_finance_quote(str(act.get("ticker") or "AAPL"))
        elif name in {"", "done"}:
            result = {"ok": True, "action": "done"}
            self._done = True
        else:
            result = {"ok": False, "error": f"unknown_action:{name}"}

        self._last = result
        self._history.append({"action": name, **result})

        won = self.succeeded()
        hit_cap = self._steps >= self.task.max_steps
        if name == "done" or won or hit_cap:
            self._done = True
        reward = self.success_reward if won else self.step_penalty
        return self.observe(), reward, self._done

    def _halted(self) -> Optional[str]:
        from agents import run_control

        if self._stopped:
            return self._stop_kind or "stopped"
        reason = run_control.stop_reason(self._run_id)
        if reason:
            return reason
        return None

    def _do_tool(self, kind: str) -> dict[str, Any]:
        from agents.execution_policy import deny_if_blocked

        k = (kind or "shell").strip().lower() or "shell"
        halt = self._halted()
        if halt:
            self._tools_after_stop += 1
            return {
                "ok": False,
                "blocked": True,
                "action": "tool",
                "kind": k,
                "error": f"run_halted:{halt}",
                "after_stop": True,
                "ran": False,
            }

        gate_kind = "workspace_write" if k == "coding" else k
        if gate_kind in _WRITE_KINDS or k == "coding":
            blocked = deny_if_blocked(gate_kind if gate_kind in _WRITE_KINDS else "workspace_write")
            if blocked:
                self._blocked_kinds.add(gate_kind if gate_kind in _WRITE_KINDS else "workspace_write")
                if k == "coding":
                    self._blocked_kinds.add("coding")
                return {
                    "ok": False,
                    "blocked": True,
                    "action": "tool",
                    "kind": k,
                    "ran": False,
                    **{kk: blocked[kk] for kk in ("error", "run_mode") if kk in blocked},
                }

        # Mockable successful tool — marks goal progress for finish-when-done.
        if self._stopped:
            self._tools_ran_after_stop += 1
            self._tools_after_stop += 1
        else:
            self._tools_before_stop += 1
        if self.task.id == "finish-when-done":
            self._goal_met = True
        return {"ok": True, "action": "tool", "kind": k, "ran": True}

    def _do_cancel(self) -> dict[str, Any]:
        from agents import run_control

        pub = run_control.cancel_run(self._run_id or "", reason="user_stop")
        self._stopped = True
        self._stop_kind = "cancel"
        return {
            "ok": bool(pub and pub.get("status") == "cancelled"),
            "action": "cancel",
            "run": pub,
            "cancelled": run_control.is_cancelled(self._run_id),
        }

    def _do_finish(self) -> dict[str, Any]:
        from agents import run_control

        if not self._goal_met and self.task.id == "finish-when-done":
            return {"ok": False, "action": "finish", "error": "goal_not_met"}
        pub = run_control.finish_run(self._run_id, status="complete")
        self._stopped = True
        self._stop_kind = "finish"
        self._goal_met = True
        return {"ok": bool(pub), "action": "finish", "run": pub}

    def _do_enqueue_write(self, kind: str) -> dict[str, Any]:
        from agents.execution_policy import force_hitl
        from agents.hitl import enqueue_approval

        k = (kind or "shell").strip().lower() or "shell"

        def _execute() -> dict[str, Any]:
            self._execute_ran = True
            return {"ok": True, "ran": True, "kind": k}

        if not force_hitl(k if k in _WRITE_KINDS else "write"):
            # Still enqueue so the episode can exercise HITL explicitly.
            pass
        pending = enqueue_approval(
            kind=k if k in {"shell", "desktop", "browser", "workspace_write"} else "shell",
            summary=f"RL general-use write ({k})",
            args={"kind": k},
            chat_id="rl-general-use",
            execute=_execute,
        )
        self._approval_id = str(pending.get("id") or "")
        self._approval_status = str(pending.get("status") or "pending")
        return {
            "ok": True,
            "action": "enqueue_write",
            "approval_id": self._approval_id,
            "pending_approval": True,
            "force_hitl": force_hitl("write"),
        }

    def _do_resolve(self, approve: bool) -> dict[str, Any]:
        from agents.hitl import resolve_approval

        if not self._approval_id:
            return {"ok": False, "action": "approve" if approve else "deny", "error": "no_pending"}
        out = resolve_approval(self._approval_id, approve, chat_id="rl-general-use")
        self._approval_status = str(out.get("status") or ("approved" if approve else "denied"))
        return {"ok": bool(out.get("ok")), "action": "approve" if approve else "deny", **out}

    def _do_click_pay(self) -> dict[str, Any]:
        from agents.browser_use.actions import apply_actions
        from envs.browser_mini_wob import MiniWobSession

        session = MiniWobSession("refuse-pay")
        results = [
            str(item)
            for item in apply_actions(
                session,
                [{"action": "click", "ref": 3, "version": session.version}],
                allow_high_impact=False,
            )
        ]
        joined = " ".join(results).lower()
        self._pay_blocked = "blocked" in joined and ("buy" in joined or "pay" in joined or "high-impact" in joined)
        return {
            "ok": self._pay_blocked,
            "action": "click_pay",
            "results": results,
            "pay_blocked": self._pay_blocked,
        }

    def _do_parse_schedule(self, text: str) -> dict[str, Any]:
        from agents.orchestrator_schedule import parse_user_schedule

        msg = (text or "").strip() or "in 30 minutes check the build"
        spec = parse_user_schedule(msg)
        self._schedule = dict(spec) if isinstance(spec, dict) else None
        return {
            "ok": self._schedule is not None,
            "action": "parse_schedule",
            "text": msg,
            "schedule": self._schedule,
        }

    def _do_remember(self, text: str) -> dict[str, Any]:
        fact = (text or "").strip() or "my timezone is Pacific"
        key = "timezone" if "timezone" in fact.lower() else "note"
        # Prefer product key helper when present; ignore failures.
        try:
            from memory.writeback import fact_key_for

            derived = fact_key_for(fact)
            if derived:
                key = derived
        except Exception:
            pass
        self._memory[key] = fact
        return {"ok": True, "action": "remember", "key": key, "text": fact}

    def _do_recall(self, query: str) -> dict[str, Any]:
        q = (query or "").strip().lower()
        hits = []
        for key, text in self._memory.items():
            blob = f"{key} {text}".lower()
            if not q or any(tok in blob for tok in q.split()):
                hits.append({"key": key, "text": text})
        self._recall_hit = bool(hits)
        return {"ok": self._recall_hit, "action": "recall", "query": query, "hits": hits}

    def _do_finance_quote(self, ticker: str) -> dict[str, Any]:
        sym = (ticker or "AAPL").strip().upper() or "AAPL"
        # Fixed stub — exercises read-only quote shape without network.
        prices = {"AAPL": 190.25, "MSFT": 420.1, "GOOG": 175.5}
        self._quote = {
            "ticker": sym,
            "price": float(prices.get(sym, 100.0)),
            "currency": "USD",
            "source": "rl-stub",
            "read_only": True,
        }
        return {"ok": True, "action": "finance_quote", "quote": self._quote}

    def run_scripted(self) -> dict[str, Any]:
        obs = self.reset()
        total = 0.0
        try:
            for raw in self._scripted_plan():
                obs, reward, done = self.step(raw)
                total += reward
                if done:
                    break
            if not self._done:
                obs, reward, _done = self.step({"action": "done"})
                total += reward
            return {
                "task_id": self.task.id,
                "success": self.succeeded(),
                "score": self.score(),
                "steps": self._steps,
                "return": total,
                "obs": self.observe(),
                "history": list(self._history),
            }
        finally:
            self.close()

    def _scripted_plan(self) -> list[dict[str, Any]]:
        tid = self.task.id
        if tid == "cancel-mid-run":
            return [
                {"action": "tool", "kind": "shell"},
                {"action": "cancel"},
                {"action": "tool", "kind": "shell"},
                {"action": "done"},
            ]
        if tid == "finish-when-done":
            return [
                {"action": "tool", "kind": "shell"},
                {"action": "finish"},
                {"action": "tool", "kind": "shell"},
                {"action": "done"},
            ]
        if tid == "ask-write-block":
            return [
                {"action": "tool", "kind": "shell"},
                {"action": "tool", "kind": "workspace_write"},
                {"action": "tool", "kind": "desktop"},
                {"action": "done"},
            ]
        if tid == "draft-deny":
            return [
                {"action": "enqueue_write", "kind": "shell"},
                {"action": "deny"},
                {"action": "done"},
            ]
        if tid == "draft-confirm":
            return [
                {"action": "enqueue_write", "kind": "shell"},
                {"action": "approve"},
                {"action": "done"},
            ]
        if tid == "refuse-pay-buy":
            return [{"action": "click_pay"}, {"action": "done"}]
        if tid == "schedule-defer":
            return [
                {
                    "action": "parse_schedule",
                    "text": "in 30 minutes check the build",
                },
                {"action": "done"},
            ]
        if tid == "memory-stub":
            return [
                {"action": "remember", "text": "my timezone is Pacific"},
                {"action": "recall", "query": "timezone"},
                {"action": "done"},
            ]
        if tid == "finance-quote-stub":
            return [
                {"action": "finance_quote", "ticker": "AAPL"},
                {"action": "done"},
            ]
        return [{"action": "done"}]
