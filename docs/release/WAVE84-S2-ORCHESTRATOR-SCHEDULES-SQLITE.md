# Wave84 — S2 orchestrator-schedules SQLite dual-write foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave84-s2-orchestrator-schedules-sqlite.json`](wave84-s2-orchestrator-schedules-sqlite.json)  
**Pack:** [`s2-orchestrator-schedules-sqlite.md`](s2-orchestrator-schedules-sqlite.md)  
**Tests:** `backend/tests/test_s2_orchestrator_schedules_sqlite.py` (**8 OK**) + regression `test_orchestrator_schedule` (**31 OK**) + `test_s2_effect_ledger_jsonl_off` (**9 OK**) → **48 OK** focused

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–83 packs **not** re-done. Wave83 memory-strength JSON-off **Done (tree)**; attested pilot still open (not faked). Highest-value closable residual under S2–S5 preference: **S2 `memory/orchestrator_schedules.json` SQLite dual-write** — always-on deferred-turn durability stayed JSON-only after Wave53 effect-ledger JSONL-off. Do **not** fake S0–S5 Go or leap commit.

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–83 redo | **No** (excluded) |
| S2 orchestrator-schedules SQLite dual-write | **Yes** (opt-in flag default **off**; unit-proven) |
| Schedules JSON-off cutover | **Deferred** (next dual-write→off pattern) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.orchestrator_schedules_sqlite` / `PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE` | **Done** — default **off** |
| `legacy_orchestrator_schedules` MigrationStore table + upsert/sync/list | **Done** |
| `_save` mirror via `sync_product_orchestrator_schedules` | **Done** — JSON still written |
| Inventory `orchestrator_schedules` kind | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s2_orchestrator_schedules_sqlite tests.test_orchestrator_schedule tests.test_s2_effect_ledger_jsonl_off -q
# Ran 48 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag default remains **off** — operator soak / product-on decision separate
- Orchestrator-schedules JSON-off cutover — deferred
- `schedule_offers.json` dual-write not started
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave84 |
| --- | --- |
| **S1** | Unchanged — Wave83 memory-strength JSON-off **Done (tree)**; gate **Not Go** |
| **S2** | Orchestrator-schedules SQLite dual-write foundations **Done (tree)**; Wave53 effect-ledger JSONL-off unchanged; gate still **Not Go** |
| **S4** | Unchanged — Wave81 consent JSON-off **Done (tree)**; attested pilot open; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for orchestrator schedules sqlite  
- No schedules JSON-off  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
