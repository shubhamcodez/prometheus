# Wave65 — S1 task-snapshots SQLite dual-write foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave65-s1-task-snapshots-sqlite.json`](wave65-s1-task-snapshots-sqlite.json)  
**Tests:** `backend/tests/test_s1_task_snapshots_sqlite.py` (**8 OK**) + regression `test_s1_agent_state_json_off` (**8 OK**) + `test_s1_agent_state_sqlite` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–64 packs **not** re-done. Wave64 agent-state JSON-off **Done (tree)**. Highest-value closable residual: **task-snapshots product dual-write** (inventory previously `inventory_only`; F10/PR-07 snapshot JSON stub until SQLite WAL).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–64 redo | **No** (excluded) |
| Task-snapshots SQLite dual-write | **Yes** (opt-in flag default **off**; unit-proven) |
| Task-snapshots JSON-off | **Deferred** (needs this dual-write first; separate residual) |
| Task-events JSONL → SQLite | **Deferred** (sibling residual; not this wave) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.task_snapshots_sqlite` / `PROMETHEUS_TASK_SNAPSHOTS_SQLITE` | **Done** — default **off** |
| `MigrationStore` `legacy_task_snapshots` + upsert/get/latest/list/count/delete | **Done** |
| `agents/task_machine.py` dual-write on `write_snapshot` | **Done** — JSON still written |
| Inventory task_snapshots note | **Done** — dual-write honesty |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_task_snapshots_sqlite tests.test_s1_agent_state_json_off tests.test_s1_agent_state_sqlite -v
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- ~~Task-snapshots JSON-off cutover~~ **Done (tree)** (Wave66)
- ~~Task-events JSONL → SQLite dual-write~~ **Done (tree)** (Wave67); ~~JSONL-off~~ **Done (tree)** (Wave68)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave65 |
| --- | --- |
| **S1** | Task-snapshots SQLite dual-write foundations **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for task-snapshots sqlite  
- F13/F24 residuals unchanged  
- Dual-write is opt-in foundations — **not** JSON-off or operator soak
