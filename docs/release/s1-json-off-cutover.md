# S1 JSON-off task-store cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave52  
**Verdict:** Opt-in JSON-off product path **Done (tree)** (`test_s1_json_off_cutover` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE52-S1-JSON-OFF-CUTOVER.md`](WAVE52-S1-JSON-OFF-CUTOVER.md)

## Spec Go criterion (slice)

After Wave20 dual-write foundations, Master Spec §18.3 / new_task_store adjacency still listed **JSON-off cutover** as residual:

- Feature-flag path where AdmissionStore is product-authoritative for tasks
- `tasks.json` is not written when the flag is armed
- Defaults stay **safe** (json_off **off**; requires `task_store_sqlite` on)
- Does **not** delete existing JSON, flip product defaults, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag (default off) | `config.task_store_json_off` / `PROMETHEUS_TASK_STORE_JSON_OFF` |
| Fail-closed | `task_store_json_off_enabled()` requires `task_store_sqlite_enabled()` |
| Product blob | `legacy_task_to_spec` → `legacy.product`; `product_task_from_spec` |
| SQLite list | `AdmissionStore.list_legacy_mirrored_tasks` |
| Product IO | `agents/tasks.py` `_load` / `_save` / `_mirror_task_to_sqlite` |
| Oracle suite | `backend/tests/test_s1_json_off_cutover.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_json_off_cutover tests.test_s1_product_writer_cutover -q
```

Expected: **8 OK** + **9 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Conversation-outbox / chat JSONL JSON-off~~ **Done (tree)** — see [`s1-conversation-outbox-chat-jsonl-off.md`](s1-conversation-outbox-chat-jsonl-off.md) / Wave54. ~~Approvals JSON-off~~ **Done (tree)** — see [`s1-approvals-json-off.md`](s1-approvals-json-off.md) / Wave55. ~~list_chats SQLite-only~~ **Done (tree)** — see [`s1-list-chats-sqlite.md`](s1-list-chats-sqlite.md) / Wave56. ~~delete_chat / chat_exists SQLite-only CRUD~~ **Done (tree)** — see [`s1-delete-chat-sqlite.md`](s1-delete-chat-sqlite.md) / Wave57. ~~rename_chat / create_new_chat SQLite meta~~ **Done (tree)** — see [`s1-rename-create-chat-sqlite.md`](s1-rename-create-chat-sqlite.md) / Wave58. ~~Memory-items SQLite dual-write~~ **Done (tree)** — see [`s1-memory-items-sqlite.md`](s1-memory-items-sqlite.md) / Wave59. ~~Memory-items JSONL-off~~ **Done (tree)** — see [`s1-memory-items-jsonl-off.md`](s1-memory-items-jsonl-off.md) / Wave60. ~~Bookmarks SQLite dual-write~~ **Done (tree)** — see [`s1-bookmarks-sqlite.md`](s1-bookmarks-sqlite.md) / Wave61 (flags default **off**).  
4. Existing `tasks.json` not deleted when flag armed  

Do **not** declare S1 Go from this evidence alone.
