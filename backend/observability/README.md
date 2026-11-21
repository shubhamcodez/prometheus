# Observability: traces → hierarchical spans → metrics → evals → optimization

Each **model** (OpenAI, xAI, local) is traced independently. Memory and context
assembly are first-class: episodic retrieval, semantic facts, and a cache-aware
system prefix are recorded on every turn.

## Memory + context (production path)

- **Memory index** persists to `data_root()/memory/items.jsonl` (episodic windows,
  semantic facts, summaries in one file). First boot copies legacy
  `vector_store.jsonl` and `facts.json` if `items.jsonl` is absent and leaves
  those files in place. Rank: 0.50 cosine + 0.20 lexical + 0.15 retention
  (`exp(-age_days / strength)`) + 0.15 importance. Strength is written to
  `strength.json` when a hit is used and applied over `items.jsonl` on load.
  `GET /memory/map` is a PCA
  projection of the stored embeddings.
- **Write-back** runs after a successful turn: durable first-person
  facts go into the same index; the chat is re-ingested. The chat JSONL log
  stays append-only; a `summary_checkpoint` on the header stands in for the
  prefix inside the prompt.
- **Context assembly** (MemGPT/Letta + CAL): stable prefix (identity, policy,
  core facts) then dynamic (working state, episodic hits, tools). History is
  compacted to a token budget. The user turn is not stuffed with memory.
- Token budgets live in `prometheus-config.yaml` under `context:`
  (`system_stable_tokens`, `system_dynamic_tokens`, `history_tokens`,
  `memory_tokens`, `facts_tokens`, `identity_tokens`).
- `GET /memory/status` reports store size, fact count, and those budgets.

## Hierarchical spans (local LangSmith-style)

Every turn writes nested spans to `prometheus-observability/traces/spans.jsonl`:

```
turn
  ├ supervisor
  ├ retrieval
  ├ tools
  ├ llm
  └ specialist
```

- `GET /observability/spans?limit=200&trace_id=`
- Span attributes and errors are redacted (API keys, Bearer tokens, `sk-`/`xai-`).
- Flat `trace.jsonl` rows now include `trace_id` when a span is active so you
  can join a turn to its children.

## Structured logs + metrics

- JSON logs on the `prometheus.*` loggers (stderr + rotating `prometheus-observability/logs/app.jsonl`).
- Specialist steps (desktop clicks, coding, shell) append to `prometheus-observability/traces/actions.jsonl` and as span events. `GET /observability/actions`.
- New writes go to `prometheus-observability/`.
- Correlated with `trace_id` when a span is open.
- `GET /observability/logs?limit=200`
- In-process counters/histograms (Prometheus-shaped keys) flush to
  `prometheus-observability/optimization/metrics.json` every 15s.
- `GET /observability/metrics` returns `{ live, persisted }`.
- Turn metrics: `turns.total`, `turns.success`, `turns.error`,
  `turn.duration_sec`, `turn.tokens_in`, `turn.tokens_out`.
- **Daily usage** (`observability/usage_daily.py`) writes one file per local day at
  `prometheus-observability/usage/YYYY-MM-DD.json` when a trace is logged. Counts only:
  requests, success and failure, steps, tokens, task category, difficulty
  (easy / medium / hard), languages named in the user text, and CPU / memory / GPU
  samples. `GET /observability/usage/history?range=day|week|month|quarter|year|all`
  feeds the Usage page. The older `GET /observability/usage` window of the last 80
  traces is unchanged.
- Context/memory: `retrieval.calls`, `retrieval.hits`,
  `context.system_tokens` / `stable_tokens` / `dynamic_tokens`,
  `memory.writeback.facts` / `ingest` / `chunks`.

## Trace logging (automatic)

- Every chat/agent run is logged to `prometheus-observability/traces/trace.jsonl`.
- Fields: `provider`, `route` (chat | run_desktop | run_coding | run_shell | run_finance), `message`, `reply`, `success`, `error`, `duration_sec`, `token_input`, `token_output`, plus `category`, `difficulty`, and `languages` from the daily usage log. A `step_count` passed in `extra` is stored on the row.
- **Streaming chat** (`/chat/send-message/stream` on the chat path) now also writes a trace row when the stream completes.
- **Success rates, tokens, errors** can be aggregated per model via `GET /observability/traces` or `observability.optimize.aggregate_trace_stats()`.
- **Encrypt-at-rest (opt-in, F16):** `PROMETHEUS_ENCRYPT_TRACES=1` seals each JSONL line via `auth.secret_box` (DPAPI on Windows). `PROMETHEUS_ENCRYPT_CHECKPOINTS=1` seals checkpoint files the same way. Defaults remain plaintext. Age retention: `PROMETHEUS_TRACE_RETENTION_DAYS` / `PROMETHEUS_CHECKPOINT_RETENTION_DAYS` (default **30**; `0` disables). Trace age prune runs on file rotate and via `observability.secure_persist.prune_traces`.

## Automatic post-turn loop (eval cases + suggestion files)

After each **successful** turn (trace written), the backend schedules **background** work (does not block the HTTP response):

1. **Eval generation** (default **off**): set `ADA_AUTO_EVAL_GEN=1` to run the same generator as `POST /observability/evals/generate`. New cases are **appended** to `eval_cases.jsonl` with `meta.source = "eval_gen_auto"`.
2. **Stats refresh** (default **off**): `ADA_AUTO_OPTIMIZATION_SUGGESTIONS=1` refreshes trace and eval aggregates in `optimization_stats.json`. It does not write prompt or code suggestions. Harness edits are applied only by `/improve`.

**Environment variables** (all optional):

| Variable | Default | Meaning |
|----------|---------|---------|
| `PROMETHEUS_AUTO_OBSERVABILITY` | `1` | Master switch for the background task |
| `PROMETHEUS_AUTO_EVAL_GEN` | `0` | Generate eval cases from logs |
| `PROMETHEUS_AUTO_EVAL_COOLDOWN_SEC` | `60` | Min seconds between eval generations |
| `PROMETHEUS_AUTO_EVAL_NUM_TRACES` | `15` | Traces sampled for each auto generation |
| `PROMETHEUS_AUTO_EVAL_NUM_CASES` | `2` | Max cases appended per run |
| `PROMETHEUS_AUTO_OPTIMIZATION_SUGGESTIONS` | `0` | Refresh trace and eval aggregates |
| `PROMETHEUS_AUTO_OPT_COOLDOWN_SEC` | `600` | Min seconds between optimization runs (10 min) |

Set any `PROMETHEUS_AUTO_*` value to `0` / `false` / `off` to disable that piece.

## Evals (multi-turn, from logs)

1. **Generate evals from logs** (LLM-based):  
   `POST /observability/evals/generate?num_traces=30&num_cases=5`  
   Uses recent trace logs to create multi-turn eval cases (coherence / task chains).

2. **Run evals for all models**:  
   `POST /observability/evals/run?case_limit=20`  
   Runs each eval case with both OpenAI and xAI; records **pass@1** per provider.

3. **List cases/runs**:  
   `GET /observability/evals/cases`, `GET /observability/evals/runs`.

## Optimization (periodic)

- **Run optimization step**:  
  `POST /observability/optimization/run`  
  Aggregates traces + eval runs → per-model success rate and eval pass rate. Harness changes are applied by `/improve`, not by this endpoint.

- **Read latest stats**:  
  `GET /observability/optimization`  
  Returns last run’s `trace_stats`, `eval_pass_at_1`, and `suggestions`.

## HumanEval benchmark (optional)

- `POST /observability/human-eval?max_problems=5`  
  Runs HumanEval-style code-gen benchmark per model. Requires `datasets` and the HumanEval dataset; otherwise returns a stub with install instructions.

## Loop corruption mitigation

- **Guards** in the desktop agent: if the same action repeats 3 times in a row, the loop stops early (“Loop guard: repeated action; stopping.”).
- Reduces runaway and degenerate loops.

## Apps (usage patterns)

- **Code gen debug**: enable extra tracing and run evals on code-related goals; use HumanEval for pass@k.
- **Adaptive tutor**: use multi-turn evals for coherence; curriculum = ordered eval difficulty.
- **Personalized**: use optimization stats per user/session to tune prompt or params (extend optimization layer to store per-user suggestions).
