# S4 pack — learning-store SQLite dual-write (Wave73)

**Status:** Done (tree) — dual-write foundations only. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `learning_sqlite` / `PROMETHEUS_LEARNING_SQLITE` (default **off**) |
| **Module** | `backend/learning/store.py` + `runtime/store_migration.py` `legacy_learning_records` |
| **Tests** | `tests.test_s4_learning_sqlite` **8 OK** |
| **Wave** | [`WAVE73-S4-LEARNING-SQLITE.md`](WAVE73-S4-LEARNING-SQLITE.md) |

## Scope closed

1. **Opt-in dual-write** — practice / assessments / progress appends mirror into SQLite; JSONL still written.
2. **Owner cascade** — `delete_owner` purges SQLite rows for that owner, then mirrors the learning tombstone.
3. **Inventory honesty** — `inventory_json_stores` includes `learning` with flag note.
4. **Stable record ids** — `practice_item:` / `practice_grade:` / `assessment:` / `progress:` / hash fallback.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_sqlite tests.test_s4_i08_lineage_deepen tests.test_learning_s4 -q
```

Expected: **8 OK** + **8 OK** + **13 OK**.

## Honest residuals (S4 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag default remains **off** — operator soak / product-on decision separate  
3. ~~Learning JSONL-off cutover~~ **Done (tree)** (Wave74) — residual = product-on soak  
4. Attested usability pilot / claim-eligibility still open  

Do **not** declare S4 Go from this evidence alone.
