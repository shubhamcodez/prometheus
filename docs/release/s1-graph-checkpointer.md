# S1 LangGraph checkpointer — foundations (0.2.0)

**Date:** 2026-11-19  
**Verdict:** Foundations **Done (tree)** (`test_s1_graph_checkpointer` **11 OK**; sibling S1 suites still green: admission outbox **7 OK**, task-machine E2E **4 OK**, F10 task machine **10 OK**). Product `ainvoke` wiring + flag-gated product graph landed separately — see [`s1-ainvoke-wiring.md`](s1-ainvoke-wiring.md) · [`s1-default-checkpointed-graph.md`](s1-default-checkpointed-graph.md). **S1 gate remains Not Go** (flag default still off; automatic replan *execution*; full JSON→SQLite migration; leap commit; Actions still open).  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Master Spec §1 F10 / §20.2 S1 adjacency after TaskSpec/SQLite admission outbox:

- LangGraph graph state can persist under SQLite WAL
- Crash/reopen resumes the same `thread_id`
- Product router can compile with an optional checkpointer without breaking uncheckpointed call sites

This pack closes the **LangGraph checkpointer foundations** residual named in `s1-evidence.md`. It does **not** claim S1 Go or turn every transport onto durable graph resume.

## What landed

| Piece | Path |
| --- | --- |
| SQLite WAL checkpointer | `backend/runtime/graph_checkpointer.py` — `SqliteWalCheckpointer` (`checkpoints` + `writes`, WAL, schema v1) |
| Helpers / opt-in factory | `backend/agents/graph_checkpoint.py` — `thread_id_for`, `invoke_config`, `create_checkpointed_router_graph` |
| Router compile hook | `agents/router.create_router_graph(checkpointer=...)` — default still uncheckpointed |
| Runtime exports | `runtime/__init__.py` |
| Oracle suite | `backend/tests/test_s1_graph_checkpointer.py` **11 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| WAL + schema | `PRAGMA journal_mode=wal`; `schema_version=1` |
| put / get_tuple | Channel values round-trip |
| Reopen durability | Close store → reopen → values survive |
| Pending writes | `put_writes` → reopen → `pending_writes` restored |
| delete_thread | Checkpoints + writes removed |
| Mini graph resume | StateGraph invoke → reopen → `get_state` → continue |
| Async persist | `ainvoke` + reopen `get_state` |
| Router default | Uncheckpointed compile still works |
| Router + checkpointer | `create_router_graph(checkpointer=…)` + `get_state` |
| Helpers / factory | `thread_id_for` / `invoke_config` / `create_checkpointed_router_graph` |
| open reuse | Same path returns same handle |

## Verify

```text
cd backend
python -m unittest tests.test_s1_graph_checkpointer tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

Expected: **11 OK** + **7 OK** + **4 OK** + **10 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. ~~Product-wide interactive / schedule / peer `ainvoke` passing `invoke_config`~~ **Done (tree)** — see [`s1-ainvoke-wiring.md`](s1-ainvoke-wiring.md)  
3. ~~Default checkpointed product graph feature-flag / dual-path~~ **Done (tree)** — see [`s1-default-checkpointed-graph.md`](s1-default-checkpointed-graph.md); flag default remains **off**  
4. ~~Automatic replan *execution* beyond halt + refuse storms~~ **Done (tree)** — see [`s1-auto-replan-execution.md`](s1-auto-replan-execution.md)  
5. Full migration of JSON task snapshots / conversation outbox / effect ledger into one SQLite schema  

Do **not** declare S1 Go from this evidence alone.
