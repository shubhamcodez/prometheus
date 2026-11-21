# Wave81 — S4 learning-consent JSON-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave81-s4-learning-consent-json-off.json`](wave81-s4-learning-consent-json-off.json)  
**Pack:** [`s4-learning-consent-json-off.md`](s4-learning-consent-json-off.md)  
**Tests:** `backend/tests/test_s4_learning_consent_json_off.py` (**8 OK**) + regression `test_s4_learning_consent_sqlite` (**8 OK**) + `test_s4_learning_sqlite` (**8 OK**) + `test_s4_learning_jsonl_off` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**) + I-08 lineage/deepen/unscoped (**24 OK**) → **79 OK** focused

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–80 packs **not** re-done. Wave80 learning-consent SQLite dual-write **Done (tree)**; deferred residual was **consent JSON-off**. Highest-value closable residual under S2–S5 preference: **S4 `learning/consent.json` JSON-off cutover** (opt-in fail-closed without `learning_consent_sqlite`, SQLite-primary reload, skip `consent.json`). Do **not** fake attested pilot Go or flip claim-eligibility attestation.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–80 redo | **No** (excluded) |
| S4 learning-consent JSON-off cutover | **Yes** (opt-in flag default **off**; fail-closed; unit-proven) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| Live historical-repo mining / NSIS soak | **No** (out-of-band) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.learning_consent_json_off` / `PROMETHEUS_LEARNING_CONSENT_JSON_OFF` | **Done** — default **off**; fail-closed without `learning_consent_sqlite` |
| Skip `consent.json` when json_off armed | **Done** |
| SQLite-primary reload (`list_product_learning_consents`) | **Done** — ignores stale JSON |
| Revoke under json_off updates SQLite; reload stays revoked | **Done** |
| Inventory notes JSON-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_consent_json_off tests.test_s4_learning_consent_sqlite tests.test_s4_learning_sqlite tests.test_s4_learning_jsonl_off tests.test_learning_s4 tests.test_s4_pilot_ui -q
# Ran 55 tests … OK

poetry run python -m unittest tests.test_s4_i08_lineage tests.test_s4_i08_lineage_deepen tests.test_s4_i08_unscoped_offsite -q
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `consent.json` files are **not** deleted when the flag is armed
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- `heldout_grader_negatives` catalog row remains **`attested: false`**
- Live historical-repo mining / NSIS soak **not** claimed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave81 |
| --- | --- |
| **S4** | Learning-consent JSON-off cutover foundations **Done (tree)**; dual-write + packaged soak + mining + grader + learning JSONL/SQLite + I-08 unchanged; gate still **Not Go** (pilot / claims) |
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
- No product-default-on for consent sqlite or json_off  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
