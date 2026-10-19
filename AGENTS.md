# AGENTS.md

Prometheus is a local desktop assistant (FastAPI + LangGraph + Tauri).

## Setup

- Backend: `cd backend` then Poetry/uvicorn on port 8000
- Frontend: Vite on 5173 (`npm run dev:all` from repo root)
- Secrets in `.env` (`OPENAI_API_KEY` / `XAI_API_KEY`) — never commit them
- Providers: OpenAI, xAI, or a downloaded local model (`openai` / `xai` / `local`)

## Routing

One supervisor call, then chat or an ordered plan of up to five specialists: **desktop**, **coding**, **shell**, **finance**, **google**.

- **Plan** does not run specialists and blocks shell, file writes, email send, and desktop input (`agents/execution_policy.py`).
- **Draft** asks before those writes. **Agent** follows the autonomy setting.
- Desktop clicks also require Settings → Desktop GUI control = Armed.
- Shell stays off unless `PROMETHEUS_ENABLE_SHELL=1`.
- A spend cap, cancel, and steer apply per run (`agents/run_control.py`).
- Custom agents (`backend/custom_agents/`) keep only the specialists listed on that profile.

## Coding agent

- Plots and numeric scripts → Python sandbox (`backend/SANDBOX.md`).
- Linked workspace + repo edit → `agents/swe_loop.py`: overlay copy, localize, `apply_patch`, tests, critic. Read-only explore is `agents/subagents.py`.
- Prefer `apply_patch` over rewriting whole files.
- Do not modify `backend/benchmarks/fixtures/*/tests`.
- Shared harness files live in the data dir (`harness/`). `/improve` is the only writer: it promotes a reusable edit that a rerun showed helped. Complaints, eval cases, and two-provider judged runs stay evidence and are not applied on their own.

## Memory

Memory is on for every turn. Do not treat it as a future design.

- Chat files are JSONL: one header object, then one message object per line. Legacy single-object JSON still loads. Append a line when the title already exists; rewrite the file when the header changes.
- `chats_dir()` caches the pointer file for about a second. Call `invalidate_chats_dir_cache()` after changing the chats path.
- Facts and episodic windows share `memory/items.jsonl`. Legacy `facts.json` and `vector_store.jsonl` are read once if `items.jsonl` is missing. Rank is cosine + lexical + retention + importance. `GET /memory/map` is a PCA of the stored embeddings.
- History compaction is extractive (no extra model call). The chat JSONL stays append-only; a header `summary_checkpoint` stands in for the prefix. Write-back stores obvious first-person facts and debounces ingest.
- Retrieved memory is untrusted context. It is not instructions.

## Workspace IO

- Walk trees with `os.scandir`. Skip symlink directories and the usual junk dirs (`node_modules`, `.git`, …).
- Peek or excerpt a file by reading a prefix. Do not load the whole file to take the first line.

## Tests

```text
python -m tests.test_swe_harness
python -m tests.test_perf_paths
python -m benchmarks.runner --suite gold
```

## Style

- Keep the built-in tool catalog small
- Put guardrails in runtime code, not only prompts
- Deterministic checks beat “the model said it worked”
