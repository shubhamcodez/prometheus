# S1/S2 chat/memory/approval + durable conversation-outbox migration — foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave21  
**Verdict:** Chat/memory/approval migration + durable conversation-outbox foundations **Done (tree)** (`test_s1_chat_memory_outbox_migration` **10 OK**; sibling focused batch **108 OK**). **S1 and S2 gates remain Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · [`s2-evidence.md`](s2-evidence.md)

## Spec Go criterion (slice)

Master Spec §18.3 / PR-08 / PR-09 adjacency after Wave20 product writer cutover:

- `migration_002`: import chat logs/client IDs into server-owned dual-read model; dedupe with provenance; unknown duplicates quarantine for review
- `migration_003`: memory items + tombstones; no source loss
- `migration_004`: prompt/identity overrides with validation/quarantine; preserve first approved body on sha conflict
- `migration_005`: pending approvals into legacy approval rows (beyond inventory-only)
- Durable SQLite WAL conversation outbox (feature-flag dual-path; default **off**)

Does **not** claim S1/S2 Go, flip product flags default-on, delete JSON, leap, Actions, live Google, installer, Playwright, or attested pilot.

## What landed

| Piece | Path |
| --- | --- |
| Durable conversation outbox | `backend/runtime/conversation_outbox_store.py` — WAL `outbox_events` |
| Dual-path wrapper | `backend/memory/conversation_outbox.py` + `config.conversation_outbox_sqlite` / `PROMETHEUS_CONVERSATION_OUTBOX_SQLITE` (default **off**) |
| migration_002–005 | `backend/runtime/store_migration.py` — `legacy_chat_messages` / `legacy_memory_items` / `legacy_prompts` / `legacy_approvals`; schema_version **2** |
| Runner | `run_migration_002_005` |
| Oracle suite | `backend/tests/test_s1_chat_memory_outbox_migration.py` **10 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Flag default off | `conversation_outbox_sqlite_enabled()` False; env overrides |
| Default record | Process-local peek works; SQLite DB absent |
| Flag-on dual-write | WAL + idempotent enqueue; reopen count stable |
| Chat import | Stable `(chat_id, message_id)`; source JSONL unchanged; re-run dedupes |
| Seq conflict | Same seq / different id → quarantine (`seq_conflict_review`) |
| Chat dual-read | Prefers SQLite after import |
| Memory + tombstones | Tombstoned flag set; items.jsonl + tombstones.json immutable |
| Prompts | SOUL/USER import; sha conflict quarantines; first body preserved |
| Approvals | Safe pending imported; `unknown` / missing id quarantined; dual-read |
| Bundle + inventory | `run_migration_002_005` E2E; inventory notes opt-in SQLite outbox |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_chat_memory_outbox_migration tests.test_s1_product_writer_cutover tests.test_s1_json_sqlite_migration tests.test_s1_admission_outbox tests.test_s1_auto_replan_execution tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine tests.test_f08_f09_admission_commit -q
```

Expected: **10 OK** + **9 OK** + **8 OK** + **7 OK** + **8 OK** + **11 OK** + **9 OK** + **11 OK** + **10 OK** + **4 OK** + **10 OK** + **11 OK** (= **108 OK**).

## Honest residuals (S1/S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults still **off** (`conversation_outbox_sqlite` / `task_store_sqlite` / `admit_task_spec` / `graph_checkpoint`) — product-on soak / operator decision open  
3. ~~JSON-off cutover (stop writing chat/tasks/approvals JSON)~~ — task **Done (tree)** (Wave52); conversation-outbox / chat **Done (tree)** (Wave54); approvals **Done (tree)** (Wave55).  
4. ~~Effect-ledger product writer still JSONL (legacy import only)~~ — **dual-path foundations Done (tree)** (`test_s2_effect_ledger_writer` **9 OK**; see [`s2-effect-ledger-writer.md`](s2-effect-ledger-writer.md); flag default **off**; JSONL-off / full PR-17 product-on open)  
5. Live Google / installer / Playwright / attested pilot — out of this slice  

Do **not** declare S1 or S2 Go from this evidence alone.
