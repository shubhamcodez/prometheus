# Merge onto dirty D:\JARVIS main (do not commit on main from this worktree)

## Worktree

- Path: `C:\Users\007sh\.cursor\worktrees\f08-f09-eventsource-midframe`
- Branch: `fix/v5-f08-f09-eventsource-midframe` (from `e0ef7f3`, seeded with dirty-main F08/F09 files)
- Related prior: `C:\Users\007sh\.cursor\worktrees\f08-f09-residuals-a1b2c3d4`

**Do not commit these changes on dirty `main`.** Copy the delta onto the dirty tree / PR as needed.

## Copy these (delta)

- `frontend/src/sseReplayReconcile.js` (**NEW**)
- `frontend/src/sseReplayReconcile.test.js` (**NEW**)
- `frontend/src/api.js` — `onAccepted` + `type: "accepted"` handling; `fetchMessagesAfterSeq` already present
- `frontend/src/App.jsx` — mid-frame `STREAM_CLOSED` → `reconcileAfterMidFrameDrop`
- `backend/main.py` — stream yields `accepted` with `after_seq` after user commit
- `backend/tests/test_f08_f09_sse_replay.py` — +1 mid-frame accepted-cursor case
- `docs/release/f08-f09-eventsource-midframe.md` (**NEW**)
- `docs/release/f08-f09-eventsource-midframe-MERGE.md` (**NEW**)
- `docs/release/f08-f09-residuals.md` — residual list updated
- `docs/release/f08-f09-slash-surfaces.md` — residual list updated
- `docs/release/s1-evidence.md` — mid-frame proof row
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` — F08/F09 notes

## Verify after copy

```text
cd frontend && node --test src/sseReplayReconcile.test.js
cd ../backend && python -m unittest tests.test_f08_f09_sse_replay tests.test_f08_f09_surface_turns tests.test_f08_f09_admission_commit -v
```

## Status claim after merge

| Item | Claim |
| --- | --- |
| Fetch-SSE mid-frame `after_seq` reconcile | **Done (tree)** — node + chat-log proofs |
| Native browser `EventSource` E2E | **N/A** (client does not use EventSource) |
| S1 Go (full crash/conflict oracles) | Still **Not Go** |
