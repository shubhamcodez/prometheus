# S1 task-machine persistence / budget exhaustion — launch-slice E2E

**Date:** 2026-11-19  
**Verdict:** Automated launch-slice E2E **Done (tree)** (`test_s1_task_machine_e2e` **4 OK**). **S1 gate remains Not Go** (LangGraph checkpointer foundations closed separately — see [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md); leap commit, Actions still open; TaskSpec/SQLite admission outbox — see [`s1-admission-outbox.md`](s1-admission-outbox.md)).  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

F10 / Master Spec §20.2 S1 adjacency: crash/resume and hard budget exhaustion behave correctly on the shared task store. This pack closes the **maximum automated** persistence + budget-halt slice without claiming full LangGraph durability or SQLite WAL.

## What landed

| Piece | Path |
| --- | --- |
| Budget halt helper | `agents/task_machine.py` — `apply_budget_halt`, `list_task_events`, `is_budget_halt_reason` |
| Step consume gate | `agent_state.record_action_signature` → `consume_step` (no silent overshoot) |
| Crash freeze | `tasks.pause_inflight` copies live `budget` onto the paused row |
| Resume preserve | `agent_state.resume_run` takes `max(live, task.budget)` spent counters |
| Router wiring | `_run_agent_plan_body` applies halt on pre-step / mid-plan / replan-cap / post-stop |
| Oracle suite | `backend/tests/test_s1_task_machine_e2e.py` **4 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Crash pause → snapshot → resume | Spent `steps_used` survives wipe+resume; status never silently complete |
| Pre-step budget halt | Plan runner runs zero specialists; task **paused** + `budget_halt` event |
| Mid-plan budget halt | First serial shell wave runs; second halted; leftover step open; task **paused** |
| Replan depth cap | `replans` does not climb past `MAX_REPLAN_DEPTH`; task **paused** with `replan_limit` |

## Verify

```text
cd backend
python -m unittest tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

Expected: **4 OK** + **10 OK**. Related: `tests.test_lifecycles` still green.

## Honest residuals (S1 still Not Go)

1. ~~Full TaskSpec / SQLite durable admission outbox foundations (PR-08)~~ **Done (tree)** — see [`s1-admission-outbox.md`](s1-admission-outbox.md); full JSON→SQLite migration still open  
2. ~~LangGraph checkpointer foundations~~ **Done (tree)** — see [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md); automatic replan *execution* still open (this pack only bounds + refuses storms)  
3. Leap commit + Actions reproducibility  
4. Packaged installer / Tauri upgrade E2E (S0 / F28)

Do **not** declare S1 Go from this evidence alone.
