# S2 effect-ledger JSONL-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave53  
**Verdict:** Opt-in JSONL-off product path **Done (tree)** (`test_s2_effect_ledger_jsonl_off` **9 OK**). **S2 gate remains Not Go.**  
**Parent:** [`s2-evidence.md`](s2-evidence.md) · Wave pack [`WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md`](WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md)

## Spec Go criterion (slice)

After Wave22 dual-write foundations, Master Spec §5.2 / PR-17 adjacency still listed **JSONL-off cutover** as residual:

- Feature-flag path where SQLite WAL is product-authoritative for effects
- `effects/ledger.jsonl` is not written when the flag is armed
- Defaults stay **safe** (jsonl_off **off**; requires `effect_ledger_sqlite` on)
- Does **not** delete existing JSONL, flip product defaults, or claim S2 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag (default off) | `config.effect_ledger_jsonl_off` / `PROMETHEUS_EFFECT_LEDGER_JSONL_OFF` |
| Fail-closed | `effect_ledger_jsonl_off_enabled()` requires `effect_ledger_sqlite_enabled()` |
| Persist skip | `runtime/effect_ledger.py` `_persist_row_locked` |
| SQLite seed | `EffectLedgerStore.list_for_seed` + `_ensure_loaded_locked` |
| Inventory | `runtime/store_migration.py` effect_ledger_product note |
| Oracle suite | `backend/tests/test_s2_effect_ledger_jsonl_off.py` **9 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s2_effect_ledger_jsonl_off tests.test_s2_effect_ledger_writer -q
```

Expected: **9 OK** + **9 OK**.

## Honest residuals (S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Conversation-outbox / chat JSONL JSON-off~~ **Done (tree)** — see [`s1-conversation-outbox-chat-jsonl-off.md`](s1-conversation-outbox-chat-jsonl-off.md) / Wave54  
4. Existing `effects/ledger.jsonl` not deleted when flag armed  
5. Live Google provider reconcile E2E  

Do **not** declare S2 Go from this evidence alone.
