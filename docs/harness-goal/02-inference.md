# Inference budget (workstream 2)

Baseline commit: `64730bbc0e9d9a19c108cd180cda0413e6ce0324`. No commit was made. No GGUF was downloaded. No llama-server process was started.

This PC has no installed GGUF, so there is no tokens/sec number. The timings below are the planner and the hardware probe only.

## 1. Research

Primary sources:

- llama.cpp KV formula and the bytes per cache type: [discussion #10068](https://github.com/ggml-org/llama.cpp/discussions/10068). `KV bytes = n_ctx × n_layer × n_head_kv × (key_length + value_length) × bytes_per_element`. f16 is 2 bytes. q8_0 is 34/32 = 1.0625. q4_0 is 18/32 = 0.5625. `n_batch` does not change KV size. Sliding-window, MLA, and Mamba caches do not use this shape.
- Current server flags (`-ngl`, `-fa`, `-ctk`/`-ctv`, `-fit`): [docs/multi-gpu.md](https://github.com/ggml-org/llama.cpp/blob/HEAD/docs/multi-gpu.md). Quantized V cache requires flash attention. `-fa auto` is the default and turns FA off when the device cannot do it, which then makes a quantized V cache fail the load.
- Build backends: [docs/build.md](https://github.com/ggml-org/llama.cpp/blob/HEAD/docs/build.md). CUDA, HIP/ROCm, Vulkan, Metal, SYCL, and OpenVINO are separate builds. DirectML is not among them.
- What those builds actually accelerate: [feature matrix](https://github.com/ggml-org/llama.cpp/wiki/Feature-matrix). CUDA and ROCm are the fast paths. Vulkan runs K-quants, MoE, and flash attention, and the wiki marks K-quants slower than CUDA/ROCm, with a few generation cases the other way (their link is issue #10879).
- Intel NPU via llama.cpp: [docs/backend/OPENVINO.md](https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/OPENVINO.md). The backend can target Intel CPU, GPU, and NPU. NPU's primary quant is Q4_0. The default context is the training length and the doc says that can OOM; the workaround is an explicit `-c`. `-np` greater than 1 is not supported on NPU.
- DirectML: [llama.cpp issue #7772](https://github.com/ggml-org/llama.cpp/issues/7772) and [Microsoft's DirectML page](https://learn.microsoft.com/en-us/windows/ai/directml/dml). DirectML is in sustained engineering. New Windows work is Windows ML / ONNX Runtime. There is no llama.cpp DirectML backend to call.
- Qualcomm: [GenieX README](https://github.com/qualcomm/GenieX/blob/main/README.md) and [notes/run.md](https://github.com/qualcomm/geniex/blob/main/notes/run.md). GenieX runs on Snapdragon only. The llama.cpp plugin takes GGUF and can target Hexagon, Adreno OpenCL, or CPU; Q4_0 is the precision they tell you to pick for Hexagon. The qairt plugin is NPU-only and wants a compiled bundle. Stock llama.cpp builds do not drive Hexagon.
- AMD NPU: [Ryzen AI LLM overview](https://ryzenai.docs.amd.com/en/latest/llm/overview.html). NPU and hybrid execution are ONNX Runtime GenAI (Lemonade is one front end). llama.cpp is the GPU/CPU path, not the NPU path. Ryzen AI 7000/8000 are GPU/CPU only.

Secondary, used only as a cross-check:

- [KV cache sizes, 2026 explainer](https://llmhardware.io/guides/kv-cache-quantization-ollama-llama-cpp) repeats the 34/32 and 18/32 block sizes and the "quantized V needs FA" rule. I followed the llama.cpp numbers, not this table's model examples.
- [canirunllm methodology](https://canirunllm.dev/methodology) argues for about 90% of discrete VRAM and about 70–75% of Apple unified memory. I hold back `max(768 MB, 12%)` of discrete VRAM (stricter than 10% on an 8 GB card, equal to the 768 MB floor on a 6 GB card) and 72% of RAM as the Metal working set. That 72% figure was not measured here; this machine is Windows on ARM.

Comparison that drove the code:

- A GPU name is not a runtime. CUDA is selected only when nvidia-smi listed a discrete NVIDIA GPU. ROCm is selected only when rocm-smi listed the card. Vulkan is selected for a non-NVIDIA discrete GPU when `vulkan-1.dll` or `vulkaninfo` is present, and the notes say that is a loader check, not a device init. NVIDIA without nvidia-smi does not fall through to Vulkan.
- Vulkan is the Windows AMD path this repo already downloads (`win-vulkan-x64`). I do not claim it matches CUDA. HIP is used only when rocm-smi answered.
- OpenVINO-on-NPU, Lemonade, DirectML, MLX, and vLLM can run models in other stacks. This process loads GGUF through the llama.cpp prebuild or GenieX. Selecting those stacks from the budget would report a success the loader cannot perform.
- KV quantization: q8_0 is the tight-GPU default (K and V together, flash attention forced on) because q4_0 is the lossier cache and the llama.cpp discussion treats it as optional. Roomy GPUs (>= 16 GB) keep f16. CPU quantizes K only, so a build without flash attention can still start. Vulkan keeps f16 and `-fa auto`, because an auto-disabled FA plus a quantized V cache is a failed load.
- A 7B–8B dense GQA model is about 128 KiB per token at f16 (the same band already in `agents/local_context.py`). 8192 tokens is about 1.0 GiB at f16 and about 0.53 GiB at q8_0 before the 1.55× buffer I add for the compute graph. A 4.7 GB Q4 file plus that cache plus a 512 MB graph does not fit in 6 GB after the 768 MB driver reserve. Full offload is the wrong plan there. A 2.0–2.5 GB Q4 file does fit, which is why the 6 GB plan is a 3B–4B configuration with one sequence.

## 2. What I used from D:\finetuner

Read only. No license file is in that tree. Nothing was copied. No new Poetry dependency.

| Path | Idea | Used here |
| --- | --- | --- |
| `finetuner/inference/planner.py` `recommended_config`, `_context_for_memory` | Device recipes with a short context on small memory; llama.cpp rather than vLLM when vLLM is absent | Separate pure planner. Context is a ladder (2048–32768), not their fixed 2048/4096/8192 steps |
| `finetuner/inference/planner.py` `moe_offload_recipe` | Keep MoE experts off a small GPU | If a GGUF header in the first 8 MB has `expert_count` > 1 and VRAM is under 24 GB, layers stay on CPU. I do not pass `--cpu-moe` / `--n-cpu-moe` |
| `finetuner/inference/runner.py` `append_llamacpp_runtime_flags` | `-ngl`, `--flash-attn`, `--cache-type-k/v` | Same flags, only when the budget's device is allowed to use them. Vulkan forces `-fa auto` and drops quantized V |
| `finetuner/inference/devices.py` `select_best_runtime` | Skip a present accelerator when the artifact cannot run there | Qualcomm NPU is `geniex` only when that binary is installed. Intel and Ryzen NPUs stay on the CPU plan |
| `docs/INFERENCE_UPGRADE_PLAN.md` | Prefer q8 KV; do not default to q4; FA on for quantized V; BitNet/MLX stay out | q8_0 on tight CUDA/ROCm. q4 KV is not a default. MLX and BitNet are not integrated |

Rejected from that tree: vLLM / TensorRT-LLM / TGI as the default, K8V4 (q8 K + q4 V) as a default, speculative decoding, imatrix, a prompt-cache file, OpenVINO GenAI as a serve path, and their dataclass config. Those need extra runtimes or a second model.

## 3. Baseline at `64730bbc`

The probe already listed GPUs, NPUs, TPUs, and RAM. It did not decide context, slots, or a safe layer count.

- `backend/agents/hardware.py:577-590` `_usable_gb` returned the largest dedicated VRAM figure, or a fraction of system RAM (capped at 8.5 GB under 48 GB). That number was only a catalog filter.
- `backend/agents/hardware.py:593-619` `_runtime_hint` picked the llama.cpp zip: discrete NVIDIA → `win-cuda-12.4-x64`, AMD → `win-vulkan-x64`, Windows ARM → `win-cpu-arm64`. Adreno OpenCL was already refused in the comment because allocations fail around 2 GiB.
- `backend/agents/local_context.py:11-14` and `:74-94` sized context as `min(model max, memory budget, 16384)` with an 8 GB reserve. Passing VRAM used only VRAM, so a 6 GB card minus an 8 GB reserve collapsed to the 2048 floor. `PROMETHEUS_LOCAL_NCTX` bypassed the math.
- `backend/agents/accelerators.py:121-136` (and the Vulkan/ROCm/SYCL/Metal rows) set `ngl: 99` whenever that backend was runnable. The load did not look at file size.
- `backend/agents/local_models.py:1047-1050` `_n_gpu_layers` returned `-1` when `nvidia-smi` was on PATH, else `0`.
- `backend/agents/local_models.py:1110-1122` started llama-server with the row's `ngl` and `local_context_tokens`. A CUDA row therefore asked for every layer.
- `backend/agents/local_models.py:1142-1147` the in-process fallback called `Llama(..., n_gpu_layers=_n_gpu_layers())`.
- `backend/agents/llama_cpp_bin.py:715-741` always passed `-np 1`. If the caller passed `ngl`, that value was used as-is. If not, a CUDA asset got `-ngl 99` and every other asset got `-ngl 0`, including a Vulkan binary.

So a 6 GB NVIDIA card with a CUDA build attempted a full offload of whatever file was installed. A strong Vulkan box that did not pass `ngl` left the GPU at 0 layers. Nothing returned a slot count, a headroom figure, or a reliable bit.

## 4. This machine vs the planned profiles

Probed with `detect_hardware(force=True)` twice (1.579 s, then 1.561 s). The hardware cache file was restored afterward.

| | This PC | 16 GB + 6 GB plan | 16 GB CPU plan | 64 GB + 24 GB plan |
| --- | --- | --- | --- | --- |
| OS / CPU | Windows 11 ARM64, Snapdragon X Elite X1E80100 | (hypothetical NVIDIA) | (hypothetical) | (hypothetical NVIDIA) |
| RAM | 31.57 GB → `ram_mb` 32328 | 16384 | 16384 | 65536 |
| GPU | Adreno X1-85, shared, no VRAM figure (`memory_gb_estimate` 7.89 from the old probe) | 6144 MB discrete | none | 24576 MB discrete |
| NPU | Hexagon, present. GenieX binary is not installed | n/a | n/a | n/a |
| Disk runtime | `models/llama-cpp/` contains `llama-b10964-bin-win-opencl-adreno-arm64.zip` and `current.json`. No `.gguf` under `models/` | CUDA build would be selected only after nvidia-smi | CPU build | CUDA build |
| Plan | `cpu` / `llama.cpp-cpu`, 1 slot, context 8192, headroom 8082 MB, `reference_gb` 4.9 (7B-8B Q4), `reliable` true | `cuda`, 1 slot, context 8192, headroom 4096, `reference_gb` 2.5 | `cpu`, 1 slot, context 4096, headroom 4096, `reference_gb` 2.0 | `cuda`, 2 slots, context 16384, headroom 8192, `reference_gb` 9.0, KV f16 |

This PC is not given the 6 GB GPU plan. Adreno shares RAM, and the installed zip is the OpenCL build the existing code already refuses for multi-GB GGUFs. The budget keeps `ngl` at 0 for an `opencl` / `adreno` asset even if a caller passes 99. Hexagon is not selected because GenieX is not installed; stock llama.cpp cannot run it. With about 32 GB of RAM the designed CPU model is a 7B–8B Q4 at 8192 tokens, one sequence, K cache q8_0, V cache f16, mlock off. I did not load that model.

Cached `inference_budget(allow_probe=False)` after the probe, 20 calls: min 1.081 ms, median 1.482 ms, max 97.979 ms. The max is the first call (GenieX path check and the Vulkan loader check). Later calls sit around 1–2 ms.

## 5. Changes

| Limitation | Change | Why | What was measured |
| --- | --- | --- | --- |
| No machine-level cap | `plan_inference_budget` and `inference_budget` in `hardware.py` | Tests can simulate 16 GB + 6 GB without that hardware. The live function only probes; it does not map weights | Pure planner, 40 calls in the unit test: min 11.3 µs, median 11.7 µs, max 55.3 µs. Cold probe 1.56–1.58 s |
| `ngl` 99 whenever CUDA existed | `plan_local_launch` plus `resolve_server_offload` | 6 GB cannot hold a 4.7 GB Q4 plus KV. Unknown, OpenCL, and CPU binaries stay at 0 layers | Planner result, not a GPU run: 4.7 GB file on the 6 GB plan → `ngl` 24 of an assumed 32 layers, `fit_fraction` 0.835, then a 10% haircut. 2.0 GB file → `ngl` 99 |
| Context ignored KV on a small GPU, or applied an 8 GB reserve to VRAM | Budget context is the cap. Per file, context drops down the ladder until RAM headroom still holds the file and the cache. GPU fit is separate, so a file can be partial instead of forced to 2048 and then abandoned | A 7B on 6 GB keeps 8192 tokens and a partial offload. A 16 GB CPU box gets 4096. A 24 GB GPU gets 16384 | Same planner numbers as the table in section 10 |
| One slot was hardcoded, including on a 24 GB card; a second slot was not gated | `-np` comes from the budget. Slots stay 1 at ≤ 20 GB RAM, ≤ 8 GB VRAM, on CPU, and on NPU. Two slots only when a ≥ 16 GB GPU, ≥ 48 GB RAM, and free RAM can hold another KV cache at 16384 | Two sequences duplicate KV, not the weight file. One llama-server process | 64 GB / 24 GB / 48 GB free → slots 2. Same machine with 1 GB free → slots 1, context ≤ 4096, `reference_gb` ≤ 3 |
| Failed probe looked like a normal CPU plan | `reliable: false`, slots 1, context 2048, notes carry the exception | Callers must be able to tell a real CPU box from a broken probe | Unit test |
| UI had no structured view | `runtime_status()` adds `inference_budget`, and `launch` after a load | Agent 4 can read the dict. Frontend and `main.py` were not edited | Keys covered by tests |

`llama-server` retries once without `--cache-type-*` / `--flash-attn` when stderr says the flag is unknown, and once at `ngl` 0 and at most 4096 tokens when stderr says the allocation failed. That retry was not executed here because no model was loaded. `PROMETHEUS_LOCAL_NCTX` still wins when it is an integer ≥ 512.

A GGUF header read (`read_gguf_hint`) looks at the first 8 MB for `block_count`, KV head shape, and `expert_count`. It does not map tensors. The unit test builds a  tiny header in a temp file. No installed model was opened.

## 6. Tests and output

Command, from `D:\JARVIS\backend`:

```text
python -m tests.test_harness_goal_inference
```

```text
................
----------------------------------------------------------------------
Ran 16 tests in 0.087s

OK
live_budget_s 0.014 device=cpu reliable=True
planner_us min=11.3 median=11.7 max=55.3
```

Covered: 16 GB + 6 GB (slots, context, headroom, 3B–4B design, 7B partial, 3B full offload), 16 GB CPU-only, 64 GB + 24 GB, free-RAM pressure, unverified NVIDIA, AMD Vulkan versus ROCm, Intel NPU left on CPU, Qualcomm GenieX one short sequence, probe failure, planner purity, `inference_budget()` source and a live call that does not start `llama-server` or `load_model`, GGUF header layer count plus MoE forced to CPU, and unknown/OpenCL binaries refusing GPU layers.

`python -m pytest tests/test_local_context.py -q --tb=line` (the existing context tests, including the source check that `start_server` still passes `-c`):

```text
.......                                                                  [100%]
7 passed in 0.15s
```

`backend/tests/test_perf_paths.py` was not changed. The new behavior is inference planning, not the memory-index hot path.

## 7. Rejected alternatives

- **DirectML / Windows ML.** No llama.cpp backend. Would be a new ONNX stack.
- **OpenVINO NPU and Intel SYCL as the budget's device.** Upstream llama.cpp can do both. This app's prebuild picker does not download them, `-np > 1` is unsupported on the NPU, and the default context OOMs. `accelerators.py` still has an unverified OpenVINO row; the budget will not claim it.
- **AMD Lemonade / ONNX NPU.** Different artifact (hybrid ONNX), already unverified in `accelerators.py`.
- **ROCm just because the GPU says AMD.** Selected only after rocm-smi. Otherwise Vulkan if the loader exists, else CPU.
- **Vulkan on an NVIDIA card whose driver did not answer nvidia-smi.** That would invent a GPU path.
- **Adreno OpenCL for this Snapdragon.** The installed zip is that build. Layer count is forced to 0. I did not re-run the old allocation failure in this session; the refusal is the existing product rule, now enforced on the argv as well.
- **MLX, vLLM, TensorRT-LLM, bitnet.** Different runtimes. Finetuner already treats MLX/BitNet as out of scope. vLLM is not a dependency here.
- **q4 KV or K8V4 as the default.** Smaller, and worse. q8_0 is the tight-GPU cache. Roomy GPUs stay at f16.
- **`--fit on` as the only safety.** It can still pick a context we did not account for, and older binaries may not have it. The planner sets `-c` and `-ngl`. `--fit` is not passed.
- **`--mlock`.** Pins RAM and fights the headroom rule. Weights stay mmap'd (llama.cpp default).
- **A second llama-server, or a second copy of the weights, for "slots".** Slots are `-np` on the one process.
- **Context above 32768.** The ladder stops there. Training lengths of 32k/128k are not requested.
- **New Poetry packages.** None.

## 8. Coordinator integration (not applied)

Agent 4 can import:

```python
from agents.hardware import (
    INFERENCE_BUDGET_KEYS,
    inference_budget,
    plan_inference_budget,
    plan_local_launch,
)
```

- `inference_budget()` reads this machine. `allow_probe=False` does not start a probe; a pending probe returns `reliable=false` and slots 1.
- `plan_inference_budget` is pure. `runtimes` keys are `cuda`, `rocm`, `vulkan`, `metal`, `geniex`. A missing or false key means that backend is not selected.
- `plan_local_launch(budget, model_gb=..., model_path=..., entry=...)` returns `n_ctx`, `ngl` (99 means all layers, 0 means CPU), `n_parallel`, `cache_k`, `cache_v`, `flash_attn`, `full_gpu`, `device`, `layers`, `fit_fraction`, `notes`.
- `runtime_status()` in `agents/local_models.py` now includes `inference_budget`. After a successful local load it also includes `launch`. `recommend()` / `public_status()` already return `runtime`, so whatever route already JSON-encodes that dict will carry the new fields. `main.py` and the frontend were not edited.
- Cloud clients (OpenAI, xAI, Anthropic, DeepSeek, GLM, Kimi) were not changed. No local-runtime hook was required there. `agents/models/local_client.py` already calls `generate_chat`, which loads through the new path. `npu_client.py` was left as-is; the GenieX context cap is applied in `local_models._load_geniex`.
- Do not treat `reliable: true` as "the GPU initialized." It means the probe returned RAM and the planner ran.
- `ngl` on an accelerator row in `accelerators.py` is still 99. The loader clamps it. I did not edit that file.

## 9. Remaining limits

- No tokens/sec. There is no GGUF under the data directory. The OpenCL zip was not executed.
- The KV formula is dense GQA. Sliding-window, MLA, and Mamba caches will be wrong if the header does not carry `expert_count`. A header `expert_count` only forces CPU under 24 GB; it does not schedule experts.
- Layer count is the GGUF `block_count` when that key appears in the first 8 MB. Otherwise it is a size band (32 layers for a 4.7 GB file). The 24-layer figure is that estimate, not a count read from a Qwen file.
- Vulkan "verified" means the loader is on disk. CUDA "verified" means nvidia-smi printed a discrete GPU. Neither is a successful context init.
- The 72% Metal working set is a published planning reserve, not a measurement on Apple hardware.
- An already-healthy llama-server is reused and does not rebuild argv. `launch.retry` is recorded only when `start_server` actually spawns.
- The flag retry and the OOM-to-CPU retry were not executed against a real binary in this session.
- Intel NPU, Ryzen AI NPU, Coral (8 MB SRAM), and Adreno OpenCL are detected and then not used for GGUF. GenieX is the only NPU runtime this budget will name, and only when its binary is installed.
- Two slots means two KV caches in one server. It does not mean two models, and it does not mean two users can each have a 14B at 32k.
- The 6 GB plan is a 3B–4B Q4 configuration at 8192 tokens. A 7B/8B Q4 on that box is a partial offload. That is not the same quality or the same speed as the 14B f16-KV plan on 24 GB.
- Free RAM under 3072 MB shrinks a large machine to one sequence, a small reference model, and at most 4096 tokens. Free RAM is measured on Windows via `GlobalMemoryStatusEx` and on Linux via `MemAvailable`. If that read fails, extra slots use half of (RAM − headroom) and the main plan is not marked as pressure.

## 10. `inference_budget` schema and the three profiles

Required keys: `device`, `runtime`, `max_concurrent_local_slots`, `context_tokens`, `vram_mb`, `ram_mb`, `headroom_mb`, `notes`, `reliable`.

Stable extras: `profile`, `kv_cache`, `offload`, `reference_gb`.

### 16 GB RAM, 6 GB NVIDIA, CUDA verified

```json
{
  "device": "cuda",
  "runtime": "llama.cpp-cuda",
  "max_concurrent_local_slots": 1,
  "context_tokens": 8192,
  "vram_mb": 6144,
  "ram_mb": 16384,
  "headroom_mb": 4096,
  "reliable": true,
  "profile": "constrained_discrete",
  "kv_cache": "q8_0",
  "offload": "all",
  "reference_gb": 2.5
}
```

Notes from the planner: designed size is a 3B-4B Q4; 768 MB of the 6144 MB stays with the driver; KV is q8_0 on K and V with flash attention; a heavier file keeps only the layers that fit. Launch of a 2.0 GB file: `ngl` 99, `n_ctx` 8192, one sequence. Launch of a 4.7 GB file: `ngl` 24, `full_gpu` false, `n_ctx` 8192, `cache_k`/`cache_v` `q8_0`, `flash_attn` `on`.

### 16 GB RAM, CPU only

```json
{
  "device": "cpu",
  "runtime": "llama.cpp-cpu",
  "max_concurrent_local_slots": 1,
  "context_tokens": 4096,
  "vram_mb": null,
  "ram_mb": 16384,
  "headroom_mb": 4096,
  "reliable": true,
  "profile": "cpu_only",
  "kv_cache": "q8_0",
  "offload": "none",
  "reference_gb": 2.0
}
```

`ngl` is 0. K cache q8_0, V cache left at f16. One sequence. The shorter window is the CPU responsiveness cap; the file and the cache fit in RAM with 4096 MB held back.

### 64 GB RAM, 24 GB NVIDIA, 48 GB free

```json
{
  "device": "cuda",
  "runtime": "llama.cpp-cuda",
  "max_concurrent_local_slots": 2,
  "context_tokens": 16384,
  "vram_mb": 24576,
  "ram_mb": 65536,
  "headroom_mb": 8192,
  "reliable": true,
  "profile": "high_memory_gpu",
  "kv_cache": "f16",
  "offload": "all",
  "reference_gb": 9.0
}
```

Designed size is a 14B Q4. Two sequences at 16384 fit; a single sequence at 32768 also fits and was given up so the second sequence could exist. KV stays f16. A 4.9 GB file on this plan is `ngl` 99. VRAM reserve in the notes is 2949 MB.

### Probe failure

`device` `cpu`, `runtime` `llama.cpp-cpu`, `max_concurrent_local_slots` 1, `context_tokens` 2048, `vram_mb` null, `ram_mb` null, `headroom_mb` 4096, `reliable` false. `notes` starts with "Probe failed" and includes the caller-supplied reason.

### This PC (live `inference_budget` after the probe above)

`device` `cpu`, `runtime` `llama.cpp-cpu`, slots 1, `context_tokens` 8192, `vram_mb` null, `ram_mb` 32328, `headroom_mb` 8082, `reference_gb` 4.9, `reliable` true, `offload` `none`. Notes name the Hexagon NPU (GenieX absent) and refuse the Adreno OpenCL build.
