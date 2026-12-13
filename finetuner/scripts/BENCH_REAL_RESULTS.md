# Real inference bench results (measured only)

Generated: 2026-11-06T10:42:02.685567+00:00

## Hardware

- CPU: Snapdragon(R) X Elite - X1E80100 - Qualcomm(R) Oryon(TM) CPU
- Arch: ARM64
- RAM: 31.57 GB
- GPU: Qualcomm(R) Adreno(TM) X1-85 GPU
- nvidia-smi: False
- Engine: llama.cpp b11064 win-cpu-arm64 (`C:\Users\007sh\.finetuner\bench\llama-b11064-cpu-arm64`)
- Model: `C:\Users\007sh\.finetuner\bench\models\qwen2.5-0.5b-instruct-q4_k_m.gguf` (Qwen2.5-0.5B-Instruct Q4_K_M)
- Threads: 8, ngl: 0, ctx: 2048, prompt=128, gen=128, reps=3

## Results

| experiment | config | tok/s (mean / p50 / p95) | latency / TTFT | memory | notes |
|---|---|---|---|---|---|
| llama-bench | baseline_f16kv_fa-auto | 74.126 / 73.957 / 100.172 | wall 13.066s | n/a (bench process) | tg |
| llama-bench | kv_fp16 | 108.931 / 114.59 / 121.86 | wall 5.682s | n/a (bench process) | tg |
| llama-bench | kv_q8_0 | 39.263 / 38.873 / 42.032 | wall 12.186s | n/a (bench process) | tg |
| llama-bench | kv_k8v4 | 8.813 / 5.929 / 14.707 | wall 56.172s | n/a (bench process) | tg |
| llama-bench | fa_on | 43.026 / 20.326 / 91.316 | wall 22.174s | n/a (bench process) | tg |
| llama-bench | fa_off | 84.278 / 82.482 / 97.937 | wall 6.885s | n/a (bench process) | tg |
| llama-bench | moe_ncmoe0 | 19.052 / 9.35 / 40.657 | wall 37.868s | n/a (bench process) | tg |
| llama-bench | moe_ncmoe4 | 59.681 / 58.574 / 63.218 | wall 6.492s | n/a (bench process) | tg |
| llama-bench | moe_ncmoe_all | 61.498 / 65.327 / 65.598 | wall 6.604s | n/a (bench process) | tg |
| server | baseline_server | 53.814 / 54.673 / 64.255 | TTFT 34.556 ms; total 1258.551 ms | RSS 687.9 MiB | streamed /v1/chat/completions |
| server | spec_off | 53.871 / 52.604 / 62.442 | TTFT 24.729 ms; total 1230.034 ms | RSS 688.0 MiB | streamed /v1/chat/completions |
| server | spec_ngram_simple | 46.882 / 47.229 / 47.686 | TTFT 38.299 ms; total 1403.878 ms | RSS 688.3 MiB | streamed /v1/chat/completions |
| server | spec_ngram_mod | 69.499 / 76.849 / 102.467 | TTFT 43.48 ms; total 1260.344 ms | RSS 738.7 MiB | streamed /v1/chat/completions |
| server | spec_mtp | FAILED | - | - | model has no MTP layers (draft-mtp rejected at load) |
| prefix-cache | off | 104.213 / 105.204 / 111.022 | TTFT mean 1369.674 ms (cold 1284.671 / warm mean 1412.175) | RSS 721.1 MiB | warm/cold TTFT speedup 0.91x |
| prefix-cache | on | 59.775 / 58.7 / 63.11 | TTFT mean 482.66 ms (cold 1400.993 / warm mean 23.493) | RSS 720.7 MiB | warm/cold TTFT speedup 59.633x |
| kv-rss | kv_rss_fp16 | 49.604 (1 streamed run) | TTFT 2923.682 ms; total 5504.096 ms | RSS load 684.6 / after_gen 721.1 MiB | process WorkingSet64; no nvidia-smi on Adreno |
| kv-rss | kv_rss_q8_0 | 6.626 (1 streamed run) | TTFT 4241.811 ms; total 23558.292 ms | RSS load 669.3 / after_gen 708.0 MiB | process WorkingSet64; no nvidia-smi on Adreno |
| kv-rss | kv_rss_k8v4 | 17.45 (1 streamed run) | TTFT 14041.09 ms; total 21376.535 ms | RSS load 666.1 / after_gen 705.2 MiB | process WorkingSet64; no nvidia-smi on Adreno |

## Skipped / blocked

- **cloud draft-then-verify / API speculative**: Skipped by request (requires OpenAI/Anthropic/xAI API keys).
- **MTP speculative (draft-mtp)**: Attempted --spec-type draft-mtp on Qwen2.5-0.5B-Instruct Q4_K_M; llama-server error: model doesn't contain MTP layers. No small MTP GGUF available for ARM64 CPU-only run.

## Exact commands

See `command` fields in `scripts/bench_real_results.json`.

