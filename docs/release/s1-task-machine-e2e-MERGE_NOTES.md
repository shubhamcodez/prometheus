# Merge notes — S1 task-machine persistence / budget E2E (Wave9c)

## Landed on dirty main (do not leap-commit from this alone)

| Path | Role |
| --- | --- |
| `backend/agents/task_machine.py` | `apply_budget_halt` + event list helpers |
| `backend/agents/agent_state.py` | `consume_step` on signatures; resume preserves spent budget |
| `backend/agents/tasks.py` | `budget` field; crash pause freezes live budget |
| `backend/agents/router.py` | Plan runner applies durable budget halt |
| `backend/tests/test_s1_task_machine_e2e.py` | **4 OK** |
| `docs/release/s1-task-machine-e2e.md` | Evidence |
| `docs/release/s1-evidence.md` | Gate still **Not Go** |
| `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` | Honest Done (tree) / Not Go |

## Verify

```text
cd backend
python -m unittest tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine -q
```

## Do not claim

- S1 **Go**
- TaskSpec / SQLite outbox closed
- LangGraph checkpointer / auto-replan execution
- Leap commit / Actions / installer E2E
