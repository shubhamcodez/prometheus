# S1 bookmarks SQLite dual-write — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave61  
**Verdict:** Opt-in bookmarks SQLite dual-write **Done (tree)** (`test_s1_bookmarks_sqlite` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE61-S1-BOOKMARKS-SQLITE.md`](WAVE61-S1-BOOKMARKS-SQLITE.md)

## Spec Go criterion (slice)

After Wave60 memory-items JSONL-off, Master Spec §18.3 / PR-09 adjacency still listed **bookmarks / agent-state** as residual — blocked on missing **product dual-write** for bookmarks:

- When `bookmarks_sqlite` is armed, `memory/bookmarks.py` `_store` syncs rows into `legacy_bookmarks` while still writing `bookmarks.json`
- Remove purges SQLite ids not in the kept list
- Defaults stay **safe** (flag **off** → JSON-only; no SQLite product writer)
- Does **not** flip JSON-off, delete existing files, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.bookmarks_sqlite` / `PROMETHEUS_BOOKMARKS_SQLITE` (default **off**) |
| Store API | `MigrationStore.upsert_product_bookmark` / `delete_bookmark` / `list_product_bookmarks` / `sync_product_bookmarks` |
| Product mirror | `memory/bookmarks.py` `_store` → `sync_product_bookmarks` |
| Inventory | `runtime/store_migration.py` bookmarks note |
| Oracle suite | `backend/tests/test_s1_bookmarks_sqlite.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_bookmarks_sqlite tests.test_s1_memory_items_jsonl_off tests.test_s1_memory_items_sqlite -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Bookmarks JSON-off cutover~~ **Done (tree)** (Wave62) — opt-in only; defaults stay JSON-primary under dual-write  
4. ~~Agent-state dual-write~~ **Done (tree)** (Wave63) — opt-in only  
5. ~~Agent-state JSON-off~~ **Done (tree)** (Wave64) — opt-in only  

Do **not** declare S1 Go from this evidence alone.
