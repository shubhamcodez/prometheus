# Wave85 — S2 orchestrator-schedules JSON-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave85-s2-orchestrator-schedules-json-off.json`](wave85-s2-orchestrator-schedules-json-off.json)  
**Pack:** [`s2-orchestrator-schedules-json-off.md`](s2-orchestrator-schedules-json-off.md)  
**Tests:** `backend/tests/test_s2_orchestrator_schedules_json_off.py` (**8 OK**) + regression `test_s2_orchestrator_schedules_sqlite` (**8 OK**) + `test_orchestrator_schedule` (**31 OK**) + `test_s2_effect_ledger_jsonl_off` (**9 OK**) → **56 OK** focused

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–84 packs **not** re-done. Wave84 orchestrator-schedules SQLite dual-write **Done (tree)**; deferred residual was **schedules JSON-off**. Highest-value closable residual under S2–S5 preference: **S2 `memory/orchestrator_schedules.json` JSON-off cutover** (opt-in fail-closed without `orchestrator_schedules_sqlite`, SQLite-primary reload, skip JSON). `schedule_offers.json` dual-write is adjacent but needs its own dual-write foundations first → **one residual**. Do **not** fake S0–S5 Go or leap commit. Attested pilot still open (not faked).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–84 redo | **No** (excluded) |
| S2 orchestrator-schedules JSON-off cutover | **Yes** (opt-in flag default **off**; fail-closed; unit-proven) |
| `schedule_offers.json` dual-write | **Deferred** (separate dual-write foundations) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.orchestrator_schedules_json_off` / `PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF` | **Done** — default **off**; fail-closed without `orchestrator_schedules_sqlite` |
| Skip `orchestrator_schedules.json` when json_off armed | **Done** |
| SQLite-primary reload (`list_product_orchestrator_schedules`) | **Done** — ignores stale JSON |
| Soft-disable under json_off updates SQLite; reload stays disabled | **Done** |
| Inventory notes JSON-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s2_orchestrator_schedules_json_off tests.test_s2_orchestrator_schedules_sqlite tests.test_orchestrator_schedule tests.test_s2_effect_ledger_jsonl_off -q
# Ran 56 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `orchestrator_schedules.json` files are **not** deleted when the flag is armed
- ~~`schedule_offers.json` dual-write~~ **Done (tree)** — Wave86; offers JSON-off deferred
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave85 |
| --- | --- |
| **S1** | Unchanged — Wave83 memory-strength JSON-off **Done (tree)**; gate **Not Go** |
| **S2** | Orchestrator-schedules JSON-off cutover foundations **Done (tree)**; Wave84 dual-write + Wave53 effect-ledger JSONL-off unchanged; gate still **Not Go** |
| **S4** | Unchanged — Wave81 consent JSON-off **Done (tree)**; attested pilot open; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for orchestrator schedules sqlite or json_off  
- No wipe of existing `orchestrator_schedules.json`  
- No `schedule_offers.json` dual-write  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
