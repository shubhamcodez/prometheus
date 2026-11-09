"""Per-provider thinking effort and fast-tier options, from the provider API docs.

OpenAI GPT-5.4 (Chat Completions): reasoning_effort is none, low, medium, high, or
xhigh. Fast mode is service_tier="fast" (same as the former priority tier).
https://developers.openai.com/api/docs/models/gpt-5.4
https://developers.openai.com/api/docs/guides/fast-mode

xAI Grok 4.7: reasoning_effort is low, medium, high (default), or xhigh. Reasoning
cannot be turned off. Grok 4.7 Fast is not on the public API.
https://docs.x.ai/developers/model-capabilities/text/reasoning
https://docs.x.ai/developers/grok-4-7

Anthropic Claude Opus 5.5: output_config.effort is low, medium (default), high,
xhigh, or max. Adaptive thinking stays on. There is no fast tier.
https://platform.claude.com/docs/en/build-with-claude/effort

DeepSeek Flash: reasoning_effort is none (thinking off), low, high (default), or max.
https://api-docs.deepseek.com/api/create-chat-completion

GLM-5.3: reasoning_effort is low, high, or max (default). Thinking stays on.
https://docs.z.ai/guides/llm/glm-5.3

Kimi K3.1 Pro: reasoning_effort is low, high, or max (default). Temperature is fixed.
https://platform.kimi.ai/docs/api/models-overview

Local GGUF via llama-server has no reasoning-effort or fast tier.
"""
from __future__ import annotations

from typing import Any

# Order is the picker order. `default` is the provider's documented default.
# context_tokens is the window this app can actually send.
# gpt-5.4: 1,050,000 (https://developers.openai.com/api/docs/models/gpt-5.4).
# grok-4.7: 500,000 (https://docs.x.ai/developers/grok-4-7).
# claude-opus-5-5: 1,000,000 (https://platform.claude.com/docs/en/models/opus-5-5/overview).
# deepseek-flash: 1,048,576 (https://api-docs.deepseek.com/api/list-models/).
# glm-5.3: 1,000,000 (https://docs.z.ai/guides/llm/glm-5.3).
# kimi-k3.1-pro: 1,048,576 (https://platform.kimi.ai/docs/pricing/chat).
# Local GGUF and GenieX are started at 4,096 (`llama_cpp_bin.start_server`, `geniex_bin`).
_PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "model": "gpt-5.4",
        "context_tokens": 1_050_000,
        "efforts": ("none", "low", "medium", "high", "xhigh"),
        "default": "none",
        "fast": True,
        "fast_note": "Uses the API fast service tier (higher token price, lower latency).",
        "note": "",
    },
    "xai": {
        "model": "grok-4.7",
        "context_tokens": 500_000,
        "efforts": ("low", "medium", "high", "xhigh"),
        "default": "high",
        "fast": False,
        "fast_note": "Grok 4.7 Fast is not on the public xAI API.",
        "note": "Reasoning cannot be turned off.",
    },
    "anthropic": {
        "model": "claude-opus-5-5",
        "context_tokens": 1_000_000,
        "efforts": ("low", "medium", "high", "xhigh", "max"),
        "default": "medium",
        "fast": False,
        "fast_note": "Claude has no fast service tier. Effort is the speed and cost control.",
        "note": "Thinking stays on. Effort is the only control.",
    },
    "deepseek": {
        "model": "deepseek-flash",
        "context_tokens": 1_048_576,
        "efforts": ("none", "low", "high", "max"),
        "default": "high",
        "fast": False,
        "fast_note": "",
        "note": "None turns thinking off.",
    },
    "glm": {
        "model": "glm-5.3",
        "context_tokens": 1_000_000,
        "efforts": ("low", "high", "max"),
        "default": "max",
        "fast": False,
        "fast_note": "",
        "note": "Thinking stays on.",
    },
    "kimi": {
        "model": "kimi-k3.1-pro",
        "context_tokens": 1_048_576,
        "efforts": ("low", "high", "max"),
        "default": "max",
        "fast": False,
        "fast_note": "",
        "note": "Thinking stays on. Temperature is fixed by the API.",
    },
    "local": {
        "model": "local",
        "context_tokens": 16384,  # QA-36: default local window on a 32 GB PC; see agents/local_context.py
        "efforts": (),
        "default": "",
        "fast": False,
        "fast_note": "",
        "note": "Local models have no thinking-effort or fast tier.",
    },
}

EFFORT_LABELS = {
    "none": "None",
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "Extra high",
    "max": "Max",
}


_ALIASES = {
    "claude": "anthropic",
    "zai": "glm",
    "z.ai": "glm",
    "moonshot": "kimi",
}


def _provider_key(provider: str) -> str:
    key = (provider or "").strip().lower()
    return _ALIASES.get(key, key)


def capability(provider: str) -> dict[str, Any]:
    key = _provider_key(provider)
    spec = _PROVIDERS.get(key) or _PROVIDERS["local"]
    return {
        "provider": key if key in _PROVIDERS else "local",
        "model": spec["model"],
        "efforts": [
            {"id": effort, "label": EFFORT_LABELS.get(effort, effort)}
            for effort in spec["efforts"]
        ],
        "default": spec["default"],
        "fast": bool(spec["fast"]),
        "fast_note": spec["fast_note"],
        "note": spec["note"],
        "context_tokens": _context_for(key, spec),
    }


def capabilities() -> dict[str, Any]:
    return {name: capability(name) for name in _PROVIDERS}


def normalize_effort(provider: str, effort: str | None) -> str:
    """Return a supported effort, or the provider default when the value is unknown."""
    spec = _PROVIDERS.get(_provider_key(provider)) or _PROVIDERS["local"]
    allowed = spec["efforts"]
    if not allowed:
        return ""
    value = (effort or "").strip().lower()
    if value in allowed:
        return value
    return str(spec["default"] or "")


def generation_kwargs(provider: str, *, effort: str | None, fast: bool) -> dict[str, Any]:
    """Provider request fields for thinking effort. Empty for local models."""
    key = _provider_key(provider)
    spec = _PROVIDERS.get(key)
    if not spec or not spec["efforts"]:
        return {}
    chosen = normalize_effort(key, effort)
    out: dict[str, Any] = {}
    if key == "anthropic":
        if chosen:
            out["output_config"] = {"effort": chosen}
        return out
    if key == "glm":
        if chosen:
            out["reasoning_effort"] = chosen
        out["extra_body"] = {"thinking": {"type": "enabled"}}
        return out
    if chosen:
        out["reasoning_effort"] = chosen
    if spec["fast"] and fast:
        out["service_tier"] = "fast"
    return out


def _context_for(name: str, spec: dict[str, Any]) -> int:
    """The local window is per model and RAM (QA-36), then the machine plan.

    Cloud providers return the documented window. A reliable local plan caps
    the advertised window at ``context_tokens``. A missing or unreliable plan
    leaves the local number alone, including the 16384 default.
    """
    base = int(spec.get("context_tokens") or 0)
    if name != "local":
        return base
    window = base
    try:
        from agents import geniex_bin, llama_cpp_bin  # noqa: F401
        from agents.local_context import local_context_tokens
        from agents.local_models import catalog_entry, loaded_model_id

        live = int(getattr(geniex_bin, "_NCTX", 0) or 0)
        if live:
            window = live
        else:
            mid = loaded_model_id()
            entry = catalog_entry(mid) if mid else None
            if entry:
                window = local_context_tokens(entry)
    except Exception:
        window = base
    try:
        from agents.local_models import advertised_local_context

        return advertised_local_context(window)
    except Exception:
        return window
