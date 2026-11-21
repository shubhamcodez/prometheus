# S1 task-snapshots SQLite dual-write — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave65  
**Verdict:** Opt-in task-snapshots SQLite dual-write **Done (tree)** (`test_s1_task_snapshots_sqlite` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE65-S1-TASK-SNAPSHOTS-SQLITE.md`](WAVE65-S1-TASK-SNAPSHOTS-SQLITE.md)

## Spec Go criterion (slice)

After Wave64 agent-state JSON-off, Master Spec §18.3 / PR-07 / PR-08 adjacency still listed **task-snapshots** as residual — blocked on missing **product dual-write**:

- When `task_snapshots_sqlite` is armed, `agents/task_machine.py` `write_snapshot` mirrors into `legacy_task_snapshots` while still writing `memory/task-snapshots/<task>/*.json`
- Immutable snapshots keep one SQLite row per `snapshot_id` (multiple versions per task)
- `latest_task_snapshot` / list APIs seed future JSON-off
- Defaults stay **safe** (flag **off** → JSON only)
- Does **not** flip JSON-off, delete existing files, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.task_snapshots_sqlite` / `PROMETHEUS_TASK_SNAPSHOTS_SQLITE` (default **off**) |
| Store | `runtime/store_migration.py` `legacy_task_snapshots` + upsert/get/latest/list/count/delete |
| Product path | `agents/task_machine.py` `write_snapshot` mirror |
| Inventory | `runtime/store_migration.py` task_snapshots note |
| Oracle suite | `backend/tests/test_s1_task_snapshots_sqlite.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_task_snapshots_sqlite tests.test_s1_agent_state_json_off tests.test_s1_agent_state_sqlite -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Task-snapshots JSON-off cutover~~ **Done (tree)** (Wave66) — opt-in only  
4. ~~Task-events JSONL → SQLite dual-write~~ **Done (tree)** (Wave67); ~~JSONL-off~~ **Done (tree)** (Wave68) — opt-in only  

Do **not** declare S1 Go from this evidence alone.
