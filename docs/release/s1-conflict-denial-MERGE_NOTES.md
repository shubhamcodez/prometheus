# Merge notes — S1 conflict/denial oracles (Wave9)

## Landed on dirty main (do not leap-commit from this alone)

| Path | Role |
| --- | --- |
| `backend/agents/admission_receipts.py` | Typed AuthorizationDenied / RevisionConflict / IdempotentReplay |
| `backend/main.py` | `PUT /workspace/file` → `admit_coding_patch_write` |
| `backend/memory/surface_turns.py` | Search reconnect stamps `IdempotentReplay` |
| `backend/tests/test_s1_conflict_denial_oracles.py` | **7 OK** |
| `docs/release/s1-conflict-denial-oracles.md` | Evidence |
| `docs/release/s1-evidence.md` | Gate still **Not Go** |
| `docs/release/s0-evidence.md` | S1 row refresh |
| `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` | Honest Done (tree) / Not Go |

## Verify

```text
cd backend
python -m unittest tests.test_s1_conflict_denial_oracles -q
```

## Do not claim

- S1 **Go**
- Transport enrollment closed
- Leap commit / Actions / installer E2E
