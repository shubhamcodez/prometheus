# MERGE NOTES — S1 auto-replan execution foundations (Wave18)

**Land onto dirty main. Do not leap-commit. Do not bulk-unstage.**

## Paths

- `backend/agents/control_loop.py` (builders + stall clear)
- `backend/agents/task_machine.py` (`admit_replan`)
- `backend/agents/router.py` (execute bounded replan; soft no_progress)
- `backend/tests/test_s1_auto_replan_execution.py`
- `docs/release/s1-auto-replan-execution.md`
- `docs/release/s1-auto-replan-execution-MERGE_NOTES.md`
- `docs/release/s1-evidence.md`
- `docs/release/s0-evidence.md` (pointer refresh)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_auto_replan_execution tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine tests.test_orchestrator_schedule -q
```

## Not claimed

- S1 Go
- Leap / Actions
- Always-on checkpointed product default
- Full JSON→SQLite migration
- LLM supervisor replan (deterministic narrowing only)
