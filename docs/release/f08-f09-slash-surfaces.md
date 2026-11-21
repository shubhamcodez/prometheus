# F08/F09 — slash / introduce surface commits

## Closed in this worktree

Local chat surfaces that previously **only** client-appended via `/chat/append` now server-commit the user+assistant pair and return `server_committed` (same public meta shape as send/stream):

| Surface | API | Notes |
| --- | --- | --- |
| `/help` | `POST /chat/help` | Manual text served from `memory/surface_turns.py` |
| `/compact` | `POST /chat/compact` | Commits `/compact` + summary |
| `/handoff` | `POST /chat/handoff` | GET remains raw markdown (no commit) |
| `/recap` | `POST /chat/recap` | GET remains raw markdown (no commit) |
| catalog slash | `POST /chat/slash` (`commit=true` default) | Skips commit when `kind=prompt` (handoff to normal send) |
| `/introduce` | `POST /chat/surface-turn` | Wizard state stays client; each step is an atomic server pair |

Frontend skips `appendChatLog` when `server_committed` is true (UI still `appendMessage` for the open transcript).

## Honest residual (still Partial if strict)

See also `docs/release/f08-f09-residuals.md` (closes `/btw`·`/side`, `/search-memory`, local `/undo` restore, and chat-log disconnect replay).

- **F08 transport adapters:** schedule/peer/voice-action admission parity beyond stream/non-stream is unchanged.
- **Live browser EventSource mid-frame crash:** closed via fetch-SSE `after_seq` reconcile (see `f08-f09-eventsource-midframe.md`); native EventSource N/A. Chat-log `messages_after_seq` + run-id dedupe remain in `test_f08_f09_sse_replay`.
- **Other client-append paths not in this gap:** introduce attachment warning, and primary send’s pre-stream user `appendChatLog` (server still commits under run id on send/stream).
- **Introduce:** profile Q&A UX remains client-side; durability is via `surface-turn`, not a server wizard state machine.
