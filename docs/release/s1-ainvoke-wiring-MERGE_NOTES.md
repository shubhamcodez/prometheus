# MERGE NOTES — S1 product ainvoke thread_id / invoke_config wiring foundations

**Wave:** Wave16  
**Date:** 2026-11-19  
**Do not commit** as part of this land; stage only owned paths.

## Owned paths

- `backend/agents/graph_checkpoint.py` (`ainvoke_with_config` / lazy checkpointer import)
- `backend/agents/state.py` (`thread_id` + admission stamp fields)
- `backend/agents/router.py` (docstring)
- `backend/main.py` (send-message + stream ainvoke)
- `backend/agents/orchestrator_schedule.py` (`_fire_one`)
- `backend/custom_agents/scheduler.py` (`_invoke`)
- `backend/custom_agents/dialogue.py` (`_typed_peer_reply`)
- `backend/tests/test_s1_ainvoke_wiring.py` (new)
- `backend/tests/test_orchestrator_schedule.py` (config=None mocks + admission close + thread_id assert)
- `backend/tests/test_agent_dialogue.py` / `test_always_on_agents.py` / `test_f08_f09_admission_commit.py` / `test_closeout.py` / `test_unattended_ceiling.py` / `test_path_guards.py` / `test_product_surfaces.py` (`ainvoke(..., config=None)` stubs)
- `docs/release/s1-ainvoke-wiring.md`
- `docs/release/s1-ainvoke-wiring-MERGE_NOTES.md`
- `docs/release/s1-evidence.md`
- `docs/release/s0-evidence.md` (S1 rows only)
- `docs/release/s1-graph-checkpointer.md` (residual pointer)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

→ **9 + 11 + 10 + 7 + 4 + 10 OK**

## Not claimed

- S1 / S0 / G2 Go
- Default checkpointed product graph
- Automatic replan execution
- Leap commit / Actions URL
- True installer E2E
- Full JSON→SQLite task snapshot migration
