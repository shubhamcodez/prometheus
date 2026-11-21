# Wave67 — S1 task-events SQLite dual-write foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave67-s1-task-events-sqlite.json`](wave67-s1-task-events-sqlite.json)  
**Tests:** `backend/tests/test_s1_task_events_sqlite.py` (**8 OK**) + regression `test_s1_task_snapshots_json_off` (**8 OK**) + `test_s1_task_snapshots_sqlite` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–66 packs **not** re-done. Wave66 task-snapshots JSON-off **Done (tree)**. Highest-value closable residual: **task-events product dual-write** (explicit leftover after Wave65/66 — JSONL writers + new `legacy_task_events` table/flag). JSONL-off is tightly related but kept as a **separate residual** (Wave65→66 pattern: dual-write first).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–66 redo | **No** (excluded) |
| Task-events SQLite dual-write | **Yes** (opt-in flag default **off**; unit-proven) |
| Task-events JSONL-off | **Deferred** (needs this dual-write first; separate residual) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.task_events_sqlite` / `PROMETHEUS_TASK_EVENTS_SQLITE` | **Done** — default **off** |
| `MigrationStore` `legacy_task_events` + upsert/get/list/count/delete | **Done** |
| `agents/task_machine.py` dual-write on `append_task_event` | **Done** — JSONL still written |
| Inventory task_events note | **Done** — dual-write honesty |
| Unit tests | **Done** — **8 OK** |

Distinct from `admission_store.task_events` (PR-08 admission journal).

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_task_events_sqlite tests.test_s1_task_snapshots_json_off tests.test_s1_task_snapshots_sqlite -v
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- ~~Task-events JSONL-off cutover~~ **Done (tree)** (Wave68)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave67 |
| --- | --- |
| **S1** | Task-events SQLite dual-write foundations **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for task-events sqlite  
- F13/F24 residuals unchanged  
- Dual-write is opt-in foundations — JSONL-off closed in Wave68; **not** operator soak  
- Does **not** replace `admission_store.task_events`
