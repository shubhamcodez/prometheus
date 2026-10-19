# AGENTS.md

Prometheus is a local desktop assistant (FastAPI + LangGraph + Tauri).

## Setup

- Backend: `cd backend` then Poetry/uvicorn on port 8000
- Frontend: Vite on 5173 (`npm run dev:all` from repo root)
- Secrets in `.env` (`OPENAI_API_KEY` / `XAI_API_KEY`) — never commit them

## Coding agent

- Linked workspace + repo task → `agents/swe_loop.py` (overlay, patch, tests, critic)
- Shared harness files live in the data dir (`harness/`). `/improve` is the only writer: it promotes a reusable edit that a rerun showed helped. Complaints, eval cases, and two-provider judged runs stay evidence and are not applied on their own.
- Plots / numeric scripts → Python sandbox (`backend/SANDBOX.md`)
- Prefer `apply_patch` over rewriting whole files
- Do not modify `backend/benchmarks/fixtures/*/tests`

## Tests

```text
python -m tests.test_swe_harness
python -m benchmarks.runner --suite gold
```

## Style

- Keep the built-in tool catalog small
- Put guardrails in runtime code, not only prompts
- Deterministic checks beat “the model said it worked”
