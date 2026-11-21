# MERGE NOTES — S1 default checkpointed product graph (feature-flag foundations)

**Wave:** Wave17  
**Date:** 2026-11-19  
**Do not commit** as part of this land; stage only owned paths.

## Owned paths

- `backend/agents/graph_checkpoint.py` (`graph_checkpoint_enabled` / `get_product_router_graph`)
- `backend/main.py` (`_get_router_graph` dual-path)
- `backend/agents/orchestrator_schedule.py` (`_fire_one` → product graph)
- `backend/custom_agents/scheduler.py` (`_invoke`)
- `backend/custom_agents/dialogue.py` (`_typed_peer_reply`)
- `backend/agents/router.py` (docstring)
- `backend/agents/task_machine.py` (comment pointer)
- `backend/config.py` (`graph_checkpoint` default False)
- `backend/tests/test_s1_default_checkpointed_graph.py` (new)
- `docs/release/s1-default-checkpointed-graph.md`
- `docs/release/s1-default-checkpointed-graph-MERGE_NOTES.md`
- `docs/release/s1-evidence.md`
- `docs/release/s0-evidence.md` (S1 rows only)
- `docs/release/s1-ainvoke-wiring.md` (residual pointer)
- `docs/release/s1-graph-checkpointer.md` (residual pointer)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine tests.test_orchestrator_schedule -q
```

→ **11 + 9 + 11 + 10 + 7 + 4 + 10 + 31 OK**

## Not claimed

- S1 / S0 / G2 Go
- Always-on checkpointed product default (flag stays off by default)
- Automatic replan execution
- Leap commit / Actions URL
- True installer E2E
- Full JSON→SQLite task snapshot migration
