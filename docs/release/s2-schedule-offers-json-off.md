# S2 pack — schedule-offers JSON-off cutover (Wave87)

**Status:** Done (tree) — JSON-off foundations only. **S2 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `schedule_offers_json_off` / `PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF` (default **off**; fail-closed without `schedule_offers_sqlite`) |
| **Module** | `backend/agents/orchestrator_schedule.py` + `config.schedule_offers_json_off_enabled` |
| **Tests** | `tests.test_s2_schedule_offers_json_off` **8 OK** |
| **Wave** | [`WAVE87-S2-SCHEDULE-OFFERS-JSON-OFF.md`](WAVE87-S2-SCHEDULE-OFFERS-JSON-OFF.md) |

## Scope closed

1. **Opt-in JSON-off** — `_write_offers` skips `schedule_offers.json` when armed; SQLite remains durable via Wave86 dual-write path.
2. **Fail-closed** — `schedule_offers_json_off_enabled()` is False unless `schedule_offers_sqlite` is also on.
3. **SQLite-primary reload** — `_read_offers` uses `list_product_schedule_offers`; stale `schedule_offers.json` ignored.
4. **Inventory honesty** — `inventory_json_stores` schedule_offers note includes JSON-off + fail-closed.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s2_schedule_offers_json_off tests.test_s2_schedule_offers_sqlite tests.test_s2_orchestrator_schedules_sqlite tests.test_s2_orchestrator_schedules_json_off tests.test_orchestrator_schedule tests.test_s2_effect_ledger_jsonl_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK** + **8 OK** + **31 OK** + **9 OK** = **72 OK**.

## Honest residuals (S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `schedule_offers.json` files are **not** deleted when the flag is armed  
4. Inventoried dual-write→JSON-off launch-slice store chain exhausted; next residual is leap / product-on / S4 attested pilot  

Do **not** declare S2 Go from this evidence alone.
