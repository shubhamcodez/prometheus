# MERGE NOTES — S1 JSON→SQLite migration foundations (Wave19)

**Land onto dirty main. Do not leap-commit. Do not bulk-unstage.**

## Paths

- `backend/runtime/store_migration.py` (new)
- `backend/runtime/admission_store.py` (docstring residual pointer only)
- `backend/tests/test_s1_json_sqlite_migration.py` (new)
- `docs/release/s1-json-sqlite-migration.md`
- `docs/release/s1-json-sqlite-migration-MERGE_NOTES.md`
- `docs/release/s1-evidence.md`
- `docs/release/s0-evidence.md` (pointer refresh)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_json_sqlite_migration tests.test_s1_admission_outbox tests.test_s1_auto_replan_execution tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

## Not claimed

- S1 Go
- Leap / Actions
- Product writer cutover off JSON
- Always-on checkpointed product default
- Chat-log / memory / approval full migrations
- Conversation outbox SQLite durability
