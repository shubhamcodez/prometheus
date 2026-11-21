# Wave71 — S4 I-08 / PR-37 cross-store lineage foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave71-s4-i08-lineage.json`](wave71-s4-i08-lineage.json)  
**Pack:** [`s4-i08-lineage.md`](s4-i08-lineage.md)  
**Tests:** `backend/tests/test_s4_i08_lineage.py` (**8 OK**) + regression `test_learning_s4` (**13 OK**) + `test_s4_pilot_ui` (**10 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–70 packs **not** re-done. S1 store dual-write / JSON(L)/md-off chain through Wave70 prompts markdown-off is **largely exhausted**. Highest-value closable residual: **S4 I-08 cross-store lineage** (explicitly deferred in Wave69/70 — store lineage register + verified deletion/export + restore tombstone reconcile).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–70 redo | **No** (excluded) |
| S4 I-08 cross-store lineage foundations | **Yes** (unit-proven; honest deferred backups) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| S1–S5 flag product-on soak | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `runtime/lineage.py` store lineage register | **Done** — learning / memory / backup / owner tombstones |
| Verified deletion report (`complete` / `partial` + `deferred`) | **Done** — cascades learning + consent + learning-tagged memory |
| Owner tombstones under `<data>/lineage/` | **Done** |
| Learning export (`GET /learning/export`) | **Done** — scores / evidence / consent; claims denied |
| Restore tombstone reconcile | **Done** — blocks resurrect via backup import |
| `GET /learning/lineage` register snapshot | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_i08_lineage tests.test_learning_s4 tests.test_s4_pilot_ui -v
# Ran 31 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- Physical backup shred / full chat+trace+screenshot lineage traversal not claimed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave71 |
| --- | --- |
| **S4** | I-08 cross-store lineage foundations **Done (tree)**; gate still **Not Go** (pilot / claims) |
| **S1** | Unchanged — Wave70 prompts md-off **Done (tree)**; gate **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No attested pilot / public skill claims  
- Backup copies reported **deferred**, not destroyed  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
