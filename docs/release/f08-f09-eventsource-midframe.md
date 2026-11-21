# F08/F09 — fetch-SSE mid-frame reconnect (after_seq)

Closes the prior “live browser EventSource mid-frame” residual at the strongest
feasible automated level for this product.

## Fact about the client

Chat streaming uses **`fetch` + `ReadableStream` SSE** (`sendMessageStream` in
`frontend/src/api.js`). It does **not** use `window.EventSource`. Playwright is
not a frontend dependency. A Chromium EventSource harness would not exercise the
real path.

## Closed here

| Piece | Proof |
| --- | --- |
| Stream publishes durable user cursor before tokens | `type: "accepted"` SSE with `after_seq` (= user seq) in `backend/main.py` |
| Mid-frame body close → UI reconcile via `after_seq` | `reconcileAfterMidFrameDrop` + App.jsx `STREAM_CLOSED` path |
| No duplicate assistant turns | `mergeMessagesAfterReplay` upgrades optimistic rows / skips by id·seq |
| Node automated suite | `frontend/src/sseReplayReconcile.test.js` (6 tests) |
| Chat-log mid-frame cursor | `tests/test_f08_f09_sse_replay.py::test_mid_frame_accepted_after_seq_replays_assistant_once` |

## Honest residual (narrow)

- **Native `EventSource` API E2E in a real browser:** N/A for this client (not used). Closest proof is the node ReadableStream mid-frame simulation + chat-log `after_seq` replay.
- Full crash/reconnect/conflict **S1 Go** oracle suite (schedule/peer/conflict receipts) remains open at the gate level — this only closes the F08/F09 mid-frame UI residual.

## Verify

```text
cd frontend
node --test src/sseReplayReconcile.test.js

cd ../backend
python -m unittest tests.test_f08_f09_sse_replay tests.test_f08_f09_surface_turns tests.test_f08_f09_admission_commit -v
```
