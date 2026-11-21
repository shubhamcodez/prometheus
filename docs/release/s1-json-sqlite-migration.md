# S1 JSON→SQLite store migration — foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave19  
**Verdict:** JSON→SQLite migration foundations **Done (tree)** (`test_s1_json_sqlite_migration` **8 OK**; sibling S1 suites still green: admission outbox **7 OK**, auto-replan **8 OK**, default checkpointed graph **11 OK**, ainvoke **9 OK**, graph checkpointer **11 OK**, transport enrollment **10 OK**, task-machine E2E **4 OK**, F10 task machine **10 OK** — focused batch **78 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Master Spec §18.3 / PR-08 adjacency after Wave18 auto-replan:

- `migration_000`: backup + inventory only (no live JSON writes)
- Task slice of `migration_001` / `migration_005`: import `tasks.json` into AdmissionStore SQLite WAL preserving stable IDs; original JSON immutable (dual-read)
- Effect ledger inventory + import into migration DB `legacy_effects` (dual-store until full PR-17 wire)
- Crash/resume idempotent; unsafe rows quarantined

This pack closes the **JSON→SQLite migration foundations** residual named in `s1-evidence.md`. It does **not** claim S1 Go, cut product writers off JSON, migrate chat logs, or flip always-on `graph_checkpoint`.

## What landed

| Piece | Path |
| --- | --- |
| Migration runner + inventory | `backend/runtime/store_migration.py` — `inventory_json_stores`, `backup_json_stores`, `run_migration_000` |
| Task import (dual-read) | `import_legacy_tasks`, `dual_read_task`, `run_migration_001` |
| Effect ledger import | `import_effect_ledger` → `MigrationStore.legacy_effects` |
| Bookkeeping DB | `store_migration.sqlite` (WAL) — runs / inventory / quarantine / legacy_effects |
| Oracle suite | `backend/tests/test_s1_json_sqlite_migration.py` **8 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Inventory read-only | Source mtime/size/sha256 unchanged after `inventory_json_stores` |
| Outbox honesty | Report notes conversation outbox is process-local (no fake file) |
| Backup | Copies + `MANIFEST.json`; originals intact |
| Task import | Stable `task_id` preserved; `legacy:task:{id}` idempotency |
| Idempotent re-run | Second pass `deduped`; no second SQLite row |
| Quarantine | `status=unknown` / missing id → quarantine; good rows still import |
| Crash/resume | Partial import then full file → no dupes |
| Dual-read | Prefers SQLite after import; JSON fallback before |
| Effect ledger | Import + dedupe; source JSONL unchanged; reopen count stable |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_json_sqlite_migration tests.test_s1_admission_outbox tests.test_s1_auto_replan_execution tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

Expected: **8 OK** + **7 OK** + **8 OK** + **11 OK** + **9 OK** + **11 OK** + **10 OK** + **4 OK** + **10 OK** (= **78 OK**).

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. ~~Product writers still use `tasks.json` / JSONL ledger (dual-read only — no cutover)~~ — **dual-write cutover foundations Done (tree)** (`test_s1_product_writer_cutover` **9 OK**; see [`s1-product-writer-cutover.md`](s1-product-writer-cutover.md)); flags default **off**; JSON-off not claimed  
3. ~~`pending_approvals.json` inventory-only~~ — **migration_005 import Done (tree)** (`test_s1_chat_memory_outbox_migration` **10 OK**; see [`s1-chat-memory-outbox-migration.md`](s1-chat-memory-outbox-migration.md))  
4. ~~Conversation outbox process-local only~~ — **opt-in SQLite WAL Done (tree)** (same pack; `PROMETHEUS_CONVERSATION_OUTBOX_SQLITE` default **off**)  
5. ~~Chat-log / memory / prompt migrations (`migration_002`–`004`)~~ — **Done (tree)** (same pack)  
6. Product `graph_checkpoint` / `conversation_outbox_sqlite` flag defaults remain **off**  
7. ~~Broader admission surface wiring (`admit_task_spec` on every interactive turn)~~ — **opt-in interactive wire Done (tree)** (Wave20; default **off**)

Do **not** declare S1 Go from this evidence alone.
