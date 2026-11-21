# Wave80 — S4 learning-consent SQLite dual-write foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave80-s4-learning-consent-sqlite.json`](wave80-s4-learning-consent-sqlite.json)  
**Pack:** [`s4-learning-consent-sqlite.md`](s4-learning-consent-sqlite.md)  
**Tests:** `backend/tests/test_s4_learning_consent_sqlite.py` (**8 OK**) + regression `test_s4_learning_sqlite` (**8 OK**) + `test_s4_learning_jsonl_off` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**) + I-08 lineage/deepen/unscoped (**24 OK**) → **71 OK** focused

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–79 packs **not** re-done. Wave79 packaged coding-sandbox soak **Done (tree)**. Highest-value closable residual under S2–S5 preference: **S4 `learning/consent.json` SQLite dual-write** (Wave73/74 covered practice/assessments/progress JSONL; ConsentStore stayed JSON-only; enroll/Coach/mining gate adjacency). Do **not** fake attested pilot Go or flip claim-eligibility attestation.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–79 redo | **No** (excluded) |
| S4 learning-consent SQLite dual-write | **Yes** (opt-in flag default **off**; unit-proven) |
| S4 learning-consent JSON-off cutover | **Deferred** (needs this dual-write first) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| Live historical-repo mining / NSIS soak | **No** (out-of-band) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.learning_consent_sqlite` / `PROMETHEUS_LEARNING_CONSENT_SQLITE` | **Done** — default **off**; separate from Wave73 `learning_sqlite` |
| `legacy_learning_consents` + upsert / list / sync | **Done** — additive `CREATE TABLE IF NOT EXISTS` (schema_version stays **2**) |
| `learning/consent.py` dual-write on `_save` (enroll/revoke) | **Done** — JSON still written |
| Inventory `learning` note (+ consent.json count) | **Done** — dual-write honesty |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_consent_sqlite tests.test_s4_learning_sqlite tests.test_s4_learning_jsonl_off tests.test_learning_s4 tests.test_s4_pilot_ui -q
# Ran 47 tests … OK

poetry run python -m unittest tests.test_s4_i08_lineage tests.test_s4_i08_lineage_deepen tests.test_s4_i08_unscoped_offsite -q
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag default remains **off** — operator soak / product-on decision separate
- Learning-consent JSON-off cutover not started
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- `heldout_grader_negatives` catalog row remains **`attested: false`**
- Live historical-repo mining / NSIS soak **not** claimed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave80 |
| --- | --- |
| **S4** | Learning-consent SQLite dual-write foundations **Done (tree)**; packaged soak + mining + grader + learning JSONL/SQLite + I-08 unchanged; gate still **Not Go** (pilot / claims) |
| **S1** | Unchanged — Wave70 prompts md-off **Done (tree)**; gate **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No attested pilot / public skill claims  
- No claim-eligibility attestation flip  
- No learning-consent JSON-off / product-default-on  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
