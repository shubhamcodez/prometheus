# F08/F09 residuals — closed in this worktree

Extends the slash-surface `server_committed` pattern to the remaining client-append chat surfaces, and adds a disconnect-replay E2E at chat-log/outbox level.

## Closed here

| Surface | API | Notes |
| --- | --- | --- |
| `/search-memory` | `POST /chat/search-memory` | Search + commit user+assistant |
| `/btw` / `/side` | `POST /chat/side` | Chat-only generation (no agent plan), then durable pair |
| local `/undo` restore | `POST /chat/undo-restore` | Restores checkpoint then commits `/undo` turn |
| F09 disconnect replay | `messages_after_seq` + outbox | `tests/test_f08_f09_sse_replay.py` — lost SSE done frame → replay exactly once; same `run_id` dedupes |

Frontend skips `appendChatLog` when `server_committed` is true (UI still `appendMessage`).

## Honest residual (still Partial if strict)

- **Browser EventSource mid-frame crash:** **Closed at strongest feasible level** — see [`f08-f09-eventsource-midframe.md`](f08-f09-eventsource-midframe.md). Product uses fetch+ReadableStream SSE (not `window.EventSource`); node suite proves `after_seq` reconnect + no duplicate assistants; chat-log mid-frame accepted-cursor case added. Native EventSource E2E is **N/A**.
- **F08 transport adapters beyond stream/non-stream:** schedule/peer/voice-action admission parity unchanged from prior foundations.
- **Introduce attachment warning:** still a one-shot client `appendChatLog('assistant', …)` when files are attached during `/introduce`.
- **Primary send pre-stream user `appendChatLog`:** optimistic UI path may still client-append the user line before stream; server still commits under run id on send/stream (dedupe-safe).
- **SQLite WAL conversation outbox:** still the in-process stub (`conversation_outbox.py`).

## Verify

```text
cd backend
python -m unittest tests.test_f08_f09_surface_turns tests.test_f08_f09_sse_replay tests.test_f08_f09_admission_commit -v
```

Expected: **22 OK** (8 surface + 3 sse replay + 11 admission/commit), plus frontend `node --test src/sseReplayReconcile.test.js`.
