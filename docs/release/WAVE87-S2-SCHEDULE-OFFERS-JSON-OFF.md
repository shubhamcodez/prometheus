# Wave87 — S2 schedule-offers JSON-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave87-s2-schedule-offers-json-off.json`](wave87-s2-schedule-offers-json-off.json)  
**Pack:** [`s2-schedule-offers-json-off.md`](s2-schedule-offers-json-off.md)  
**Tests:** `backend/tests/test_s2_schedule_offers_json_off.py` (**8 OK**) + regression `test_s2_schedule_offers_sqlite` (**8 OK**) + `test_s2_orchestrator_schedules_sqlite` (**8 OK**) + `test_s2_orchestrator_schedules_json_off` (**8 OK**) + `test_orchestrator_schedule` (**31 OK**) + `test_s2_effect_ledger_jsonl_off` (**9 OK**) → **72 OK** focused

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–86 packs **not** re-done. Wave86 schedule-offers SQLite dual-write **Done (tree)**; deferred residual was **offers JSON-off**. Highest-value closable residual under S2–S5 preference: **S2 `memory/schedule_offers.json` JSON-off cutover** (opt-in fail-closed without `schedule_offers_sqlite`, SQLite-primary reload, skip JSON). Do **not** fake S0–S5 Go or leap commit. Attested pilot still open (not faked).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–86 redo | **No** (excluded) |
| S2 schedule-offers JSON-off cutover | **Yes** (opt-in flag default **off**; fail-closed; unit-proven) |
| Product-on soak / flag defaults on | **No** (operator decision) |
| S4 attested pilot / claim-eligibility | **No** (out-of-band pilot results) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.schedule_offers_json_off` / `PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF` | **Done** — default **off**; fail-closed without `schedule_offers_sqlite` |
| Skip `schedule_offers.json` when json_off armed | **Done** |
| SQLite-primary reload (`list_product_schedule_offers`) | **Done** — ignores stale JSON |
| `clear_offer` under json_off updates SQLite; reload stays cleared | **Done** |
| Inventory notes JSON-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s2_schedule_offers_json_off tests.test_s2_schedule_offers_sqlite tests.test_s2_orchestrator_schedules_sqlite tests.test_s2_orchestrator_schedules_json_off tests.test_orchestrator_schedule tests.test_s2_effect_ledger_jsonl_off -q
# Ran 72 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `schedule_offers.json` files are **not** deleted when the flag is armed
- Inventoried S1/S2 dual-write→JSON-off launch-slice chain for `inventory_json_stores` kinds is exhausted after this wave; next closable residual is out-of-band (leap / product-on soak / S4 attested pilot) rather than another dual-write pair
- Attested usability pilot / claim-eligibility still open → **S4 Not Go**
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave87 |
| --- | --- |
| **S1** | Unchanged — Wave83 memory-strength JSON-off **Done (tree)**; gate **Not Go** |
| **S2** | Schedule-offers JSON-off cutover foundations **Done (tree)**; Wave86 dual-write + Wave84/85 schedules + Wave53 effect-ledger JSONL-off unchanged; gate still **Not Go** |
| **S4** | Unchanged — Wave81 consent JSON-off **Done (tree)**; attested pilot open; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for schedule offers sqlite or json_off  
- No wipe of existing `schedule_offers.json`  
- Does **not** invent Landlock/Seatbelt/elevated firewall / clean-lab Done  
