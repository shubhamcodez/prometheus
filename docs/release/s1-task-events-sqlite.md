# S1 task-events SQLite dual-write — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave67  
**Verdict:** Opt-in task-events SQLite dual-write **Done (tree)** (`test_s1_task_events_sqlite` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE67-S1-TASK-EVENTS-SQLITE.md`](WAVE67-S1-TASK-EVENTS-SQLITE.md)

## Spec Go criterion (slice)

After Wave66 task-snapshots JSON-off, Master Spec §18.3 / PR-07 adjacency still listed **task-events** as residual — blocked on missing **product dual-write**:

- When `task_events_sqlite` is armed, `agents/task_machine.py` `append_task_event` mirrors into `legacy_task_events` while still writing `memory/task-events/<task>.jsonl`
- One SQLite row per `event_id` (multiple events per task, sequence-ordered list)
- List/count/delete APIs seed future JSONL-off
- Defaults stay **safe** (flag **off** → JSONL only)
- Does **not** flip JSONL-off, delete existing files, or claim S1 Go
- Distinct from `admission_store.task_events` (PR-08 admission journal)

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.task_events_sqlite` / `PROMETHEUS_TASK_EVENTS_SQLITE` (default **off**) |
| Store | `runtime/store_migration.py` `legacy_task_events` + upsert/get/list/count/delete |
| Product path | `agents/task_machine.py` `append_task_event` mirror |
| Inventory | `runtime/store_migration.py` task_events note |
| Oracle suite | `backend/tests/test_s1_task_events_sqlite.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_task_events_sqlite tests.test_s1_task_snapshots_json_off tests.test_s1_task_snapshots_sqlite -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Task-events JSONL-off cutover~~ **Done (tree)** (Wave68) — opt-in only  

Do **not** declare S1 Go from this evidence alone.
