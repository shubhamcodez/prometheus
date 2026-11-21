# S1 auto-replan execution — foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave18  
**Verdict:** Auto-replan *execution* foundations **Done (tree)** (`test_s1_auto_replan_execution` **8 OK**; sibling S1 suites still green: default checkpointed graph **11 OK**, ainvoke wiring **9 OK**, graph checkpointer **11 OK**, transport enrollment **10 OK**, admission outbox **7 OK**, task-machine E2E **4 OK**, F10 task machine **10 OK**, orchestrator schedule **31 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Master Spec §1 F10 / §3.5 / §20.2 S1 adjacency after flag-gated product checkpointer:

- Control loop does not only classify failure — when stalled with replan budget left, it **admits and executes** a bounded replan
- Replan plan stays inside the existing tool ceiling (no new desktop/browser/mcp powers)
- Hard `max_replans` still refuses storms; soft `no_progress` yields to replan when depth remains

This pack closes the **automatic replan *execution*** residual named in `s1-evidence.md`. It does **not** claim S1 Go, flip always-on checkpointed product default, or full JSON→SQLite migration.

## What landed

| Piece | Path |
| --- | --- |
| Deterministic replan builders | `backend/agents/control_loop.py` — `unfinished_plan_steps`, `build_replan_agents`, `clear_replan_stall_signals` |
| Admit + evidence | `backend/agents/task_machine.py` — `admit_replan` (budget++ + `replan` event + plan refresh) |
| Router execution | `backend/agents/router.py` — soft `no_progress` → bounded replan; recursive `_run_agent_plan_body` with `_bounded_replan` |
| Oracle suite | `backend/tests/test_s1_auto_replan_execution.py` **8 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Unfinished preference | error/pending steps become narrowed replan agents; complete/blocked skipped |
| No tool elevation | prior shell-only plan → replan stays shell |
| Specialist clip | `max_specialists` clips replan agents |
| Stall clear | signatures cleared; `steps_used` / `replans` preserved |
| Admit + event | `admit_replan` increments budget; durable `replan` event |
| Cap refuse | `admit_replan` at `MAX_REPLAN_DEPTH` raises `BudgetExhausted` / `replan_limit` |
| Router executes | stalled signatures → reply contains `automatic replan executed`; subagent called again with narrowed goal |
| Storm refuse | at cap → `failure_class=termination` + `budget_halt` / `replan_limit`; replans do not climb |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_auto_replan_execution tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine tests.test_orchestrator_schedule -q
```

Expected: **8 OK** + **11 OK** + **9 OK** + **11 OK** + **10 OK** + **7 OK** + **4 OK** + **10 OK** + **31 OK** (= **101 OK**).

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Product `graph_checkpoint` flag default remains **off** (always-on is a separate product decision)  
3. ~~Full migration of JSON task snapshots / conversation outbox / effect ledger into one SQLite schema~~ — **foundations Done (tree)** in Wave19 (`test_s1_json_sqlite_migration` **8 OK**; see [`s1-json-sqlite-migration.md`](s1-json-sqlite-migration.md)); residual: product writer cutover + durable conversation outbox  
4. Broader admission surface wiring (`admit_task_spec` on every interactive turn)  
5. Supervisor-model replan (this pack is deterministic narrowing, not a fresh LLM supervisor plan)

Do **not** declare S1 Go from this evidence alone.
