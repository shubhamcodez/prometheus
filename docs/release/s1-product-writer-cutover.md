# S1 product writer cutover / broader admit_task_spec wiring — foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave20  
**Verdict:** Product writer dual-write + interactive `admit_task_spec` surface wiring **Done (tree)** (`test_s1_product_writer_cutover` **9 OK**; sibling focused batch still green — see Verify). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Master Spec §18.3 / PR-08 adjacency after Wave19 JSON→SQLite migration foundations:

- Feature-flag dual-write of product `tasks.json` creates/updates into AdmissionStore (Master Spec `new_task_store` adjacency)
- Broader interactive stream/non_stream surface can persist via `admit_task_spec` (Master Spec `new_admission` adjacency)
- Defaults stay **safe** (both flags **off**); JSON remains the product writer unless opted in
- Does **not** delete JSON, flip SQLite-only, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flags (default off) | `config.task_store_sqlite` / `PROMETHEUS_TASK_STORE_SQLITE`; `config.admit_task_spec` / `PROMETHEUS_ADMIT_TASK_SPEC` |
| Dual-write mirror | `agents/tasks.py` `_mirror_task_to_sqlite` on create / update / transition |
| Status refresh | `runtime/admission_store.py` `AdmissionStore.set_status` (+ optional spec refresh) |
| Interactive wire | `agents/admission.py` `_maybe_persist_interactive_admit` → `persist_interactive_admission` |
| Helper | `agents/admission_task_spec.py` `persist_interactive_admission` |
| Oracle suite | `backend/tests/test_s1_product_writer_cutover.py` **9 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Defaults off | Both helpers False when settings false / env unset |
| Env override | `=1` / `=0` win over settings |
| Default create | `tasks.json` written; AdmissionStore DB absent |
| Flag-on create | Stable `task_id` + `legacy:task:{id}` in SQLite; JSON still written |
| Flag-on transition | Legacy `complete` → admission `completed_verified`; `legacy_mirror` event |
| Idempotent dual-write | Repeated updates → one SQLite tasks row |
| Interactive default | `admit_turn_preamble` continue → no `durable_task_id`; no DB |
| Interactive flag-on | Persist + re-admit dedupe; `source=chat` |
| Schedule early exit | Flag on but `action=scheduled` → no interactive durable admit |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_product_writer_cutover tests.test_s1_json_sqlite_migration tests.test_s1_admission_outbox tests.test_s1_auto_replan_execution tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine tests.test_f08_f09_admission_commit -q
```

Expected: **9 OK** + **8 OK** + **7 OK** + **8 OK** + **11 OK** + **9 OK** + **11 OK** + **10 OK** + **4 OK** + **10 OK** + **11 OK** (= **98 OK**).

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flags default remain **off** — product still JSON-primary until soak / operator opt-in  
3. ~~SQLite-only writer cutover (stop JSON writes)~~ — **Wave52** opt-in JSON-off foundations **Done (tree)** (`test_s1_json_off_cutover` **8 OK**; default **off**) — see [`s1-json-off-cutover.md`](s1-json-off-cutover.md)
4. ~~`pending_approvals.json` / chat-log / memory / durable conversation outbox migrations~~ — **Done (tree)** (`test_s1_chat_memory_outbox_migration` **10 OK**; see [`s1-chat-memory-outbox-migration.md`](s1-chat-memory-outbox-migration.md); flags default **off**)  
5. Always-on `graph_checkpoint` / `conversation_outbox_sqlite` product defaults still **off**  

Do **not** declare S1 Go from this evidence alone.
