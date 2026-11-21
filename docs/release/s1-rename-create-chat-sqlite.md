# S1 rename_chat / create_new_chat SQLite meta — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave58  
**Verdict:** Opt-in `rename_chat` / empty `create_new_chat` under chat JSONL-off **Done (tree)** (`test_s1_rename_create_chat_sqlite` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE58-S1-RENAME-CREATE-CHAT-SQLITE.md`](WAVE58-S1-RENAME-CREATE-CHAT-SQLITE.md)

## Spec Go criterion (slice)

After Wave57 delete_chat / chat_exists SQLite-only CRUD, Master Spec §18.3 / PR-09 adjacency still listed **`rename_chat` / empty `create_new_chat` under jsonl_off** as residual:

- When `chat_log_jsonl_off` is armed, `create_new_chat` does not write a chat JSONL file; meta + list/exists work for the empty chat
- `rename_chat` updates a SQLite-only title that survives cache clear / list
- Defaults stay **safe** (jsonl_off **off** → create still writes a file; SQLite-only rename stays unknown)
- Does **not** delete existing files on flag arm, flip product defaults, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Meta table + helpers | `MigrationStore` `legacy_chat_meta`, upsert/get/delete/count; `list_chat_ids` UNION |
| Create / rename | `memory/chat_log.py` `create_new_chat` + `rename_chat` |
| Exists / delete / list | meta honored in `chat_exists`, `delete_chat`, `_sqlite_list_entry`, seed |
| Inventory | `runtime/store_migration.py` chats note |
| Oracle suite | `backend/tests/test_s1_rename_create_chat_sqlite.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_rename_create_chat_sqlite tests.test_s1_delete_chat_sqlite tests.test_s1_list_chats_sqlite tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_approvals_json_off -q
```

Expected: **8 OK** + **8 OK** + **7 OK** + **10 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing chat JSONL not deleted when flag armed  
4. ~~Memory items dual-write~~ **Done (tree)** (Wave59) — see [`s1-memory-items-sqlite.md`](s1-memory-items-sqlite.md). Memory JSONL-off / bookmarks / agent-state still open.  

Do **not** declare S1 Go from this evidence alone.
