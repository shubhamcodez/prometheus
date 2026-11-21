# MERGE NOTES — S1 LangGraph checkpointer foundations

**Wave:** Wave12b  
**Date:** 2026-11-19  
**Do not commit** as part of this land; stage only owned paths.

## Owned paths

- `backend/runtime/graph_checkpointer.py` (new)
- `backend/agents/graph_checkpoint.py` (new)
- `backend/agents/router.py` (`create_router_graph(checkpointer=...)`)
- `backend/runtime/__init__.py`
- `backend/agents/admission_task_spec.py` (residual pointer only)
- `backend/tests/test_s1_graph_checkpointer.py` (new)
- `docs/release/s1-graph-checkpointer.md`
- `docs/release/s1-graph-checkpointer-MERGE_NOTES.md`
- `docs/release/s1-evidence.md`
- `docs/release/s0-evidence.md` (S1 rows only)
- `docs/release/s1-admission-outbox.md` / `s1-task-machine-e2e.md` / sibling residual pointers
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Verify

```text
cd backend
python -m unittest tests.test_s1_graph_checkpointer tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

→ **11 + 7 + 4 + 10 OK**

## Not claimed

- S1 / S0 / G2 Go
- Product-wide `ainvoke` thread_id wiring
- Automatic replan execution
- Leap commit / Actions URL
- True installer E2E
- Full JSON→SQLite task snapshot migration
