# Merge onto dirty D:\JARVIS main (do not merge this branch onto clean HEAD)

## Copy these (delta vs dirty main)

- backend/memory/surface_turns.py (NEW)
- backend/tests/test_f08_f09_surface_turns.py (NEW)
- docs/release/f08-f09-slash-surfaces.md (NEW)
- backend/main.py (~+89/-30 vs dirty main — surface routes only)
- frontend/src/App.jsx (~+81/-75 — skip client append when server_committed)
- frontend/src/api.js (+44 — postChatHelp/postChatHandoff/postChatRecap/postSurfaceTurn)

## Do NOT copy from this worktree (seed-only / already on dirty main)

- backend/memory/chat_log.py
- backend/memory/conversation_outbox.py
- backend/agents/admission.py
- backend/tests/test_f08_f09_admission_commit.py

## Verify

cd backend && python -m unittest tests.test_f08_f09_surface_turns -v
