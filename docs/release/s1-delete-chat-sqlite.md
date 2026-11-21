# S1 delete_chat / chat_exists SQLite-only CRUD — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave57  
**Verdict:** Opt-in `delete_chat` / `chat_exists` SQLite-only CRUD under chat JSONL-off **Done (tree)** (`test_s1_delete_chat_sqlite` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE57-S1-DELETE-CHAT-SQLITE.md`](WAVE57-S1-DELETE-CHAT-SQLITE.md)

## Spec Go criterion (slice)

After Wave56 list_chats SQLite-only enumeration, Master Spec §18.3 / PR-09 adjacency still listed **`delete_chat` / `chat_exists` SQLite-only CRUD** as residual:

- When `chat_log_jsonl_off` is armed, `chat_exists` is True for chats that exist only in MigrationStore
- `delete_chat` removes SQLite rows for that id and returns True when the file and/or SQLite had data
- Defaults stay **safe** (jsonl_off **off** → SQLite-only rows stay invisible / undeletable via API)
- Does **not** delete existing files on flag arm, flip product defaults, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Delete helper | `MigrationStore.delete_chat_messages` |
| Exists / delete | `memory/chat_log.py` `chat_exists` + `delete_chat` |
| Inventory | `runtime/store_migration.py` chats note |
| Oracle suite | `backend/tests/test_s1_delete_chat_sqlite.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_delete_chat_sqlite tests.test_s1_list_chats_sqlite tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_approvals_json_off -q
```

Expected: **8 OK** + **7 OK** + **10 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing chat JSONL not deleted when flag armed  
4. ~~`rename_chat` / empty `create_new_chat` under jsonl_off still file-primary~~ **Done (tree)** — see [`s1-rename-create-chat-sqlite.md`](s1-rename-create-chat-sqlite.md) / Wave58  

Do **not** declare S1 Go from this evidence alone.
