# Wave66 — S1 task-snapshots JSON-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave66-s1-task-snapshots-json-off.json`](wave66-s1-task-snapshots-json-off.json)  
**Tests:** `backend/tests/test_s1_task_snapshots_json_off.py` (**8 OK**) + regression `test_s1_task_snapshots_sqlite` (**8 OK**) + `test_s1_agent_state_json_off` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–65 packs **not** re-done. Wave65 task-snapshots SQLite dual-write **Done (tree)**. Highest-value closable residual: **task-snapshots JSON-off cutover** (explicit leftover after Wave65 — SQLite-primary write/reload / skip `memory/task-snapshots/*.json` not claimed). Task-events SQLite dual-write is a sibling residual (separate JSONL writers + new table/flag) — **deferred** to keep one residual.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–65 redo | **No** (excluded) |
| Task-snapshots JSON-off foundations | **Yes** (opt-in flags default **off**; unit-proven) |
| Task-events JSONL → SQLite dual-write | **Deferred** (sibling residual; not this cutover) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.task_snapshots_json_off` / `PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF` | **Done** — default **off**; fail-closed without sqlite |
| Skip `memory/task-snapshots/*.json` when json_off armed | **Done** |
| SQLite-primary `latest_snapshot` | **Done** — ignores stale JSON |
| Inventory notes JSON-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_task_snapshots_json_off tests.test_s1_task_snapshots_sqlite tests.test_s1_agent_state_json_off -v
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `memory/task-snapshots/*.json` files are **not** deleted when the flag is armed
- ~~Task-events JSONL → SQLite dual-write~~ **Done (tree)** (Wave67); ~~JSONL-off~~ **Done (tree)** (Wave68)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave66 |
| --- | --- |
| **S1** | Task-snapshots JSON-off cutover foundations **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for task-snapshots sqlite or json_off  
- F13/F24 residuals unchanged  
- JSON-off is opt-in dual-path foundations — **not** an operator soak  
- ~~Task-events SQLite dual-write~~ Wave67; ~~JSONL-off~~ Wave68
