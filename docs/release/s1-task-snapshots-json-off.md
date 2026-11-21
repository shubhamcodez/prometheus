# S1 task-snapshots JSON-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave66  
**Verdict:** Opt-in task-snapshots JSON-off cutover **Done (tree)** (`test_s1_task_snapshots_json_off` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE66-S1-TASK-SNAPSHOTS-JSON-OFF.md`](WAVE66-S1-TASK-SNAPSHOTS-JSON-OFF.md)

## Spec Go criterion (slice)

After Wave65 task-snapshots SQLite dual-write, Master Spec §18.3 / PR-07 adjacency still listed **task-snapshots JSON-off** as residual — blocked on missing **SQLite-primary product path**:

- When `task_snapshots_json_off` is armed (and `task_snapshots_sqlite` on), `agents/task_machine.py` skips `memory/task-snapshots/*.json` writes
- `latest_snapshot` seeds from `legacy_task_snapshots` and ignores stale JSON on disk
- Defaults stay **safe** (flag **off** → JSON still written under dual-write; fail-closed without sqlite)
- Does **not** delete existing files, flip product-on, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.task_snapshots_json_off` / `PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF` (default **off**; fail-closed without sqlite) |
| Product path | `agents/task_machine.py` `write_snapshot` / `latest_snapshot` SQLite-primary when armed |
| Inventory | `runtime/store_migration.py` task_snapshots note |
| Oracle suite | `backend/tests/test_s1_task_snapshots_json_off.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_task_snapshots_json_off tests.test_s1_task_snapshots_sqlite tests.test_s1_agent_state_json_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `memory/task-snapshots/*.json` files are not deleted when the flag is armed  
4. ~~Task-events JSONL → SQLite dual-write~~ **Done (tree)** (Wave67); ~~JSONL-off~~ **Done (tree)** (Wave68)  

Do **not** declare S1 Go from this evidence alone.
