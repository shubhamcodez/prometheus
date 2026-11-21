# Merge notes — S1 transport enrollment (Wave9b)

## Landed on dirty main (do not leap-commit from this alone)

| Path | Role |
| --- | --- |
| `backend/agents/admission.py` | `ENROLLED_TRANSPORTS` + `enroll_internal_transport` |
| `backend/agents/orchestrator_schedule.py` | Schedule wake enrolls before graph |
| `backend/custom_agents/scheduler.py` | Routine wake enrolls before graph |
| `backend/custom_agents/dialogue.py` | Peer ask enrolls + `commit_turn_pair` |
| `backend/tests/test_s1_transport_enrollment.py` | **10 OK** |
| `docs/release/s1-transport-enrollment.md` | Evidence |
| `docs/release/s1-evidence.md` | Gate still **Not Go** |
| `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` | Honest Done (tree) / Not Go |

## Verify

```text
cd backend
python -m unittest tests.test_s1_transport_enrollment -q
```

## Do not claim

- S1 **Go**
- TaskSpec / SQLite outbox closed
- Leap commit / Actions / installer E2E
