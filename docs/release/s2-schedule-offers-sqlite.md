# S2 pack — schedule-offers SQLite dual-write (Wave86)

**Status:** Done (tree) — dual-write foundations only. **S2 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `schedule_offers_sqlite` / `PROMETHEUS_SCHEDULE_OFFERS_SQLITE` (default **off**) |
| **Module** | `backend/agents/orchestrator_schedule.py` + `runtime/store_migration.py` `legacy_schedule_offers` |
| **Tests** | `tests.test_s2_schedule_offers_sqlite` **8 OK** |
| **Wave** | [`WAVE86-S2-SCHEDULE-OFFERS-SQLITE.md`](WAVE86-S2-SCHEDULE-OFFERS-SQLITE.md) |

## Scope closed

1. **Opt-in dual-write** — every successful `_write_offers` syncs the full offer map into `legacy_schedule_offers` when armed; `schedule_offers.json` remains written.
2. **Separate from orchestrator schedules** — independent of `orchestrator_schedules_sqlite` / JSON-off (Wave84/85).
3. **Sync semantics** — full-map sync upserts kept chat_ids and purges SQLite rows not in the map (including clear/decline).
4. **Inventory honesty** — `inventory_json_stores` includes `schedule_offers` with Wave86 note.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s2_schedule_offers_sqlite tests.test_s2_orchestrator_schedules_sqlite tests.test_s2_orchestrator_schedules_json_off tests.test_orchestrator_schedule tests.test_s2_effect_ledger_jsonl_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK** + **31 OK** + **9 OK**.

## Honest residuals (S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag default remains **off** — operator soak / product-on decision separate  
3. ~~Schedule-offers JSON-off cutover~~ **Done (tree)** — Wave87 (`s2-schedule-offers-json-off.md`)  
4. Existing `schedule_offers.json` files are **not** deleted when the flag is armed  

Do **not** declare S2 Go from this evidence alone.
