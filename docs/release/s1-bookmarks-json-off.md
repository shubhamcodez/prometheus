# S1 bookmarks JSON-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave62  
**Verdict:** Opt-in bookmarks JSON-off cutover **Done (tree)** (`test_s1_bookmarks_json_off` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE62-S1-BOOKMARKS-JSON-OFF.md`](WAVE62-S1-BOOKMARKS-JSON-OFF.md)

## Spec Go criterion (slice)

After Wave61 bookmarks SQLite dual-write, Master Spec §18.3 / PR-09 adjacency still listed **bookmarks JSON-off** as residual — blocked on missing **SQLite-primary product path**:

- When `bookmarks_json_off` is armed (and `bookmarks_sqlite` on), `memory/bookmarks.py` skips `bookmarks.json` writes
- Reload seeds from `legacy_bookmarks` and ignores stale JSON on disk
- Remove under json_off purges SQLite ids
- Defaults stay **safe** (flag **off** → JSON still written under dual-write; fail-closed without sqlite)
- Does **not** delete existing files, flip product-on, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.bookmarks_json_off` / `PROMETHEUS_BOOKMARKS_JSON_OFF` (default **off**; fail-closed without sqlite) |
| Product path | `memory/bookmarks.py` `_store` / `_load` SQLite-primary when armed |
| Inventory | `runtime/store_migration.py` bookmarks note |
| Oracle suite | `backend/tests/test_s1_bookmarks_json_off.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_bookmarks_json_off tests.test_s1_bookmarks_sqlite tests.test_s1_memory_items_jsonl_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `bookmarks.json` files are not deleted when the flag is armed  
4. ~~Agent-state dual-write~~ **Done (tree)** (Wave63) — opt-in only  
5. ~~Agent-state JSON-off~~ **Done (tree)** (Wave64) — opt-in only; defaults stay JSON-primary under dual-write

Do **not** declare S1 Go from this evidence alone.
