# S1 pack — memory-strength SQLite dual-write (Wave82)

**Status:** Done (tree) — dual-write foundations only. **S1 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `memory_strength_sqlite` / `PROMETHEUS_MEMORY_STRENGTH_SQLITE` (default **off**) |
| **Module** | `backend/memory/store.py` + `runtime/store_migration.py` `legacy_memory_strength` |
| **Tests** | `tests.test_s1_memory_strength_sqlite` **8 OK** |
| **Wave** | [`WAVE82-S1-MEMORY-STRENGTH-SQLITE.md`](WAVE82-S1-MEMORY-STRENGTH-SQLITE.md) |

## Scope closed

1. **Opt-in dual-write** — reinforce / forget sync the strength overlay into `legacy_memory_strength` when armed; `strength.json` remains written.
2. **Separate from items** — independent of `memory_items_sqlite` / JSONL-off (Wave59/60).
3. **Sync semantics** — full-map sync upserts kept ids and purges SQLite rows not in the map.
4. **Inventory honesty** — `inventory_json_stores` includes `memory_strength` with Wave82 note.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_memory_strength_sqlite tests.test_s1_memory_items_sqlite tests.test_memory_bank -q
```

Expected: **8 OK** + **8 OK** + memory-bank suite OK.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag default remains **off** — operator soak / product-on decision separate  
3. Memory-strength JSON-off cutover — closed in Wave83 (`s1-memory-strength-json-off.md`)  
4. Existing `strength.json` files are **not** deleted when the flag is armed  

Do **not** declare S1 Go from this evidence alone.
