# MERGE NOTES — S1 product writer cutover / admit_task_spec wiring (Wave20)

**Land onto dirty main. Do not leap-commit. Do not bulk-unstage.**

## Paths

- `backend/config.py` (flags + helpers)
- `backend/runtime/admission_store.py` (`set_status`)
- `backend/runtime/store_migration.py` (docstring residual pointer)
- `backend/agents/tasks.py` (dual-write mirror)
- `backend/agents/admission_task_spec.py` (`persist_interactive_admission`)
- `backend/agents/admission.py` (interactive opt-in wire)
- `backend/tests/test_s1_product_writer_cutover.py` (new)
- `docs/release/s1-product-writer-cutover.md`
- `docs/release/s1-product-writer-cutover-MERGE_NOTES.md`
- `docs/release/s1-json-sqlite-migration.md` (residual refresh)
- `docs/release/s1-admission-outbox.md` (residual refresh)
- `docs/release/s1-evidence.md`
- `docs/release/s0-evidence.md` (pointer refresh)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_product_writer_cutover tests.test_s1_json_sqlite_migration tests.test_s1_admission_outbox tests.test_s1_auto_replan_execution tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine tests.test_f08_f09_admission_commit -q
```

## Not claimed

- S1 Go
- Leap / Actions
- JSON-off / SQLite-only product writers (flags default off; dual-write only when on)
- Always-on checkpointed product default
- Chat-log / memory / approval / durable conversation-outbox migrations
