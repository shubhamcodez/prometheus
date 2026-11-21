# Wave73 — S4 learning-store SQLite dual-write foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave73-s4-learning-sqlite.json`](wave73-s4-learning-sqlite.json)  
**Pack:** [`s4-learning-sqlite.md`](s4-learning-sqlite.md)  
**Tests:** `backend/tests/test_s4_learning_sqlite.py` (**8 OK**) + regression `test_s4_i08_lineage` (**8 OK**) + `test_s4_i08_lineage_deepen` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–72 packs **not** re-done. Wave71–72 I-08 lineage register + deepen **Done (tree)** over JSONL-only `learning/*.jsonl`. Highest-value closable residual under S2–S5 preference: **S4 learning-store SQLite dual-write** (durable mirror for practice / assessments / progress / tombstones; JSONL-off deferred).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–72 redo | **No** (excluded) |
| S4 learning SQLite dual-write | **Yes** (opt-in flag default **off**; unit-proven) |
| S4 learning JSONL-off cutover | **Deferred** (needs this dual-write first) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| S1–S5 flag product-on soak | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.learning_sqlite` / `PROMETHEUS_LEARNING_SQLITE` | **Done** — default **off** |
| `legacy_learning_records` + upsert / list / owner purge | **Done** — additive `CREATE TABLE IF NOT EXISTS` (schema_version stays **2**) |
| `learning/store.py` dual-write on append + delete_owner | **Done** — JSONL still written |
| Inventory `learning` note | **Done** — dual-write honesty |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_sqlite tests.test_s4_i08_lineage tests.test_s4_i08_lineage_deepen tests.test_learning_s4 tests.test_s4_pilot_ui -v
# Ran 47 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag default remains **off** — operator soak / product-on decision separate
- Learning JSONL-off cutover not started
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave73 |
| --- | --- |
| **S4** | Learning SQLite dual-write foundations **Done (tree)**; I-08 deepen unchanged; gate still **Not Go** (pilot / claims) |
| **S1** | Unchanged — Wave70 prompts md-off **Done (tree)**; gate **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No attested pilot / public skill claims  
- No learning JSONL-off / product-default-on  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
