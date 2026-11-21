# Wave56 — S1 list_chats SQLite-only enumeration (chat JSONL-off)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave56-s1-list-chats-sqlite.json`](wave56-s1-list-chats-sqlite.json)  
**Tests:** `backend/tests/test_s1_list_chats_sqlite.py` (**7 OK**) + regression `test_s1_conversation_outbox_chat_jsonl_off` (**10 OK**) + `test_s1_approvals_json_off` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–55 packs **not** re-done. Wave55 approvals JSON-off **Done (tree)**. Highest-value closable residual: **`list_chats` SQLite-only enumeration** under chat JSONL-off (explicit leftover after Wave54 — commit/`stored_messages` roundtrip proven; sidebar enumeration not claimed).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–55 redo | **No** (excluded) |
| `list_chats` SQLite-only under jsonl_off | **Yes** (opt-in path; flags default **off**; unit-proven) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `MigrationStore.list_chat_ids` | **Done** — distinct ids from `legacy_chat_messages` |
| `list_chats` under `chat_log_jsonl_off` | **Done** — merges SQLite-only chats with file-backed rows (no dup) |
| Title from first user message | **Done** — `_sqlite_list_entry` + `_title_from_messages` |
| Reserved / invalid id filter | **Done** |
| Default path unchanged when jsonl_off **off** | **Done** — SQLite-only rows stay invisible |
| Inventory chats note | **Done** — list_chats SQLite-only honesty |
| Unit tests | **Done** — **7 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_list_chats_sqlite tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_approvals_json_off -v
# Ran 25 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing chat JSONL files are **not** deleted when jsonl_off is armed
- ~~`delete_chat` / `chat_exists` still file-primary for empty-file SQLite-only rows~~ closed in Wave57 — see [`WAVE57-S1-DELETE-CHAT-SQLITE.md`](WAVE57-S1-DELETE-CHAT-SQLITE.md)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave56 |
| --- | --- |
| **S1** | list_chats SQLite-only enumeration **Done (tree)**; gate still **Not Go** |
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
