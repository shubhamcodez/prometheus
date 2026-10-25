# Performance report — Prometheus 0.1.5

## Intentional cache behavior preserved

- Key store, bookmarks, offers, and chat tails keep stamp-based caches. Corrupt-file guards skip an extra disk read when a non-empty cache still matches the file stamp (e.g. bookmark `_cache_matches` before `_replace_allowed`).
- Memory persist race fix holds the lock only around gen check + replace; slow writers unlink stale temps instead of clobbering newer rows.

## Measured / tested paths

| Area | Evidence |
| --- | --- |
| Key file read-once until mtime/size change | `KeyStoreCacheTests.test_key_file_is_read_once_until_it_changes` |
| Bookmark read-once | `BookmarkCacheTests.test_bookmarks_are_read_once_until_the_file_changes` |
| Memory persist race | `PersistRaceTests.test_a_slower_persist_does_not_erase_a_newer_row` |
| Concurrent fact replace | `FactReplaceTests.test_concurrent_same_text_keeps_one_fact` (50-run barrier: 0 dual rows after fix) |
| Explorer tree stamp includes size | `TreeStampTests` — same-size Windows rewrite no longer silently keeps the old stamp |

## Local microbench (2026-10-25, Windows ARM64, temp dirs)

| Path | Result |
| --- | --- |
| Bookmarks list, 500 cached hits | 6.99 ms total (~0.014 ms/call) |
| Bookmarks list, 50 cold reads | 2.92 ms total (~0.058 ms/call) |
| Strength overlay, 500 cached hits | 10.13 ms total |
| Strength overlay, 50 cold reads | 5.55 ms total |
| `tree_stamp` × 200 over 40 files | 11.86 ms total |

Cached bookmark reads are ~4× cheaper per call than forced cold reads on this machine. No regression vs “read every time” for the stamp-cache hot paths.

## Critical-path latency suite (`python -m benchmarks.hot_paths`)

Reproducible offline baselines (no LLM key). Artifact: `backend/benchmarks/data/last_hot_paths.json` (gitignored).

| Path | p50 ms | mean ms | p95 ms | Notes |
| --- | --- | --- | --- | --- |
| Prompt assembly (24-turn history + memory block) | 0.46 | 0.54 | 0.87 | After harness/identity load |
| Hybrid retrieval over 120 embedded rows | 4.4 | 4.6 | 5.9 | `embed_single` stubbed |
| Explorer `tree_stamp` (80 files, skips `node_modules`) | 0.30 | 0.31 | 0.32 | Includes size in stamp |
| SWE `localize` on a 2-file workspace | **95–103** | 98–109 | 128–143 | **Before** git skip: p50 **152** ms |
| Browser sandbox text snapshot | 0.002 | 0.002 | 0.002 | Offline `SandboxSession` (no Playwright) |

### Before / after — localize without a `.git` folder

| | p50 ms | mean ms |
| --- | --- | --- |
| Before (`recent_touched_files` always shelled `git log`) | 152 | 159 |
| After (skip when `is_git_repo` is false) | 98 | 104 |
| Delta | **−36%** | **−35%** |

Root cause: every localize on a non-git tree waited on a failing `git log` (~60 ms). Fix in `tools/git_history.py` (`recent_touched_files`).

## Not completed this pass

- End-to-end chat turn and full SWE loop with a live model (API-bound wall time).
- Live Playwright page snapshot (Edge E2E remains opt-in); offline sandbox snapshot is baselined above.
- Frontend bundle size / Tauri cold-start metrics.

## Notes

- Oversized-file guards fail closed without reading the body when `st_size` exceeds the cap (schedules, loops, keys, bookmarks, plugins, queues).
- Debug NDJSON instrumentation used during fixes was removed before release commits; do not leave session log writers in production paths.
