# S2 pack — orchestrator-schedules JSON-off cutover (Wave85)

**Status:** Done (tree) — JSON-off foundations only. **S2 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `orchestrator_schedules_json_off` / `PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF` (default **off**; fail-closed without `orchestrator_schedules_sqlite`) |
| **Module** | `backend/agents/orchestrator_schedule.py` + `config.orchestrator_schedules_json_off_enabled` |
| **Tests** | `tests.test_s2_orchestrator_schedules_json_off` **8 OK** |
| **Wave** | [`WAVE85-S2-ORCHESTRATOR-SCHEDULES-JSON-OFF.md`](WAVE85-S2-ORCHESTRATOR-SCHEDULES-JSON-OFF.md) |

## Scope closed

1. **Opt-in JSON-off** — `_save` skips `orchestrator_schedules.json` when armed; SQLite remains durable via Wave84 dual-write path.
2. **Fail-closed** — `orchestrator_schedules_json_off_enabled()` is False unless `orchestrator_schedules_sqlite` is also on.
3. **SQLite-primary reload** — `_load` uses `list_product_orchestrator_schedules`; stale `orchestrator_schedules.json` ignored.
4. **Inventory honesty** — `inventory_json_stores` orchestrator_schedules note includes JSON-off + fail-closed.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s2_orchestrator_schedules_json_off tests.test_s2_orchestrator_schedules_sqlite tests.test_orchestrator_schedule tests.test_s2_effect_ledger_jsonl_off -q
```

Expected: **8 OK** + **8 OK** + **31 OK** + **9 OK** = **56 OK**.

## Honest residuals (S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `orchestrator_schedules.json` files are **not** deleted when the flag is armed  
4. ~~`schedule_offers.json` dual-write~~ **Done (tree)** — Wave86 (`s2-schedule-offers-sqlite.md`); ~~offers JSON-off~~ **Done (tree)** — Wave87 (`s2-schedule-offers-json-off.md`)  

Do **not** declare S2 Go from this evidence alone.
