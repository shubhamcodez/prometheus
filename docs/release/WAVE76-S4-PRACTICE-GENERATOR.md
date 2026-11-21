# Wave76 — S4 coding practice generator / sandbox grade foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave76-s4-practice-generator.json`](wave76-s4-practice-generator.json)  
**Pack:** [`s4-practice-generator.md`](s4-practice-generator.md)  
**Tests:** `backend/tests/test_s4_practice_generator.py` (**8 OK**) + regression `test_s4_protected_grader` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–75 packs **not** re-done. Wave75 protected grader **Done (tree)**. Highest-value closable residual under S2–S5 preference: **S4 coding practice generator** (explicit leftover in `s4-evidence.md` / WAVE75 — “sandbox generator E2E” / §15.4 repo-pattern synthesis). Do **not** fake attested pilot Go or flip claim-eligibility attestation.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–75 redo | **No** (excluded) |
| S4 practice generator (sanitize → novelize → protected fixture → freeze → sandbox grade) | **Yes** (deterministic in-process + injectable sandbox runner) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results; catalog stays `attested: false`) |
| Live historical-repo mining product E2E | **No** (out-of-band / soak; foundations ≠ live mining) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `learning/practice_generator.py` | **Done** — PatternSource, refuse_unsafe, sanitize, novelize, generate, grade_in_sandbox |
| Forbidden source refuse | **Done** — medical/financial/intimate/proprietary markers + unapproved |
| Secret / private-ID strip | **Done** — `redact_text` + home-path → `/practice/workspace` |
| Novel safe variant | **Done** — entry rename `practice_<skill>_<entry>_<digest>` |
| Protected validate + freeze | **Done** — wires `PracticeService.create_from_protected` |
| Sandbox grade path | **Done** — harness + injectable runner; gold/seal refuse; never mastery_eligible |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_practice_generator tests.test_s4_protected_grader tests.test_learning_s4 tests.test_s4_pilot_ui -q
# Ran 39 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- `heldout_grader_negatives` catalog row remains **`attested: false`**
- Live historical-repo mining / packaged sandbox soak not claimed (injectable runner foundations ≠ live mining E2E)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave76 |
| --- | --- |
| **S4** | Practice generator foundations **Done (tree)**; protected grader + learning JSONL-off + SQLite + I-08 unchanged; gate still **Not Go** (pilot / claims) |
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
- Injectable sandbox runner foundations ≠ live historical-repo mining product E2E  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
