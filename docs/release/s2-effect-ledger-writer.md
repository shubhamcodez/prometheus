# S2/PR-17 effect-ledger product writer dual-path — foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave22  
**Verdict:** Effect-ledger product writer dual-path foundations **Done (tree)** (`test_s2_effect_ledger_writer` **9 OK**; sibling focused batch **61 OK**). **S2 gate remains Not Go.**  
**Parent:** [`s2-evidence.md`](s2-evidence.md) · [`s2-external-zero-dupe.md`](s2-external-zero-dupe.md)

## Spec Go criterion (slice)

Master Spec §5.2 / PR-17 / ADR-06 adjacency after Wave21 conversation-outbox migration:

- Feature-flag dual-write of product `effects/ledger.jsonl` rows into SQLite WAL (`runtime.effect_ledger_store`)
- Defaults stay **safe** (flag **off**); JSONL remains the product writer unless opted in
- Dual-read prefers SQLite when flag on; inventory notes the product dual-write path
- Does **not** stop JSONL writes, flip product default on, live Google reconcile, leap, Actions, installer, Playwright, or attested pilot

## What landed

| Piece | Path |
| --- | --- |
| Flag (default off) | `config.effect_ledger_sqlite` / `PROMETHEUS_EFFECT_LEDGER_SQLITE` |
| SQLite WAL store | `backend/runtime/effect_ledger_store.py` — `effects` table (Master Spec §5.2 adjacency) |
| Dual-path wrapper | `backend/runtime/effect_ledger.py` — JSONL always; mirror + dual-read when flag on |
| Inventory note | `runtime.store_migration.inventory_json_stores` → `effect_ledger_product` |
| Oracle suite | `backend/tests/test_s2_effect_ledger_writer.py` **9 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Flag default off | `effect_ledger_sqlite_enabled()` False; env overrides |
| Default write | JSONL written; SQLite DB absent |
| Flag-on dual-write | Intent → succeed mirrored; WAL; reopen count stable |
| Reconcile + dupe | Unknown → reconcile succeeded; second admit blocked; ≥2 SQLite rows |
| Idempotent upsert | Same id re-upsert → one primary SQLite row |
| Dual-read | Prefers SQLite when flag on |
| Inventory | Notes `PROMETHEUS_EFFECT_LEDGER_SQLITE` (default off) |
| Zero-dupe with flag on | Fake Gmail send once under duplicate tick; SQLite + JSONL present |
| JSONL always | Flag on still writes `effects/ledger.jsonl` |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s2_effect_ledger_writer tests.test_s2_external_zero_dupe tests.test_s2_always_on_residual tests.test_s1_chat_memory_outbox_migration tests.test_s1_product_writer_cutover tests.test_s1_json_sqlite_migration tests.test_s1_admission_outbox -q
```

Expected: **9 OK** + **12 OK** + **6 OK** + **10 OK** + **9 OK** + **8 OK** + **7 OK** (= **61 OK**).

## Honest residuals (S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag default still **off** — product-on soak / operator decision open  
3. ~~JSONL-off cutover (stop writing `effects/ledger.jsonl`)~~ **Done (tree)** — see [`s2-effect-ledger-jsonl-off.md`](s2-effect-ledger-jsonl-off.md) / [`WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md`](WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md) (flag default **off**; product-on soak open)  
4. Live Google provider reconcile E2E (explicit residual; not required for simulated zero-dupe package)  
5. Installer / Playwright / attested pilot / desktop VM — out of this slice  

Do **not** declare S2 Go from this evidence alone.
