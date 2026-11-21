# Wave79 — S4 packaged coding-sandbox soak foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave79-s4-packaged-sandbox-soak.json`](wave79-s4-packaged-sandbox-soak.json)  
**Pack:** [`s4-packaged-sandbox-soak.md`](s4-packaged-sandbox-soak.md)  
**Tests:** `backend/tests/test_s4_packaged_sandbox_soak.py` (**8 OK**) + regression `test_s4_practice_generator` (**8 OK**) + `test_s4_repo_mining` (**8 OK**) + `test_s4_protected_grader` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**) → **55 OK**

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–78 packs **not** re-done. Wave78 I-08 unscoped/offsite-when-marked **Done (tree)**. Highest-value closable residual under S2–S5 preference: **S4 packaged coding-sandbox soak** (explicit leftover in `s4-evidence.md` / WAVE76–78 — injectable runner foundations ≠ real `run_sandboxed_code` install/grade soak; TC-0337 adjacency). Do **not** fake attested pilot Go or flip claim-eligibility attestation.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–78 redo | **No** (excluded) |
| Packaged sandbox soak (real runner + install-reject + grade) | **Yes** |
| Live historical-repo mining product E2E | **No** (out-of-band; fixture mine→soak ≠ live mining) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results; catalog stays `attested: false`) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `learning/sandbox_soak.py` | **Done** — PracticeSandboxSoak; real runner only |
| Injectable runner refuse | **Done** — soak honesty |
| Install validate (TC-0337) | **Done** — `sandbox_install_failed` when reference cannot run cleanly |
| Packaged grade correct/wrong | **Done** — via `run_sandboxed_code` |
| Public soak redaction | **Done** — no gold / expected in `as_dict` |
| Mine fixture → soak | **Done** — `live_product_mining=false` |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_packaged_sandbox_soak tests.test_s4_practice_generator tests.test_s4_repo_mining tests.test_s4_protected_grader tests.test_learning_s4 tests.test_s4_pilot_ui -q
# Ran 55 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- `heldout_grader_negatives` catalog row remains **`attested: false`**
- Live historical-repo mining product E2E **not** claimed (fixture grant mine→soak ≠ live mining)
- NSIS / clean-lab installer packaged soak **not** claimed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave79 |
| --- | --- |
| **S4** | Packaged coding-sandbox soak foundations **Done (tree)**; mining + grader + learning JSONL/SQLite + I-08 unchanged; gate still **Not Go** (pilot / claims) |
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
- Fixture mine→soak ≠ live historical-repo mining product E2E  
- Coding-sandbox soak ≠ NSIS/installer / clean-lab packaged soak  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
