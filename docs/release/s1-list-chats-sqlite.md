# S1 list_chats SQLite-only enumeration — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave56  
**Verdict:** Opt-in `list_chats` SQLite-only enumeration under chat JSONL-off **Done (tree)** (`test_s1_list_chats_sqlite` **7 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE56-S1-LIST-CHATS-SQLITE.md`](WAVE56-S1-LIST-CHATS-SQLITE.md)

## Spec Go criterion (slice)

After Wave54 chat JSONL-off (commit + `stored_messages` seed proven), Master Spec §18.3 / PR-09 adjacency still listed **`list_chats` SQLite-only enumeration** as residual:

- When `chat_log_jsonl_off` is armed, chats that exist only in MigrationStore appear in `list_chats`
- File-backed rows still list; merge does not duplicate ids
- Defaults stay **safe** (jsonl_off **off** → SQLite-only rows stay invisible)
- Does **not** delete existing files, flip product defaults, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Distinct chat ids | `MigrationStore.list_chat_ids` |
| List merge | `memory/chat_log.py` `list_chats` + `_sqlite_list_entry` |
| Inventory | `runtime/store_migration.py` chats note |
| Oracle suite | `backend/tests/test_s1_list_chats_sqlite.py` **7 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_list_chats_sqlite tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_approvals_json_off -q
```

Expected: **7 OK** + **10 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing chat JSONL not deleted when flag armed  
4. ~~`delete_chat` / `chat_exists` full SQLite-only CRUD parity~~ **Done (tree)** — see [`s1-delete-chat-sqlite.md`](s1-delete-chat-sqlite.md) / Wave57. ~~`rename_chat` / `create_new_chat` SQLite meta~~ **Done (tree)** — see [`s1-rename-create-chat-sqlite.md`](s1-rename-create-chat-sqlite.md) / Wave58

Do **not** declare S1 Go from this evidence alone.
