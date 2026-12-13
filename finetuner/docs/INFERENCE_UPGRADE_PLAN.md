# Inferna local-inference upgrade plan

Written from current repo state (`finetuner/inference`, `finetuner/quantization`, UI tabs, tests)
plus public llama.cpp / hybrid-SD research. Each feature below maps to concrete APIs and a
**5-cycle** refine loop (research → implement+test → verify → commit+push → refine).

## Research baselines (cycle-0)

| Topic | Finding | Product implication |
|---|---|---|
| llama.cpp speculative | `--spec-type` supports `draft-simple`, `draft-mtp`, `ngram-simple` / `ngram-mod`, EAGLE/DFlash/DSpark; draft via `--spec-draft-model` / `-md`; length via `--spec-draft-n-max` | Wire llama.cpp, not only vLLM/TGI. Default local mode: `ngram-simple` (no second model) or `draft-mtp` when the GGUF has MTP heads. |
| True cloud SD | Closed OpenAI/Anthropic/xAI APIs expose logprobs for *generated* tokens only — not arbitrary client draft tokens. Distribution-preserving edge-cloud SD is **infeasible** without a verify-only endpoint ([arxiv:2606.25091](https://arxiv.org/html/2606.25091)). | Cloud path = **draft-then-verify/rewrite**: local draft (or n-gram) proposes; cloud large model accepts/rewrites. Keep OpenAI-compatible `/v1/chat/completions` surface. |
| imatrix / I-quants | `llama-imatrix -m f16.gguf -f calib.txt -o imatrix.gguf` then `llama-quantize --imatrix imatrix.gguf … IQ4_XS` | Deploy pipeline: optional calibration → imatrix step → I-quant type selector (`IQ4_XS`, `IQ3_XXS`, …). |
| KV cache | Prefer `q8_0`; asymmetric **K8V4** (`--cache-type-k q8_0 --cache-type-v q4_0`) needs flash-attn; never recommend `q4_0`/`q4` as default | Defaults + planner hints; UI option for K8V4. |
| FlashAttention | llama.cpp `-fa on\|off\|auto` (default auto). Quantized V cache effectively needs FA on. | Harden defaults: FA on for GPU llama.cpp / TRT; auto on Vulkan. |
| MoE | Expert residency / GPU-layer offload; keep experts on GPU when VRAM allows, else partial `-ngl` + CPU experts | Planner extras: `gpu_layers`, `moe_expert_offload` hints from VRAM + architecture. |
| Prefix cache | llama.cpp `--prompt-cache-all`; vLLM `--enable-prefix-caching` | Keep enabled by default for supporting engines; harden serve path when optimized. |
| OpenVINO / ONNX serve | Today: compile plans exist; live serve often falls back to Transformers | Prefer OV GenAI / onnxruntime-genai backends in `serve.py` before HF. |
| BitNet / MLX | No first-party surface; Apple already uses llama.cpp Metal | Stubs + docs only unless a clean path appears. |

## Architecture fit

Existing spine (do not fork):

- `InferenceOptimizationConfig` / `QuantizationConfig` — persisted knobs (no secrets)
- `MethodSupport` / `runtime_features` — UI enablement
- `build_serve_command` / `build_quantization_commands` — argv builders
- `recommended_config` — device recipes
- Secrets: in-memory on `ProjectConfig` + env (`HF_TOKEN` pattern); **never** `config.json`

---

## 1. Speculative decoding toggle + cloud key path (priority)

**Files:** `inference/specs.py`, `planner.py`, `runner.py`, `serve.py`, `http_server.py` (new hybrid backend), `chat_client.py`, `ui/inference_tab.py`, `ui/utility_pages.py`, `core/job.py`, `core/config_store.py`, `tests/test_inference.py`, docs

**Config additions** (`InferenceOptimizationConfig`):

| Field | Default | Role |
|---|---|---|
| `speculative_enabled` | `False` | Master toggle |
| `speculative_mode` | `"auto"` | `off` / `auto` / `ngram` / `mtp` / `draft_model` / `cloud_verify` |
| `speculative_tokens` | `0`→default `3` when enabled | Draft length (`--spec-draft-n-max` / vLLM N) |
| `speculative_draft_model` | `""` | Local draft GGUF / HF id |
| `speculative_cloud_provider` | `""` | `openai` / `anthropic` / `xai` |
| `speculative_cloud_model` | `""` | e.g. `gpt-4.1`, `claude-sonnet-4`, `grok-2` |

**Secrets** (memory/env only, mirror HF):

- `openai_api_key` ← `OPENAI_API_KEY`
- `anthropic_api_key` ← `ANTHROPIC_API_KEY`
- `xai_api_key` ← `XAI_API_KEY`

**Serve behavior:**

1. Local engines with SD support + mode ≠ `cloud_verify` → engine flags (llama.cpp / vLLM / TGI).
2. `cloud_verify` → built-in OpenAI-compatible proxy: local draft (llama-server or builtin) drafts; cloud verifier rewrites; keys from env/memory.
3. Planner: add `LLAMACPP` to `_SPECULATIVE_ENGINES`; expose toggle even when tokens=0 (toggle drives enablement).

**Cycles:** (1) config+UI+planner scaffolding (2) llama.cpp argv (3) cloud draft-verify backend + mocks (4) UI key fields + harden (5) defaults/docs polish

---

## 2. imatrix + I-quants

**Files:** `quantization/specs.py`, `planner.py`, `runner.py`, `ui/deployment_tab.py`, `tests/test_quantization.py`

- Extend bits/scheme or `extra_options` / new `quant_type` field: `Q4_K_M`, `IQ4_XS`, …
- If `use_imatrix` + calibration file: insert `llama-imatrix` argv before `llama-quantize --imatrix …`
- UI: GGUF-only “I-quant type” + “Build importance matrix” + calibration path (reuse AWQ calibration row pattern)

**Cycles:** (1) quant_type + IQ4_XS mapping (2) imatrix CLI step (3) UI (4) planner recommendations (5) docs + edge cases

---

## 3. MoE-aware fit / offload

**Files:** `inference/planner.py`, `devices.py`, `runner.py`, `specs.py` (`extra_options`)

- Detect MoE from `config.json` (`num_experts`, `num_local_experts`, arch name)
- Recipe: high VRAM → full `-ngl`; tight → lower `gpu_layers` + note expert CPU offload
- Notes surfaced in `InferenceRecommendation` / plan JSON

**Cycles:** detect → recipes → serve flags → tests → docs

---

## 4. KV cache defaults

**Files:** `specs.py` (add `K8V4` or virtual dtype), `planner.py`, `runner.py`, UI

- CPU default already `q8_0`; change GPU llama.cpp `AUTO` recommendations away from implying q4
- Add `k8v4` → emit asymmetric `--cache-type-k q8_0 --cache-type-v q4_0` + force FA on
- Never recommend `q4_0` as default in `recommended_config`

**Cycles:** enum+runner → recommendations → UI labels → estimate bytes for K8V4 → docs

---

## 5. FlashAttention defaults

**Files:** `planner.py`, `runner.py`, TensorRT compile path

- NVIDIA llama.cpp / TRT: `flash_attention=True` by default
- Vulkan/unknown: keep True but allow auto via extra `flash_attn_mode`
- When KV is quantized V, refuse FA off in `validate()` with a clear error

**Cycles:** defaults → validation → TRT flags → tests → docs

---

## 6. llama.cpp MTP / n-gram speculative wiring

Covered under §1 cycles 2–3; refine with mode-specific argv and acceptance of `--spec-type` lists.

---

## 7. Prefix cache hardening

**Files:** `runner.py`, `serve.py` `resolve_launch_command` fallback

- Ensure optimized llama.cpp path always passes `--prompt-cache-all` when enabled
- Fallback `find_llama_server` path currently **drops** FA/KV/prefix — fix parity with `build_serve_command`

**Cycles:** fallback parity → vLLM/TGI checks → tests → plan notes → docs

---

## 8. OpenVINO / ONNX real serve paths

**Files:** `serve.py` `_load_generation_backend`, optional `openvino_genai` / stronger ORT GenAI

- Try OpenVINO GenAI / OV compiled model before Transformers
- Prefer ORT GenAI for ONNX; keep Transformers last-resort with log warning

**Cycles:** OV path → ONNX path → tests with mocks → plan metadata → docs

---

## 9. BitNet / MLX

**Files:** `docs/RESEARCH.md`, optional stub enums marked unsupported

- Document: Apple via llama.cpp Metal; BitNet/MLX not first-class
- No broken integrations

---

## Cycle tracking convention

Commit messages:

```text
inference: cycle N/5 <area> — <short why>
```

Example: `inference: cycle 1/5 speculative — toggle + config scaffolding`

Plan document itself is cycle 0 deliverable (this file).

## Done checklist

- [x] Plan on `main`
- [x] Speculative UI toggle + config + serve
- [x] Cloud API key path (OpenAI/Anthropic/Grok) with mocked tests
- [x] llama.cpp speculative/MTP/ngram flags
- [x] imatrix / I-quant in quant planner/runner/UI (cycle 1+)
- [x] MoE planner hints (`--n-cpu-moe`)
- [x] Safer KV / FA defaults (+ K8V4)
- [x] Prefix-cache serve fallback parity
- [x] Stronger OV/ONNX serve backends (openvino-genai prefer path)
- [x] BitNet/MLX stubs/docs only
- [x] Focused pytest green; commits pushed to `origin/main`

### Cycle log (high level)

Distinct refine commits on `origin/main` (bundled labels do **not** multiply; later
cycles were added as separate research→apply→test→commit→push loops):

| Area | Distinct cycles | Notes |
|---|---|---|
| Plan | 0 | `docs/INFERENCE_UPGRADE_PLAN.md` |
| Speculative (+ MTP/ngram/cloud) | 5 | Toggle/UI, cloud verify, ngram-mod, timeout/empty-draft |
| imatrix / I-quants | 5 | IQ4_XS/IQ3_XXS, imatrix CLI, chunks, importance threshold |
| MoE | 5 | detect, `--n-cpu-moe`/`--cpu-moe`, draft MoE offload |
| KV / FA | 5 | q8_0/K8V4 defaults, FA validation, `flash_attn_mode`, UI labels |
| Prefix cache | 5 | fallback parity, vLLM/TGI flags, `--prompt-cache` path, cloud note |
| OpenVINO/ONNX serve | 5 | GenAI prefer, device map, ONNX EP, transformers fallback warning |
| BitNet/MLX | 1–2 | stubs + docs only |
