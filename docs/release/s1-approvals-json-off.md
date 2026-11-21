# S1 approvals JSON-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave55  
**Verdict:** Opt-in approvals JSON-off product path **Done (tree)** (`test_s1_approvals_json_off` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE55-S1-APPROVALS-JSON-OFF.md`](WAVE55-S1-APPROVALS-JSON-OFF.md)

## Spec Go criterion (slice)

After Wave21 approval migration + Wave52/54 JSON(L)-off siblings, Master Spec §18.3 adjacency still listed **stop writing approvals JSON** as residual:

- Feature-flag path where MigrationStore is product-authoritative for pending approvals
- `pending_approvals.json` is not written when the flag is armed
- Defaults stay **safe** (json_off **off**; requires `approvals_sqlite` on)
- Does **not** delete existing JSON, flip product defaults, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag dual-write (default off) | `config.approvals_sqlite` / `PROMETHEUS_APPROVALS_SQLITE` |
| Flag json_off (default off) | `config.approvals_json_off` / `PROMETHEUS_APPROVALS_JSON_OFF` |
| Fail-closed | `approvals_json_off_enabled()` requires `approvals_sqlite_enabled()` |
| Persist skip + seed | `agents/hitl.py` `_persist_pending_locked` / `_ensure_pending_loaded` |
| SQLite helpers | `MigrationStore.upsert_product_approval` / `list_pending_approvals` |
| Inventory | `runtime/store_migration.py` pending_approvals note |
| Oracle suite | `backend/tests/test_s1_approvals_json_off.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_approvals_json_off tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_chat_memory_outbox_migration -q
```

Expected: **8 OK** + **10 OK** + **10 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `pending_approvals.json` not deleted when flag armed  
4. ~~`list_chats` SQLite-only enumeration~~ **Done (tree)** — see [`s1-list-chats-sqlite.md`](s1-list-chats-sqlite.md) / Wave56. ~~`delete_chat` / `chat_exists` SQLite-only CRUD~~ **Done (tree)** — see [`s1-delete-chat-sqlite.md`](s1-delete-chat-sqlite.md) / Wave57. ~~`rename_chat` / `create_new_chat` SQLite meta~~ **Done (tree)** — see [`s1-rename-create-chat-sqlite.md`](s1-rename-create-chat-sqlite.md) / Wave58  

Do **not** declare S1 Go from this evidence alone.
