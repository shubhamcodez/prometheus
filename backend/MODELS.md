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

## Local

A downloaded GGUF uses `agents/local_models.py` and `agents/llama_cpp_bin.py`. Settings keeps one hardware-based suggestion and lists the rest of the catalog by size (smaller / mid-size / larger), with download, cancel, and delete. One `llama-server` process, context 4096, no `--parallel` flag yet. See `agents/hardware.py` for the RAM and GPU probe.

Host **shell** stays off in a packaged install unless `PROMETHEUS_ENABLE_SHELL=1`. **Finance** uses yfinance. The coding sandbox also allows matplotlib, numpy, pandas, and yfinance. Market data is informational, not financial advice.
