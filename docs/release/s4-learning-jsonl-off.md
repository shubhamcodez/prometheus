# S4 pack — learning-store JSONL-off cutover (Wave74)

**Status:** Done (tree) — JSONL-off foundations only. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `learning_jsonl_off` / `PROMETHEUS_LEARNING_JSONL_OFF` (default **off**; fail-closed without `learning_sqlite`) |
| **Prerequisite** | Wave73 `learning_sqlite` / `PROMETHEUS_LEARNING_SQLITE` |
| **Module** | `backend/learning/store.py` + `runtime/store_migration.py` `legacy_learning_records` |
| **Tests** | `tests.test_s4_learning_jsonl_off` **8 OK** |
| **Wave** | [`WAVE74-S4-LEARNING-JSONL-OFF.md`](WAVE74-S4-LEARNING-JSONL-OFF.md) |

## Scope closed

1. **Opt-in JSONL-off** — when armed with sqlite, append/delete skip `learning/*.jsonl`.
2. **SQLite-primary reload** — `list_practice` / `list_assessments` / `list_progress` ignore stale JSONL.
3. **Owner cascade** — `delete_owner` counts + purges SQLite, mirrors tombstone, does not rewrite JSONL.
4. **Inventory honesty** — `inventory_json_stores` notes JSONL-off + fail-closed.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_jsonl_off tests.test_s4_learning_sqlite tests.test_learning_s4 -q
```

Expected: **8 OK** + **8 OK** + **13 OK**.

## Honest residuals (S4 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `learning/*.jsonl` not deleted when armed  
4. Attested usability pilot / claim-eligibility still open  
5. ~~Protected grader / mutation suite~~ **Done (tree)** (Wave75) + ~~practice generator~~ **Done (tree)** (Wave76) + ~~historical-repo mining foundations~~ **Done (tree)** (Wave77) — residual = catalog attestation + live product mining / packaged soak / attested pilot

Do **not** declare S4 Go from this evidence alone.
