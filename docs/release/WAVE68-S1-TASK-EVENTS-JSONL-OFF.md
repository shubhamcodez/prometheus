# Wave68 — S1 task-events JSONL-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave68-s1-task-events-jsonl-off.json`](wave68-s1-task-events-jsonl-off.json)  
**Tests:** `backend/tests/test_s1_task_events_jsonl_off.py` (**8 OK**) + regression `test_s1_task_events_sqlite` (**8 OK**) + `test_s1_task_snapshots_json_off` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–67 packs **not** re-done. Wave67 task-events SQLite dual-write **Done (tree)**. Highest-value closable residual: **task-events JSONL-off cutover** (explicit leftover after Wave67 — SQLite-primary write/reload / skip `memory/task-events/*.jsonl` not claimed).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–67 redo | **No** (excluded) |
| Task-events JSONL-off foundations | **Yes** (opt-in flags default **off**; unit-proven) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.task_events_jsonl_off` / `PROMETHEUS_TASK_EVENTS_JSONL_OFF` | **Done** — default **off**; fail-closed without sqlite |
| Skip `memory/task-events/*.jsonl` when jsonl_off armed | **Done** |
| SQLite-primary `list_task_events` | **Done** — ignores stale JSONL |
| Inventory notes JSONL-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

Distinct from `admission_store.task_events` (PR-08 admission journal).

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_task_events_jsonl_off tests.test_s1_task_events_sqlite tests.test_s1_task_snapshots_json_off -v
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `memory/task-events/*.jsonl` files are **not** deleted when the flag is armed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave68 |
| --- | --- |
| **S1** | Task-events JSONL-off cutover foundations **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for task-events sqlite or jsonl_off  
- F13/F24 residuals unchanged  
- JSONL-off is opt-in dual-path foundations — **not** an operator soak  
- Does **not** replace `admission_store.task_events`
