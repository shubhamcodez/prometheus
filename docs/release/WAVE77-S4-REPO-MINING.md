# Wave77 — S4 historical-repo mining foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave77-s4-repo-mining.json`](wave77-s4-repo-mining.json)  
**Pack:** [`s4-repo-mining.md`](s4-repo-mining.md)  
**Tests:** `backend/tests/test_s4_repo_mining.py` (**8 OK**) + regression `test_s4_practice_generator` (**8 OK**) + `test_s4_protected_grader` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**) → **47 OK**

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–76 packs **not** re-done. Wave76 practice generator **Done (tree)**. Highest-value closable residual under S2–S5 preference: **S4 historical-repo mining foundations** (explicit leftover in `s4-evidence.md` / WAVE76 — “live historical-repo mining” product E2E stays out-of-band; fixture/consented-grant mining is closable in-repo). Do **not** fake attested pilot Go or flip claim-eligibility attestation.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–76 redo | **No** (excluded) |
| S4 historical-repo mining (consent + MiningGrant + fixture patterns → PatternSource → generate) | **Yes** (deterministic fixture tree) |
| Live historical-repo mining product E2E / packaged soak | **No** (out-of-band; foundations ≠ live mining) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results; catalog stays `attested: false`) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `learning/repo_mining.py` | **Done** — MiningGrant, refuse_mining_path, load_pattern_dir, HistoricalRepoMiner.mine / mine_and_generate |
| Consent gate | **Done** — LearningDenied without enrollment |
| Grant / escape refuse | **Done** — unapproved grant, outside-grant path, symlink escape |
| Forbidden / binary / oversized refuse | **Done** |
| Sanitize on mine | **Done** — secrets/emails/home paths stripped into PatternSource |
| Wire to practice generator | **Done** — `source_kind=historical_approved`; never mastery_eligible; `live_mining=false` |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_repo_mining tests.test_s4_practice_generator tests.test_s4_protected_grader tests.test_learning_s4 tests.test_s4_pilot_ui -q
# Ran 47 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- `heldout_grader_negatives` catalog row remains **`attested: false`**
- Live historical-repo mining product E2E / packaged sandbox soak **not** claimed (fixture grant mining ≠ live mining)
- ~~I-08 unscoped wipe / offsite shred when marked~~ **Done (tree)** (Wave78)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave77 |
| --- | --- |
| **S4** | Repo-mining foundations **Done (tree)**; practice generator + protected grader + learning JSONL-off + SQLite + I-08 unchanged; gate still **Not Go** (pilot / claims) |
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
- Fixture/consented-grant mining foundations ≠ live historical-repo mining product E2E  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
