# S4 pack — learning-consent JSON-off cutover (Wave81)

**Status:** Done (tree) — JSON-off foundations only. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Flag** | `learning_consent_json_off` / `PROMETHEUS_LEARNING_CONSENT_JSON_OFF` (default **off**; fail-closed without `learning_consent_sqlite`) |
| **Module** | `backend/learning/consent.py` + `config.learning_consent_json_off_enabled` |
| **Tests** | `tests.test_s4_learning_consent_json_off` **8 OK** |
| **Wave** | [`WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md`](WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md) |

## Scope closed

1. **Opt-in JSON-off** — enroll/revoke skip `consent.json` when armed; SQLite remains durable via Wave80 dual-write path.
2. **Fail-closed** — `learning_consent_json_off_enabled()` is False unless `learning_consent_sqlite` is also on.
3. **SQLite-primary reload** — `_load` uses `list_product_learning_consents`; stale `consent.json` ignored.
4. **Inventory honesty** — `inventory_json_stores` learning note includes JSON-off + fail-closed.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_learning_consent_json_off tests.test_s4_learning_consent_sqlite tests.test_learning_s4 -q
```

Expected: **8 OK** + **8 OK** + **13 OK**.

## Honest residuals (S4 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `consent.json` files are **not** deleted when the flag is armed  
4. Attested usability pilot / claim-eligibility still open  

Do **not** declare S4 Go from this evidence alone.
