# S1 product ainvoke thread_id / invoke_config wiring — foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave16  
**Verdict:** Product ainvoke wiring foundations **Done (tree)** (`test_s1_ainvoke_wiring` **9 OK**; sibling S1 suites still green: graph checkpointer **11 OK**, transport enrollment **10 OK**, admission outbox **7 OK**, task-machine E2E **4 OK**, F10 task machine **10 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Master Spec §1 F10 / §20.2 S1 adjacency after LangGraph checkpointer foundations:

- Interactive / schedule / peer / custom-agent routine `ainvoke` paths pass a durable `thread_id` via RunnableConfig
- State is stamped with `thread_id` for observability
- Light helpers do not force langchain_core import on every product turn
- Default router graph remains **uncheckpointed** (opt-in checkpointer still separate)

This pack closes the **product-wide `ainvoke` thread_id / invoke_config wiring foundations** residual named in `s1-evidence.md`. It does **not** claim S1 Go, enable checkpointed product graph by default, automatic replan *execution*, or full JSON→SQLite migration.

## What landed

| Piece | Path |
| --- | --- |
| Product helper | `backend/agents/graph_checkpoint.py` — `stamp_thread_id`, `ainvoke_with_config` (lazy checkpointer import) |
| Interactive | `main.py` send-message + stream → `ainvoke_with_config` |
| Schedule wake | `agents/orchestrator_schedule.py` `_fire_one` |
| Custom-agent routine | `custom_agents/scheduler.py` `_invoke` |
| Peer ask | `custom_agents/dialogue.py` `_typed_peer_reply` |
| Router state | `agents/state.py` — `thread_id` (+ admission stamp fields) |
| Router docstring | `agents/router.py` |
| Oracle suite | `backend/tests/test_s1_ainvoke_wiring.py` **9 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| stamp prefers run_id | `stamp_thread_id` |
| config kwarg | `ainvoke_with_config` → `ainvoke(..., config=)` |
| Missing durable key | `ValueError` fail-closed |
| Uncheckpointed graph | mini StateGraph accepts config |
| Checkpointed persist | SQLite WAL + helper → `get_state` |
| Schedule / routine / peer | product surfaces pass `thread_id` in config |
| Interactive shape | run_id → config (mirrors main) |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

Expected: **9 OK** + **11 OK** + **10 OK** + **7 OK** + **4 OK** + **10 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. ~~Default product graph still uncheckpointed (opt-in only)~~ **Done (tree)** as feature-flag dual-path — see [`s1-default-checkpointed-graph.md`](s1-default-checkpointed-graph.md) (flag default still **off**)  
3. ~~Automatic replan *execution* beyond halt + refuse storms~~ **Done (tree)** — see [`s1-auto-replan-execution.md`](s1-auto-replan-execution.md)  
4. Full migration of JSON task snapshots / conversation outbox / effect ledger into one SQLite schema  
5. Broader admission surface wiring (`admit_task_spec` on every interactive turn)

Do **not** declare S1 Go from this evidence alone.
