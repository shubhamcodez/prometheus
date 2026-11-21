# S1 TaskSpec / SQLite admission outbox — foundations (0.2.0)

**Date:** 2026-11-19  
**Verdict:** Foundations **Done (tree)** (`test_s1_admission_outbox` **7 OK**; `test_f10_pr07_task_machine` **10 OK** still green). **S1 gate remains Not Go** (LangGraph checkpointer foundations closed separately — see [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md); leap commit, Actions, full JSON→SQLite migration of task snapshots still open).  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Master Spec §3.2 / §5.2 / PR-08 adjacency after transport enrollment + task-machine E2E:

- Durable `TaskSpec` admit with unique `idempotency_key`
- SQLite WAL `tasks` + `task_events` + `outbox`
- Outbox `pending → sending → sent` with stale-claim reclaim (at-most-one delivery key)

This pack closes the **TaskSpec / SQLite durable admission outbox foundations** residual named in `s1-evidence.md`. It does **not** replace file-backed task snapshots or claim S1 Go.

## What landed

| Piece | Path |
| --- | --- |
| SQLite WAL store | `backend/runtime/admission_store.py` — `tasks` / `task_events` / `outbox` + reclaim |
| Admission TaskSpec | `backend/agents/admission_task_spec.py` — Master Spec §3.2-shaped snapshot + `admit_task_spec` |
| Enrollment wire | `agents/admission.enroll_internal_transport` best-effort `persist_enrolled_admission` |
| Protocol adapter | `agents/task_machine.SqliteWalOutbox` (replaces `NotImplementedError` stub) |
| Oracle suite | `backend/tests/test_s1_admission_outbox.py` **7 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| WAL + schema | `PRAGMA journal_mode=wal`; `schema_version=1` |
| Idempotent admit | Same `idempotency_key` → one task + one `admit:` outbox row |
| Concurrent duplicate | 8 threads / separate connections → one task (`created==1`) |
| Crash reclaim | `sending` + aged `claimed_at` → reclaim → re-claim → `sent` once |
| Reopen durability | Close store → reopen → task + spec survive |
| Enroll schedule wake | `durable_task_id` stamped; re-enroll `durable_deduped=True` |
| Protocol enqueue/ack | `SqliteWalOutbox` idempotent enqueue + ack |

## Verify

```text
cd backend
python -m unittest tests.test_s1_admission_outbox tests.test_f10_pr07_task_machine tests.test_s1_transport_enrollment -q
```

Expected: **7 OK** + **10 OK** + **10 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. ~~LangGraph checkpointer foundations~~ **Done (tree)** — see [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md); ~~product-wide `ainvoke` thread_id wiring~~ **Done (tree)** — see [`s1-ainvoke-wiring.md`](s1-ainvoke-wiring.md); automatic replan *execution* + default checkpointed graph still open  
3. ~~Full migration of JSON task snapshots / conversation outbox / effect ledger into the same SQLite schema~~ — **foundations Done (tree)** (`test_s1_json_sqlite_migration` **8 OK**; see [`s1-json-sqlite-migration.md`](s1-json-sqlite-migration.md)); ~~product writer cutover~~ **dual-write opt-in Done (tree)** (`test_s1_product_writer_cutover` **9 OK**; see [`s1-product-writer-cutover.md`](s1-product-writer-cutover.md); flags default **off**; JSON-off open); ~~durable conversation outbox~~ **opt-in SQLite Done (tree)** (`test_s1_chat_memory_outbox_migration` **10 OK**; see [`s1-chat-memory-outbox-migration.md`](s1-chat-memory-outbox-migration.md); flag default **off**)  
4. ~~Product-wide interactive stream/non-stream path writing every turn through `admit_task_spec`~~ — **opt-in wire Done (tree)** (same cutover pack; `PROMETHEUS_ADMIT_TASK_SPEC` default **off**; enrollment wakes remain always-on best-effort)

Do **not** declare S1 Go from this evidence alone.
