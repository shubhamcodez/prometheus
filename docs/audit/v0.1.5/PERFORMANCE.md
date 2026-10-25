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

## Not completed this pass

- Formal before/after latency baselines for chat turn, SWE loop, and browser snapshot.
- Profiling of embeddings / retrieval under large `items.jsonl`.
- Frontend bundle size / Tauri cold-start metrics.

## Notes

- Oversized-file guards fail closed without reading the body when `st_size` exceeds the cap (schedules, loops, keys, bookmarks, plugins, queues).
- Debug NDJSON instrumentation used during fixes was removed before release commits; do not leave session log writers in production paths.
