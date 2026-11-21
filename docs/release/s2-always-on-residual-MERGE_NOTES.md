# Merge notes — S2 always-on residual (Wave10a)

## Worktree / tree

- Applied surgically on dirty `main` at `D:\JARVIS` (no leap commit).  
- **Do not** bulk-unstage the Wave index. `git add` only the paths below.

## Delivered (delta to take)

| File | Notes |
| --- | --- |
| `backend/agents/unattended_patch.py` | **NEW** — AA-09 staging helper |
| `backend/custom_agents/scheduler.py` | `_append_delivery` idempotent-only |
| `backend/tests/test_s2_always_on_residual.py` | **NEW** — **6 OK** |
| `docs/release/s2-always-on-residual.md` | Evidence |
| `docs/release/s2-always-on-residual-MERGE_NOTES.md` | This file |
| `docs/release/s2-evidence.md` | Always-on / staging / reclaim rows |
| `docs/release/s0-evidence.md` | S2 blocker wording |
| `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` | Honest Partial/Not Go |

## Verify

```text
cd backend
python -m unittest tests.test_s2_always_on_residual tests.test_always_on_agents tests.test_s2_external_zero_dupe tests.test_unattended_ceiling -q
```

## Status claim after merge

| Item | Claim |
| --- | --- |
| Always-on suite honesty | **Done (tree)** — **39 OK** |
| Chat-log exactly-once on reclaim | **Done (tree)** — OUT-01 oracle |
| Unattended patch stages for approval | **Done (tree)** — staging helper + **6 OK** |
| Full S2 Go | **Still Not Go** — leap / Actions / live Google |

## Do not claim

- S2 gate Go  
- Live Google reconcile  
- Leap commit / Actions URLs  
- SQLite WAL effect table closed
