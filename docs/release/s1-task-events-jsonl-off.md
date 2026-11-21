# S1 task-events JSONL-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave68  
**Verdict:** Opt-in task-events JSONL-off cutover **Done (tree)** (`test_s1_task_events_jsonl_off` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE68-S1-TASK-EVENTS-JSONL-OFF.md`](WAVE68-S1-TASK-EVENTS-JSONL-OFF.md)

## Spec Go criterion (slice)

After Wave67 task-events SQLite dual-write, Master Spec §18.3 / PR-07 adjacency still listed **task-events JSONL-off** as residual — blocked on missing **SQLite-primary product path**:

- When `task_events_jsonl_off` is armed (and `task_events_sqlite` on), `agents/task_machine.py` skips `memory/task-events/*.jsonl` writes
- `list_task_events` seeds from `legacy_task_events` and ignores stale JSONL on disk
- Defaults stay **safe** (flag **off** → JSONL still written under dual-write; fail-closed without sqlite)
- Does **not** delete existing files, flip product-on, or claim S1 Go
- Distinct from `admission_store.task_events` (PR-08 admission journal)

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.task_events_jsonl_off` / `PROMETHEUS_TASK_EVENTS_JSONL_OFF` (default **off**; fail-closed without sqlite) |
| Product path | `agents/task_machine.py` `append_task_event` / `list_task_events` SQLite-primary when armed |
| Inventory | `runtime/store_migration.py` task_events note |
| Oracle suite | `backend/tests/test_s1_task_events_jsonl_off.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_task_events_jsonl_off tests.test_s1_task_events_sqlite tests.test_s1_task_snapshots_json_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `memory/task-events/*.jsonl` files are not deleted when the flag is armed  

Do **not** declare S1 Go from this evidence alone.
