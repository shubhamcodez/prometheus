# S1 pack — memory-strength JSON-off cutover (Wave83)

**Status:** Done (tree) — JSON-off foundations only. **S1 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `memory_strength_json_off` / `PROMETHEUS_MEMORY_STRENGTH_JSON_OFF` (default **off**; fail-closed without `memory_strength_sqlite`) |
| **Module** | `backend/memory/store.py` + `config.memory_strength_json_off_enabled` |
| **Tests** | `tests.test_s1_memory_strength_json_off` **8 OK** |
| **Wave** | [`WAVE83-S1-MEMORY-STRENGTH-JSON-OFF.md`](WAVE83-S1-MEMORY-STRENGTH-JSON-OFF.md) |

## Scope closed

1. **Opt-in JSON-off** — reinforce / forget skip `strength.json` when armed; SQLite remains durable via Wave82 dual-write path.
2. **Fail-closed** — `memory_strength_json_off_enabled()` is False unless `memory_strength_sqlite` is also on.
3. **SQLite-primary reload** — `_read_strength_file` uses `list_product_memory_strength`; stale `strength.json` ignored.
4. **Inventory honesty** — `inventory_json_stores` memory_strength note includes JSON-off + fail-closed.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_memory_strength_json_off tests.test_s1_memory_strength_sqlite tests.test_memory_bank -q
```

Expected: **8 OK** + **8 OK** + memory-bank suite OK.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `strength.json` files are **not** deleted when the flag is armed  

Do **not** declare S1 Go from this evidence alone.
