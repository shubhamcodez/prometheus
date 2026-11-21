# Wave55 — S1 approvals JSON-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave55-s1-approvals-json-off.json`](wave55-s1-approvals-json-off.json)  
**Tests:** `backend/tests/test_s1_approvals_json_off.py` (**8 OK**) + regression `test_s1_conversation_outbox_chat_jsonl_off` (**10 OK**) + `test_s1_chat_memory_outbox_migration` (**10 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–54 packs **not** re-done. Wave54 conversation-outbox / chat JSONL-off **Done (tree)**. Highest-value closable residual: **approvals JSON-off cutover** (explicit leftover after Wave21 migration + Wave52/54 JSON(L)-off siblings — stop writing `pending_approvals.json` not claimed).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–54 redo | **No** (excluded) |
| Approvals JSON-off foundations | **Yes** (opt-in flags default **off**; unit-proven) |
| `list_chats` SQLite-only enumeration | Deferred (smaller residual) |
| S1–S5 flag product-on soak / attested pilot | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.approvals_sqlite` / `PROMETHEUS_APPROVALS_SQLITE` | **Done** — default **off** |
| `config.approvals_json_off` / `PROMETHEUS_APPROVALS_JSON_OFF` | **Done** — default **off**; fail-closed without sqlite |
| Skip `pending_approvals.json` when json_off armed | **Done** |
| `MigrationStore.upsert_product_approval` + `list_pending_approvals` | **Done** |
| SQLite-primary reload after cache clear | **Done** |
| Resolve updates SQLite status (no pending resurrection) | **Done** |
| Inventory notes JSON-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_approvals_json_off tests.test_s1_conversation_outbox_chat_jsonl_off tests.test_s1_chat_memory_outbox_migration -v
# Ran 28 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `pending_approvals.json` files are **not** deleted when the flag is armed
- ~~`list_chats` SQLite-only enumeration~~ closed in Wave56 — see [`WAVE56-S1-LIST-CHATS-SQLITE.md`](WAVE56-S1-LIST-CHATS-SQLITE.md)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave55 |
| --- | --- |
| **S1** | Approvals JSON-off cutover foundations **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for sqlite or json_off  
- F13/F24 residuals unchanged  
- JSON-off is opt-in dual-path foundations — **not** an operator soak
