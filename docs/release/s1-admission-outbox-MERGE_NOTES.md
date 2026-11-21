# MERGE NOTES — S1 admission outbox foundations

**Wave:** Wave11a  
**Date:** 2026-11-19  
**Do not commit** as part of this land; stage only owned paths.

## Owned paths

- `backend/runtime/admission_store.py` (new)
- `backend/agents/admission_task_spec.py` (new)
- `backend/runtime/__init__.py`
- `backend/agents/admission.py`
- `backend/agents/task_machine.py`
- `backend/tests/test_s1_admission_outbox.py` (new)
- `backend/tests/test_f10_pr07_task_machine.py`
- `docs/release/s1-admission-outbox.md`
- `docs/release/s1-admission-outbox-MERGE_NOTES.md`
- `docs/release/s1-evidence.md`
- `docs/release/s0-evidence.md` (S1 rows only)
- `docs/release/s1-transport-enrollment.md` / `s1-task-machine-e2e.md` (residual pointers)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Not claimed

- S1 / S0 / G2 Go
- LangGraph checkpointer
- Leap commit / Actions URL
- True installer E2E
- Full replacement of JSON task snapshot writers
