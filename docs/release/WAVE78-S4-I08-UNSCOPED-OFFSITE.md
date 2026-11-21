# Wave78 — S4 I-08 unscoped wipe + offsite shred when marked

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave78-s4-i08-unscoped-offsite.json`](wave78-s4-i08-unscoped-offsite.json)  
**Pack:** [`s4-i08-unscoped-offsite.md`](s4-i08-unscoped-offsite.md)  
**Tests:** `backend/tests/test_s4_i08_unscoped_offsite.py` (**8 OK**) + regression `test_s4_i08_lineage_deepen` (**8 OK**) + `test_s4_i08_lineage` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**) → **47 OK**

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–77 packs **not** re-done. Wave77 historical-repo mining **Done (tree)**. Highest-value closable residual under S2–S5 preference: **S4 I-08 unscoped wipe / offsite shred when marked** (explicit leftover in `s4-evidence.md` / WAVE77). Do **not** fake attested pilot Go or flip claim-eligibility attestation.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–77 redo | **No** (excluded) |
| I-08 unscoped wipe when `lineage/.authorize_unscoped_wipe` present | **Yes** |
| I-08 offsite shred when `.authorize_offsite_shred` + `.external_residual` | **Yes** (operator attestation; not remote-tape proof) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results; catalog stays `attested: false`) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| Register schema v3 / wave 78 + marker catalog | **Done** |
| Default owner delete keeps unscoped rows | **Done** (unchanged Wave72 honesty) |
| `lineage/.authorize_unscoped_wipe` → unscoped product purge + marker shred | **Done** |
| Fail-closed wipe without marker | **Done** |
| `.external_residual` alone → still `partial` / deferred | **Done** |
| `.authorize_offsite_shred` + residual → complete + attested clearance | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_i08_unscoped_offsite tests.test_s4_i08_lineage_deepen tests.test_s4_i08_lineage tests.test_learning_s4 tests.test_s4_pilot_ui -q
# Ran 47 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- `heldout_grader_negatives` catalog row remains **`attested: false`**
- Live historical-repo mining product E2E / packaged sandbox soak **not** claimed
- Offsite clearance is **operator attestation** only — not remote-tape / cloud-backup destruction proof
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave78 |
| --- | --- |
| **S4** | I-08 unscoped/offsite-when-marked foundations **Done (tree)**; mining + grader + learning JSONL/SQLite + I-08 deepen unchanged; gate still **Not Go** (pilot / claims) |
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
- Operator-attested offsite marker clearance ≠ remote tape / cloud backup destruction proof  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
