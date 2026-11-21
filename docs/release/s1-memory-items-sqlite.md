# S1 memory-items SQLite dual-write — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave59  
**Verdict:** Opt-in memory-items SQLite dual-write **Done (tree)** (`test_s1_memory_items_sqlite` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE59-S1-MEMORY-ITEMS-SQLITE.md`](WAVE59-S1-MEMORY-ITEMS-SQLITE.md)

## Spec Go criterion (slice)

After Wave58 rename/create SQLite meta, Master Spec §18.3 / PR-09 adjacency still listed **memory items JSON-off** as residual — blocked on missing **product dual-write**:

- When `memory_items_sqlite` is armed, `MemoryStore.persist` mirrors rows into `legacy_memory_items` while still writing `items.jsonl`
- Delete purges SQLite (non-tombstone) or marks tombstoned (fact tombstone)
- Defaults stay **safe** (flag **off** → JSONL-only; no SQLite product writer)
- Does **not** flip JSONL-off, delete existing files, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.memory_items_sqlite` / `PROMETHEUS_MEMORY_ITEMS_SQLITE` (default **off**) |
| Store API | `MigrationStore.upsert_product_memory_item` / `delete_memory_item` / `list_alive_memory_items` |
| Product mirror | `memory/store.py` persist + delete hooks; `mirror_product_memory_item` / `purge_product_memory_item` |
| Inventory | `runtime/store_migration.py` memory_items note |
| Oracle suite | `backend/tests/test_s1_memory_items_sqlite.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_memory_items_sqlite tests.test_s1_rename_create_chat_sqlite tests.test_s1_chat_memory_outbox_migration tests.test_s1_approvals_json_off -q
```

Expected: **8 OK** + **8 OK** + **10 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Memory JSONL-off cutover~~ **Done (tree)** (Wave60) — see [`s1-memory-items-jsonl-off.md`](s1-memory-items-jsonl-off.md)  
4. ~~Bookmarks SQLite dual-write~~ **Done (tree)** (Wave61) — see [`s1-bookmarks-sqlite.md`](s1-bookmarks-sqlite.md)  
5. Bookmarks JSON-off / agent-state dual-write not started  

Do **not** declare S1 Go from this evidence alone.
