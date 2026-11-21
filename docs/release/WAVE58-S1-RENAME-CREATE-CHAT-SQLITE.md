# Wave58 — S1 rename_chat / create_new_chat SQLite meta (chat JSONL-off)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave58-s1-rename-create-chat-sqlite.json`](wave58-s1-rename-create-chat-sqlite.json)  
**Tests:** `backend/tests/test_s1_rename_create_chat_sqlite.py` (**8 OK**) + regression `test_s1_delete_chat_sqlite` (**8 OK**) + `test_s1_list_chats_sqlite` (**7 OK**) + `test_s1_conversation_outbox_chat_jsonl_off` (**10 OK**) + `test_s1_approvals_json_off` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–57 packs **not** re-done. Wave57 delete_chat / chat_exists SQLite-only **Done (tree)**. Highest-value closable residual: **`rename_chat` / empty `create_new_chat` under chat JSONL-off** (explicit leftover after Wave57 — list/delete/exists closed; empty create still wrote JSONL and rename stayed file-primary).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–57 redo | **No** (excluded) |
| `rename_chat` / `create_new_chat` under jsonl_off | **Yes** (opt-in path; flags default **off**; unit-proven) |
| Memory JSON-off / bookmarks / agent-state | **No** (needs dual-write foundations first) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `MigrationStore` `legacy_chat_meta` + upsert/get/delete/count | **Done** |
| `list_chat_ids` UNION meta + messages | **Done** — empty SQLite-only chats list |
| `create_new_chat` under `chat_log_jsonl_off` | **Done** — no file; meta placeholder title |
| `rename_chat` under `chat_log_jsonl_off` | **Done** — SQLite-only + file/cache paths |
| `chat_exists` / `delete_chat` honor meta | **Done** — empty create/delete roundtrip |
| `_sqlite_list_entry` / seed prefer meta title | **Done** |
| Inventory chats note | **Done** — rename/create SQLite meta honesty |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_rename_create_chat_sqlite tests.test_s1_delete_chat_sqlite tests.test_s1_list_chats_sqlite tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_approvals_json_off -v
# Ran 41 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing chat JSONL files are **not** deleted when jsonl_off is armed
- ~~Memory items dual-write~~ closed in Wave59 — see [`WAVE59-S1-MEMORY-ITEMS-SQLITE.md`](WAVE59-S1-MEMORY-ITEMS-SQLITE.md); memory JSONL-off / bookmarks / agent-state still open
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave58 |
| --- | --- |
| **S1** | rename/create SQLite meta CRUD **Done (tree)**; gate still **Not Go** |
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
