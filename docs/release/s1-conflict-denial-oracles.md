# S1 conflict / denial oracles — search + one coding patch

**Date:** 2026-11-19  
**Verdict:** Oracle package **Done (tree)** for conflict + denial receipts. **S1 gate remains Not Go** (leap + Actions + product checkpointer wiring / auto-replan execution still open). Launch-slice transport enrollment + task-machine E2E + admission outbox + LangGraph checkpointer foundations closed separately — see [`s1-transport-enrollment.md`](s1-transport-enrollment.md) · [`s1-task-machine-e2e.md`](s1-task-machine-e2e.md) · [`s1-admission-outbox.md`](s1-admission-outbox.md) · [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md).  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Interactive read-only search and one coding patch share admission / policy / evidence. **Go needs** crash / reconnect / conflict / denial correct. This pack closes **conflict + denial receipts** (and search reconnect as typed `IdempotentReplay`) on the true write-gate / HTTP boundary. Transport adapters are covered in the enrollment pack, not here.

## What landed

| Piece | Path |
| --- | --- |
| Shared receipt helpers | `backend/agents/admission_receipts.py` |
| Linked workspace PUT | `PUT /workspace/file` → `admit_coding_patch_write` (`main.py`) |
| Search reconnect stamp | `memory/surface_turns.run_search_memory_turn` → `IdempotentReplay` |
| Oracle suite | `backend/tests/test_s1_conflict_denial_oracles.py` **7 OK** |

### Receipt types

| Receipt | When |
| --- | --- |
| `AuthorizationDenied` | Shared `admit_write_kind("workspace_write")` / gateway refuses (Ask, …); no host mutation |
| `RevisionConflict` | Live file diverged under a staged patch; original bytes kept |
| `IdempotentReplay` | `/search-memory` reconnect with the same `run_id`; exactly one chat pair |
| `SearchCommitted` / `PatchCommitted` | First successful search commit / agent patch commit |

## Verify

```text
cd backend
python -m unittest tests.test_s1_conflict_denial_oracles -q
```

Expected: **7 OK**.

## Honest residuals (S1 still Not Go)

1. ~~Full transport enrollment (schedule wake, peer `ask <name>`, custom-agent) adapters.~~ **Done (tree)** — see [`s1-transport-enrollment.md`](s1-transport-enrollment.md) (**10 OK**); TaskSpec/SQLite outbox foundations — see [`s1-admission-outbox.md`](s1-admission-outbox.md) (**7 OK**)  
2. Leap commit + Actions reproducibility  
3. ~~Broader LangGraph persistence / auto-replan / hard budget exhaustion E2E (task-machine residual)~~ **Done (tree)** for automated launch slice — see [`s1-task-machine-e2e.md`](s1-task-machine-e2e.md); ~~LangGraph checkpointer foundations~~ **Done (tree)** — see [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md); auto-replan *execution* still open

Do **not** declare S1 Go from this evidence alone.
