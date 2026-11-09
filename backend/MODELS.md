# LLM models

Checked against the provider docs on 21 Oct 2026.

## OpenAI

- **Chat, stream, vision, and agent calls:** `gpt-5.4` (`agents/models/openai_client.py`). Stable snapshot: `gpt-5.4-2026-03-05`.
- **Supervisor routing:** `gpt-5.4-mini` (`models.routing_openai` in config, else `OPENAI_ROUTING_MODEL`).
- **Override:** `OPENAI_CHAT_MODEL` and `OPENAI_VISION_MODEL`.

GPT-5 and o-series models use `max_completion_tokens` on Chat Completions. `o1`, `o3`, and `o4` skip a custom `temperature`.

## xAI

- **Chat and vision:** `grok-4.7` (`agents/models/xai_client.py`). Text and image in, text out, 500k context.
- **Supervisor routing:** `grok-4.7` (`models.routing_xai`, else `XAI_ROUTING_MODEL`).
- **Override:** `XAI_CHAT_MODEL` and `XAI_VISION_MODEL`.

`grok-4-1-fast-non-reasoning` is no longer the default.

## Anthropic

Checked against the Claude docs on 2 Nov 2026.

- **Chat, stream, vision, and agent calls:** `claude-opus-5-5` (`agents/models/anthropic_client.py`). Messages API at `https://api.anthropic.com/v1/messages`. 1M context. The app translates Chat Completions calls, including screenshots, into that API.
- **Supervisor routing:** `claude-haiku-5-5` (`models.routing_anthropic`, else `ANTHROPIC_ROUTING_MODEL`).
- **Override:** `ANTHROPIC_CHAT_MODEL` and `ANTHROPIC_VISION_MODEL`.
- **Key:** `ANTHROPIC_API_KEY` in Settings. Opus 5.5 keeps adaptive thinking on and takes `output_config.effort` (`low`, `medium`, `high`, `xhigh`, `max`; default `medium`). It rejects `temperature` and an assistant prefill.

## DeepSeek

Checked against the DeepSeek docs on 2 Nov 2026.

- **Chat, stream, and vision:** `deepseek-flash` (`agents/models/openai_compat.py`). OpenAI-compatible API at `https://api.deepseek.com`. 1,048,576-token context.
- **Supervisor routing:** `deepseek-flash` (`models.routing_deepseek`, else `DEEPSEEK_ROUTING_MODEL`).
- **Override:** `DEEPSEEK_CHAT_MODEL` and `DEEPSEEK_VISION_MODEL`.
- **Key:** `DEEPSEEK_API_KEY`. `reasoning_effort` is `none`, `low`, `high`, or `max` (default `high`). `none` turns thinking off.

## GLM

Checked against the Z.AI docs on 2 Nov 2026.

- **Chat:** `glm-5.3`. Text only. 1M context. OpenAI-compatible API at `https://api.z.ai/api/paas/v4/`.
- **Vision:** `glm-5.3-flash`. Screenshots use this model.
- **Supervisor routing:** `glm-5.3-flash` (`models.routing_glm`, else `GLM_ROUTING_MODEL`).
- **Override:** `GLM_CHAT_MODEL` and `GLM_VISION_MODEL`.
- **Key:** `ZAI_API_KEY` (`GLM_API_KEY` is accepted too). `reasoning_effort` is `low`, `high`, or `max` (default `max`). Requests send thinking enabled; turning it off is rejected.

## Kimi

Checked against the Moonshot docs on 2 Nov 2026.

- **Chat, stream, and vision:** `kimi-k3.1-pro` (`agents/models/openai_compat.py`). OpenAI-compatible API at `https://api.moonshot.ai/v1`. 1,048,576-token context.
- **Supervisor routing:** `kimi-k3.1-pro-highspeed` (`models.routing_kimi`, else `KIMI_ROUTING_MODEL`).
- **Override:** `KIMI_CHAT_MODEL` and `KIMI_VISION_MODEL`.
- **Key:** `MOONSHOT_API_KEY` (`KIMI_API_KEY` is accepted too). `reasoning_effort` is `low`, `high`, or `max` (default `max`). Temperature and the other sampling fields are fixed by the API, so the client omits them.

Thinking effort is a per-provider setting (`models.generation` in the config, model menu and Settings). OpenAI, xAI, DeepSeek, GLM, and Kimi chat replies send it as `reasoning_effort`. Claude sends `output_config.effort`. Routing stays on the smaller routing model and does not use this setting.

| Provider | Model | Context | Efforts | Default | Fast |
| --- | --- | --- | --- | --- | --- |
| OpenAI | `gpt-5.4` | 1.05M | none, low, medium, high, xhigh | none | `service_tier: fast` |
| xAI | `grok-4.7` | 500k | low, medium, high, xhigh | high | Not on the public API |
| Anthropic | `claude-opus-5-5` | 1M | low, medium, high, xhigh, max | medium | — |
| DeepSeek | `deepseek-flash` | 1.05M | none, low, high, max | high | — |
| GLM | `glm-5.3` | 1M | low, high, max | max | — |
| Kimi | `kimi-k3.1-pro` | 1.05M | low, high, max | max | — |
| Local | GGUF via llama-server | machine budget | — | — | — |

## Local

A downloaded GGUF uses `agents/local_models.py` and `agents/llama_cpp_bin.py`. Settings keeps one hardware-based suggestion and lists the rest of the catalog by size (smaller / mid-size / larger), with download, cancel, and delete. One `llama-server` process. Context length and the parallel-sequence count (`-np`) come from `inference_budget()` below, then from the GGUF in front of the loader. See `agents/hardware.py` for the RAM and GPU probe.

Alternatively, Settings → Local can point at a system OpenAI-compatible server on loopback (Ollama, LM Studio, a hand-started llama.cpp server, …). Enter a port (`11434`), `localhost:1234`, or a full URL (`http://127.0.0.1:11434/v1`). Only localhost / 127.0.0.1 / ::1 are accepted (`agents/local_endpoint.py`). The synthetic model id is `external`.

Runtime pick (fastest *supported* llama.cpp build): discrete NVIDIA → CUDA; AMD → Vulkan; Snapdragon / ARM64 Windows → **CPU** when GenieX is not serving (Adreno OpenCL cannot hold typical multi-GB chat GGUFs; stock llama.cpp does not expose Hexagon). Chat waits out `/health` “Loading model” instead of returning a raw 503.

On a Qualcomm Hexagon NPU, Prometheus downloads GenieX (`agents/geniex_bin.py`) and serves chat from `http://127.0.0.1:8101/v1`. A normal GGUF is pulled as `Q4_0` and run with GenieX's llama.cpp backend (`--compute hybrid`). The catalog row `qwen3-4b-qairt` is a Qualcomm AI Hub bundle and uses the `qairt` backend, which stays on the NPU. NVIDIA, AMD, Intel, and machines without Hexagon never download GenieX. Until that server answers `GET /v1/models`, the NPU client still uses the in-process Phi-3.5 ONNX loop.

### Inference budget

`inference_budget()` in `agents/hardware.py` is the structured plan for local execution. It does not download a runtime and it does not map a GGUF. `plan_inference_budget(ram_gb=..., devices=..., runtimes=..., free_ram_gb=...)` is the same math for a machine the caller describes, which is what the tests use for a 16 GB / 6 GB PC. `runtimes` has to name a backend that was actually checked (`cuda` from nvidia-smi, `rocm` from rocm-smi, `vulkan` from the loader, `metal` on Apple Silicon, `geniex` when that binary is installed). A GPU with no verified runtime stays on the CPU plan.

`reliable` means the probe and the planner finished. It does not mean a GPU context was created or that a model loaded. On probe failure `reliable` is false, `max_concurrent_local_slots` is 1, and `notes` says why.

| Key | Type | Meaning |
| --- | --- | --- |
| `device` | str | `cuda`, `vulkan`, `rocm`, `metal`, `npu`, or `cpu` |
| `runtime` | str | `llama.cpp-cuda`, `llama.cpp-vulkan`, `llama.cpp-rocm`, `llama.cpp-metal`, `llama.cpp-cpu`, or `geniex` |
| `max_concurrent_local_slots` | int | Parallel sequences in the one local server. 1 on a 16 GB / 6 GB class machine, on CPU-only, and on NPU |
| `context_tokens` | int | Operational cap for local models on this memory. The training context stays in the GGUF |
| `vram_mb` | int or null | Discrete VRAM in MiB. Null when memory is shared or there is no discrete GPU |
| `ram_mb` | int or null | System RAM in MiB. Null when the probe could not read it |
| `headroom_mb` | int | RAM kept for the OS and this app |
| `notes` | str | Why this plan was chosen |
| `reliable` | bool | False when the probe failed |

Extra fields a UI can show: `profile`, `kv_cache` (`q8_0` or `f16`), `offload` (`all`, `partial`, `none`, `npu`), `reference_gb` (the GGUF size the plan was designed around).

Planner output for three profiles (no weights loaded):

| Profile | device | slots | context | vram_mb | ram_mb | headroom_mb | reference_gb |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 16 GB RAM, 6 GB NVIDIA, CUDA verified | `cuda` | 1 | 8192 | 6144 | 16384 | 4096 | 2.5 (3B-4B Q4) |
| 16 GB RAM, no verified accelerator | `cpu` | 1 | 4096 | null | 16384 | 4096 | 2.0 |
| 64 GB RAM, 24 GB NVIDIA, 48 GB free | `cuda` | 2 | 16384 | 24576 | 65536 | 8192 | 9.0 (14B Q4) |

On the 6 GB plan a 2.0 GB Q4 file is a full offload (`ngl` 99). A 4.7 GB Q4 file is partial: the planner keeps 24 of an assumed 32 layers on the GPU (`fit_fraction` 0.835 before a 10% layer haircut) with q8_0 K and V and flash attention on. The 24 GB plan leaves KV at f16 and allows two sequences because that KV fits twice beside a 14B Q4.

`plan_local_launch(budget, model_gb=..., model_path=..., entry=...)` returns `n_ctx`, `ngl` (99 means every layer), `n_parallel`, `cache_k`, `cache_v`, and `flash_attn`. The loader passes those to `llama-server`. A binary that rejects the cache flags is started once more without them. An allocation failure with `ngl` above 0 is started once more at `ngl` 0 and at most 4096 tokens. OpenCL, CPU, and unrecognized builds always get `ngl` 0. `PROMETHEUS_LOCAL_NCTX` still overrides the context cap when it is an integer of at least 512.

`runtime_status()` includes `inference_budget`. After a load it also includes `launch` (the flags actually spawned, including `retry` when the second start was the one that stayed up). `inference_budget(allow_probe=False)` returns immediately while the hardware probe is still pending.

### Mid-conversation model switch

`POST /settings/model/switch` (`agents/model_switch.py`) refuses a switch while a run for that chat is still active (including in-flight tools/edits). Continuity is an extractive **text + artifact handoff** persisted on agent-state and injected once into the next turn — not KV transfer.

**KV same-family limits:** OpenAI ↔ xAI ↔ local never share KV. GenieX (`:8101`) and llama-server expose chat Completions only (no KV export). In-process QNN `past_key_values` are tied to the live HTP session and absolute `cos_cache` positions, so they are not a portable snapshot across `reset_sessions`, process restart, or provider change. Mid-conversation continuity is a **sealed handoff** (`seal_sha256` + `prefix_cache_mode=sealed_reprefill` in `agents/kv_continuity.py` / `model_switch.py`): the destination model force-re-prefills the sealed text (and may `read_note` artifacts). `kv_reuse` stays false. Soft compression is measured under the keep rule (`memory/soft_compress.py`); fail → do not adopt.

Host **shell** stays off in a packaged install unless `PROMETHEUS_ENABLE_SHELL=1`. **Finance** uses yfinance. The coding sandbox also allows matplotlib, numpy, pandas, and yfinance. Market data is informational, not financial advice.
