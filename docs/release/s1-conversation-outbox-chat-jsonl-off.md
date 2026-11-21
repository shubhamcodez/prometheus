# S1 conversation-outbox / chat JSONL-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave54  
**Verdict:** Opt-in conversation-outbox JSON-off + chat JSONL-off product paths **Done (tree)** (`test_s1_conversation_outbox_chat_jsonl_off` **10 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE54-S1-CONVERSATION-OUTBOX-CHAT-JSONL-OFF.md`](WAVE54-S1-CONVERSATION-OUTBOX-CHAT-JSONL-OFF.md)

## Spec Go criterion (slice)

After Wave21 dual-write / migration foundations and Wave52–53 sibling JSON(L)-off cutovers, Master Spec §18.3 / PR-08 / PR-09 adjacency still listed **conversation-outbox / chat JSONL JSON-off** as residual:

- Feature-flag path where SQLite WAL is product-authoritative for the conversation outbox
- Process-local deque is not written when outbox json_off is armed
- Feature-flag path where MigrationStore is product-authoritative for chat commits
- Chat JSON/JSONL is not written when chat jsonl_off is armed
- Defaults stay **safe** (flags **off**; fail-closed without sqlite parents)
- Does **not** delete existing files, flip product defaults, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Outbox json_off (default off) | `config.conversation_outbox_json_off` / `PROMETHEUS_CONVERSATION_OUTBOX_JSON_OFF` |
| Outbox fail-closed | `conversation_outbox_json_off_enabled()` requires `conversation_outbox_sqlite_enabled()` |
| Outbox persist skip | `memory/conversation_outbox.py` skips `_BUFFER` when armed |
| Chat sqlite dual-write | `config.chat_log_sqlite` / `PROMETHEUS_CHAT_LOG_SQLITE` |
| Chat jsonl_off (default off) | `config.chat_log_jsonl_off` / `PROMETHEUS_CHAT_LOG_JSONL_OFF` |
| Chat fail-closed | `chat_log_jsonl_off_enabled()` requires `chat_log_sqlite_enabled()` |
| Chat persist skip + seed | `memory/chat_log.py` + `MigrationStore.list_chat_messages` |
| Inventory | `runtime/store_migration.py` outbox + chats notes |
| Oracle suite | `backend/tests/test_s1_conversation_outbox_chat_jsonl_off.py` **10 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_chat_memory_outbox_migration -q
```

Expected: **10 OK** + **10 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing chat JSONL not deleted when flag armed  
4. ~~`list_chats` SQLite-only enumeration~~ **Done (tree)** — see [`s1-list-chats-sqlite.md`](s1-list-chats-sqlite.md) / Wave56. ~~`delete_chat` / `chat_exists` SQLite-only CRUD~~ **Done (tree)** — see [`s1-delete-chat-sqlite.md`](s1-delete-chat-sqlite.md) / Wave57. ~~`rename_chat` / `create_new_chat` SQLite meta~~ **Done (tree)** — see [`s1-rename-create-chat-sqlite.md`](s1-rename-create-chat-sqlite.md) / Wave58  
5. ~~Approvals JSON-off~~ **Done (tree)** — see [`s1-approvals-json-off.md`](s1-approvals-json-off.md) / Wave55  

Do **not** declare S1 Go from this evidence alone.
