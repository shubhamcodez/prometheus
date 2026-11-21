# Wave57 — S1 delete_chat / chat_exists SQLite-only CRUD (chat JSONL-off)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave57-s1-delete-chat-sqlite.json`](wave57-s1-delete-chat-sqlite.json)  
**Tests:** `backend/tests/test_s1_delete_chat_sqlite.py` (**8 OK**) + regression `test_s1_list_chats_sqlite` (**7 OK**) + `test_s1_conversation_outbox_chat_jsonl_off` (**10 OK**) + `test_s1_approvals_json_off` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–56 packs **not** re-done. Wave56 list_chats SQLite-only **Done (tree)**. Highest-value closable residual: **`delete_chat` / `chat_exists` SQLite-only CRUD** under chat JSONL-off (explicit leftover after Wave56 — enumeration closed; file-primary delete/exists broken for SQLite-only rows).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–56 redo | **No** (excluded) |
| `delete_chat` / `chat_exists` SQLite-only under jsonl_off | **Yes** (opt-in path; flags default **off**; unit-proven) |
| Memory JSON-off / bookmarks / agent-state | **No** (needs dual-write foundations first) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `MigrationStore.delete_chat_messages` | **Done** — DELETE all rows for one `chat_id` |
| `chat_exists` under `chat_log_jsonl_off` | **Done** — True if file **or** SQLite has messages |
| `delete_chat` under `chat_log_jsonl_off` | **Done** — removes SQLite rows; True if file and/or SQLite existed |
| Dual-write file delete purges SQLite mirror | **Done** — when sqlite on + file removed |
| Default path unchanged when jsonl_off **off** | **Done** — SQLite-only stays invisible / undeletable via API |
| Inventory chats note | **Done** — delete_chat/chat_exists SQLite-only honesty |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_delete_chat_sqlite tests.test_s1_list_chats_sqlite tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_approvals_json_off -v
# Ran 33 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing chat JSONL files are **not** deleted when jsonl_off is armed
- ~~`rename_chat` / empty `create_new_chat` under jsonl_off still file-primary~~ closed in Wave58 — see [`WAVE58-S1-RENAME-CREATE-CHAT-SQLITE.md`](WAVE58-S1-RENAME-CREATE-CHAT-SQLITE.md)
- Memory items JSON-off / bookmarks / agent-state not started
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave57 |
| --- | --- |
| **S1** | delete_chat / chat_exists SQLite-only CRUD **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for sqlite or jsonl_off  
- F13/F24 residuals unchanged  
- JSONL-off remains opt-in dual-path foundations — **not** an operator soak
