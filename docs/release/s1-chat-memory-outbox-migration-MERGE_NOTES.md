# Wave21 merge notes — chat/memory/approval + durable conversation-outbox

**Landed on:** dirty main (surgical; no dedicated worktree)  
**Date:** 2026-11-19  
**Do not commit** as part of this wave unless an operator explicitly asks.

## Paths touched

- `backend/runtime/conversation_outbox_store.py` (new)
- `backend/runtime/store_migration.py` (migration_002–005 + schema v2)
- `backend/memory/conversation_outbox.py` (flag dual-path)
- `backend/config.py` (`conversation_outbox_sqlite` default off)
- `backend/tests/test_s1_chat_memory_outbox_migration.py` (new)
- `backend/tests/test_s1_json_sqlite_migration.py` (schema v2 + inventory note)
- `docs/release/s1-chat-memory-outbox-migration.md`
- `docs/release/s1-evidence.md` / `s2-evidence.md` (+ sibling residual notes)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Staging

`git add` **only** the paths above. Do **not** bulk-unstage the Wave index / leap staging set.

## Gate honesty

**S1 Not Go. S2 Not Go.** Foundations Done (tree) only.
