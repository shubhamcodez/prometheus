# Wave72 — S4 I-08 / PR-37 lineage deepen (chat/trace/screenshot + backup shred)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave72-s4-i08-lineage-deepen.json`](wave72-s4-i08-lineage-deepen.json)  
**Pack:** [`s4-i08-lineage-deepen.md`](s4-i08-lineage-deepen.md)  
**Tests:** `backend/tests/test_s4_i08_lineage_deepen.py` (**8 OK**) + regression `test_s4_i08_lineage` (**8 OK**) + `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–71 packs **not** re-done. Wave71 I-08 foundations **Done (tree)** with explicit deferred residuals: **full chat/trace/screenshot lineage traversal** + **physical backup shred**. Highest-value closable residual: deepen I-08 for those two Wave71 leftovers (unit-proven; honest offsite deferred).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–71 redo | **No** (excluded) |
| Chat / trace / screenshot / checkpoint / voice owner-tagged traversal | **Yes** |
| Physical local `backups/learning` shred | **Yes** (offsite marker stays deferred) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| S1–S5 flag product-on soak | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| Store register schema v2 + chat/trace/screenshot/checkpoint/voice kinds | **Done** |
| Owner-tagged purge across those product stores | **Done** — unscoped rows kept |
| Local `backups/learning` overwrite+unlink shred | **Done** — policy `immediate_local_shred_on_owner_delete` |
| `.external_residual` marker → honest `partial` / deferred | **Done** |
| Unit tests | **Done** — deepen **8 OK** + Wave71 **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_i08_lineage_deepen tests.test_s4_i08_lineage tests.test_learning_s4 tests.test_s4_pilot_ui -v
# Ran 39 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- Unscoped product-wide chat/trace wipe **not** claimed (owner-tagged only)
- Offsite/external backup residual still **deferred** when marker present
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave72 |
| --- | --- |
| **S4** | I-08 deepen **Done (tree)**; gate still **Not Go** (pilot / claims) |
| **S1** | Unchanged — Wave70 prompts md-off **Done (tree)**; gate **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No attested pilot / public skill claims  
- No unscoped product-wide chat/trace wipe  
- Offsite residual marker remains deferred, not destroyed  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
