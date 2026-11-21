# S2 pack — orchestrator-schedules SQLite dual-write (Wave84)

**Status:** Done (tree) — dual-write foundations only. **S2 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `orchestrator_schedules_sqlite` / `PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE` (default **off**) |
| **Module** | `backend/agents/orchestrator_schedule.py` + `runtime/store_migration.py` `legacy_orchestrator_schedules` |
| **Tests** | `tests.test_s2_orchestrator_schedules_sqlite` **8 OK** |
| **Wave** | [`WAVE84-S2-ORCHESTRATOR-SCHEDULES-SQLITE.md`](WAVE84-S2-ORCHESTRATOR-SCHEDULES-SQLITE.md) |

## Scope closed

1. **Opt-in dual-write** — every successful `_save` syncs the full schedule list into `legacy_orchestrator_schedules` when armed; `orchestrator_schedules.json` remains written.
2. **Separate from effect ledger** — independent of `effect_ledger_sqlite` / JSONL-off (Wave22/53).
3. **Sync semantics** — full-list sync upserts kept ids and purges SQLite rows not in the list (including soft-disabled rows that remain in the JSON file).
4. **Inventory honesty** — `inventory_json_stores` includes `orchestrator_schedules` with Wave84 note.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s2_orchestrator_schedules_sqlite tests.test_orchestrator_schedule tests.test_s2_effect_ledger_jsonl_off -q
```

Expected: **8 OK** + **31 OK** + **9 OK**.

## Honest residuals (S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag default remains **off** — operator soak / product-on decision separate  
3. ~~Orchestrator-schedules JSON-off cutover~~ **Done (tree)** — Wave85 (`s2-orchestrator-schedules-json-off.md`)  
4. ~~`schedule_offers.json` dual-write~~ **Done (tree)** — Wave86 (`s2-schedule-offers-sqlite.md`); offers JSON-off deferred  
5. Existing `orchestrator_schedules.json` files are **not** deleted when the flag is armed  

Do **not** declare S2 Go from this evidence alone.
