# Wave60 — S1 memory-items JSONL-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave60-s1-memory-items-jsonl-off.json`](wave60-s1-memory-items-jsonl-off.json)  
**Tests:** `backend/tests/test_s1_memory_items_jsonl_off.py` (**8 OK**) + regression `test_s1_memory_items_sqlite` (**8 OK**) + `test_s1_approvals_json_off` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–59 packs **not** re-done. Wave59 memory-items SQLite dual-write **Done (tree)**. Highest-value closable residual: **memory-items JSONL-off cutover** (explicit leftover after Wave59 — SQLite-primary reload / skip `items.jsonl` not claimed).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–59 redo | **No** (excluded) |
| Memory-items JSONL-off foundations | **Yes** (opt-in flags default **off**; unit-proven) |
| Bookmarks / agent-state dual-write | **Deferred** (separate residual) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.memory_items_jsonl_off` / `PROMETHEUS_MEMORY_ITEMS_JSONL_OFF` | **Done** — default **off**; fail-closed without sqlite |
| Skip `items.jsonl` when jsonl_off armed | **Done** |
| SQLite-primary reload (`list_alive_memory_items`) | **Done** — ignores stale JSONL |
| Delete under jsonl_off purges SQLite | **Done** |
| Inventory notes JSONL-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_memory_items_jsonl_off tests.test_s1_memory_items_sqlite tests.test_s1_approvals_json_off -v
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `items.jsonl` files are **not** deleted when the flag is armed
- Bookmarks / agent-state dual-write not started
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave60 |
| --- | --- |
| **S1** | Memory-items JSONL-off cutover foundations **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for sqlite or jsonl_off  
- F13/F24 residuals unchanged  
- JSONL-off is opt-in dual-path foundations — **not** an operator soak
