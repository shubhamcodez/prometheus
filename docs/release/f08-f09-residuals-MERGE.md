# Merge onto dirty D:\JARVIS main (do not commit on main from this worktree)

## Worktree

- Path: `C:\Users\007sh\.cursor\worktrees\f08-f09-residuals-a1b2c3d4`
- Branch: `fix/v5-f08-f09-residuals` (from `e0ef7f3`, seeded with dirty-main F08/F09 surface files)
- Related prior: `C:\Users\007sh\.cursor\worktrees\f08-f09-slash-3eb2d581` (`feat/v5-f08-f09-slash-surfaces`)

**Do not commit these changes on dirty `main`.** Copy the delta onto the dirty tree / PR as needed.

## Copy these (delta vs prior slash-surface merge)

- `backend/memory/surface_turns.py` — search-memory / side / undo-restore helpers
- `backend/main.py` — `POST /chat/search-memory`, `/chat/side`, `/chat/undo-restore`
- `backend/tests/test_f08_f09_surface_turns.py` — +3 cases
- `backend/tests/test_f08_f09_sse_replay.py` (**NEW**)
- `frontend/src/api.js` — `postSearchMemory` / `postSideTurn` / `postUndoRestore` / `fetchMessagesAfterSeq`
- `frontend/src/App.jsx` — skip client-append when `server_committed` for those surfaces
- `docs/release/f08-f09-residuals.md` (**NEW**)
- `docs/release/f08-f09-residuals-MERGE.md` (**NEW**)
- `docs/release/f08-f09-slash-surfaces.md` — residual list updated

## Do NOT treat as residual-only (already on dirty main from prior F08/F09 work)

- `backend/memory/chat_log.py`
- `backend/memory/conversation_outbox.py`
- `backend/agents/admission.py`
- `backend/tests/test_f08_f09_admission_commit.py`

## Verify after copy

```text
cd backend
python -m unittest tests.test_f08_f09_surface_turns tests.test_f08_f09_sse_replay tests.test_f08_f09_admission_commit -v
```

## Status claim after merge

| Item | Claim |
| --- | --- |
| `/search-memory` server commit | Done (tree) |
| `/btw` / `/side` server commit | Done (tree) |
| local `/undo` restore server commit | Done (tree) |
| Disconnect replay (chat-log + outbox) | Done (tree) — `test_f08_f09_sse_replay` |
| Live browser EventSource mid-frame E2E | **Closed (tree)** via fetch-SSE `after_seq` — see `f08-f09-eventsource-midframe.md` (EventSource N/A) |
