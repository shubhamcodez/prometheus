# S4 pack — learning-consent SQLite dual-write (Wave80)

**Status:** Done (tree) — dual-write foundations only. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `learning_consent_sqlite` / `PROMETHEUS_LEARNING_CONSENT_SQLITE` (default **off**) |
| **Module** | `backend/learning/consent.py` + `runtime/store_migration.py` `legacy_learning_consents` |
| **Tests** | `tests.test_s4_learning_consent_sqlite` **8 OK** |
| **Wave** | [`WAVE80-S4-LEARNING-CONSENT-SQLITE.md`](WAVE80-S4-LEARNING-CONSENT-SQLITE.md) |

## Scope closed

1. **Opt-in dual-write** — enroll/revoke `_save` syncs the full consent list into SQLite; `consent.json` still written.
2. **Separate table** — `legacy_learning_consents` (not Wave73 `legacy_learning_records`) so LearningStore owner purge does not wipe consent mirrors.
3. **Inventory honesty** — `inventory_json_stores` learning note includes consent flag; consent.json rows counted.
4. **Stable consent ids** — upsert key = `consent_id`.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_consent_sqlite tests.test_s4_learning_sqlite tests.test_learning_s4 -q
```

Expected: **8 OK** + **8 OK** + **13 OK**.

## Honest residuals (S4 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag default remains **off** — operator soak / product-on decision separate  
3. Learning-consent JSON-off cutover — closed in Wave81 (`s4-learning-consent-json-off.md`)  
4. Attested usability pilot / claim-eligibility still open  

Do **not** declare S4 Go from this evidence alone.
