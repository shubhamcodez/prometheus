# Wave74 — S4 learning-store JSONL-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave74-s4-learning-jsonl-off.json`](wave74-s4-learning-jsonl-off.json)  
**Pack:** [`s4-learning-jsonl-off.md`](s4-learning-jsonl-off.md)  
**Tests:** `backend/tests/test_s4_learning_jsonl_off.py` (**8 OK**) + regression `test_s4_learning_sqlite` (**8 OK**) + `test_s4_i08_lineage_deepen` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–73 packs **not** re-done. Wave73 learning SQLite dual-write **Done (tree)**. Highest-value closable residual under S2–S5 preference: **S4 learning JSONL-off cutover** (explicit leftover after Wave73 — SQLite-primary write/reload / skip `learning/*.jsonl` not claimed). Do **not** fake attested pilot Go.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–73 redo | **No** (excluded) |
| S4 learning JSONL-off cutover | **Yes** (opt-in flags default **off**; fail-closed without sqlite; unit-proven) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| S1–S5 flag product-on soak | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.learning_jsonl_off` / `PROMETHEUS_LEARNING_JSONL_OFF` | **Done** — default **off**; fail-closed without `learning_sqlite` |
| Skip `learning/*.jsonl` when jsonl_off armed | **Done** |
| SQLite-primary `list_practice` / `list_assessments` / `list_progress` | **Done** — ignores stale JSONL |
| `delete_owner` under jsonl_off | **Done** — SQLite purge + tombstone mirror; no JSONL rewrite |
| Inventory `learning` note | **Done** — JSONL-off honesty |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_jsonl_off tests.test_s4_learning_sqlite tests.test_s4_i08_lineage_deepen tests.test_learning_s4 tests.test_s4_pilot_ui -v
# Ran 47 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `learning/*.jsonl` files are **not** deleted when the flag is armed
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave74 |
| --- | --- |
| **S4** | Learning JSONL-off cutover foundations **Done (tree)**; dual-write + I-08 deepen unchanged; gate still **Not Go** (pilot / claims) |
| **S1** | Unchanged — Wave70 prompts md-off **Done (tree)**; gate **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No attested pilot / public skill claims  
- No product-default-on for learning sqlite or jsonl_off  
- JSONL-off is opt-in dual-path foundations — **not** an operator soak  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
