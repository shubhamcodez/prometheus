# S1 memory-items JSONL-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave60  
**Verdict:** Opt-in memory-items JSONL-off cutover **Done (tree)** (`test_s1_memory_items_jsonl_off` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE60-S1-MEMORY-ITEMS-JSONL-OFF.md`](WAVE60-S1-MEMORY-ITEMS-JSONL-OFF.md)

## Spec Go criterion (slice)

After Wave59 memory-items SQLite dual-write, Master Spec §18.3 / PR-09 adjacency still listed **memory items JSONL-off** as residual:

- When `memory_items_jsonl_off` is armed (and sqlite on), `MemoryStore.persist` does not write `items.jsonl`
- `MemoryStore.load` seeds from SQLite (`list_alive_memory_items`) and skips JSONL / legacy migrate
- Defaults stay **safe** (jsonl_off **off** → dual-write or JSONL-only as before; fail-closed without sqlite)
- Does **not** delete existing files, flip product-on, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.memory_items_jsonl_off` / `PROMETHEUS_MEMORY_ITEMS_JSONL_OFF` (default **off**; fail-closed) |
| Persist skip | `memory/store.py` `persist` — SQLite mirror only when armed |
| Reload | `MemoryStore._load_from_sqlite` + `load` SQLite-primary branch |
| Inventory | `runtime/store_migration.py` memory_items note |
| Oracle suite | `backend/tests/test_s1_memory_items_jsonl_off.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_memory_items_jsonl_off tests.test_s1_memory_items_sqlite tests.test_s1_approvals_json_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Bookmarks SQLite dual-write~~ **Done (tree)** (Wave61) — see [`s1-bookmarks-sqlite.md`](s1-bookmarks-sqlite.md)  
4. Bookmarks JSON-off / agent-state dual-write not started  

Do **not** declare S1 Go from this evidence alone.
