# Wave75 — S4 protected grader + provenance/mutation deepen

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave75-s4-protected-grader.json`](wave75-s4-protected-grader.json)  
**Pack:** [`s4-protected-grader.md`](s4-protected-grader.md)  
**Tests:** `backend/tests/test_s4_protected_grader.py` (**8 OK**) + regression `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**) + `test_s4_learning_jsonl_off` (**8 OK**) + `test_s4_learning_sqlite` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–74 packs **not** re-done. Wave74 learning JSONL-off **Done (tree)**. Highest-value closable residual under S2–S5 preference: **S4 protected grader + broader provenance/mutation suite** (explicit leftover in `s4-evidence.md` / WAVE44 “Protected grader deepen” — unit foundations beyond caller-supplied booleans). Do **not** fake attested pilot Go or flip claim-eligibility attestation.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–74 redo | **No** (excluded) |
| S4 protected grader / mutation / noncanonical / seal | **Yes** (deterministic in-process; unit-proven) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results; catalog stays `attested: false`) |
| S1–S5 flag product-on soak | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `learning/protected_grader.py` | **Done** — freeze seal, gold-leak refuse, validation suite, grade_attempt |
| Hidden + mutation behavioral cases | **Done** — baseline fail / reference pass / mutation inputs |
| Noncanonical acceptance | **Done** — alternate correct solutions accepted |
| Hardcoded gold + altered seal refuse | **Done** — fail-closed at grade time |
| Learner-facing grade payload hides gold/expected | **Done** |
| `PracticeService.create_from_protected` / `grade_protected` | **Done** — suite-driven gates; never mastery_eligible |
| Assessment uncertainty calibration note | **Done** — `unreliable_below_5` + held_out_disjoint |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_protected_grader tests.test_learning_s4 tests.test_s4_pilot_ui tests.test_s4_learning_jsonl_off tests.test_s4_learning_sqlite -q
# Ran 47 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- `heldout_grader_negatives` catalog row remains **`attested: false`** (foundations ≠ attestation)
- Full coding-sandbox / repo-pattern practice generator E2E not claimed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave75 |
| --- | --- |
| **S4** | Protected grader foundations **Done (tree)**; learning JSONL-off + SQLite + I-08 unchanged; gate still **Not Go** (pilot / claims) |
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
- In-process protected grader ≠ full sandbox coding E2E  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
