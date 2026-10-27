"""Per-provider thinking effort and fast-tier options, from the provider API docs.

OpenAI GPT-5.4 (Chat Completions): reasoning_effort is none, low, medium, high, or
xhigh. Fast mode is service_tier="fast" (same as the former priority tier).
https://developers.openai.com/api/docs/models/gpt-5.4
https://developers.openai.com/api/docs/guides/fast-mode

xAI Grok 4.7: reasoning_effort is low, medium, high (default), or xhigh. Reasoning
cannot be turned off. Grok 4.7 Fast is not on the public API.
https://docs.x.ai/developers/model-capabilities/text/reasoning
https://docs.x.ai/developers/grok-4-7

Local GGUF via llama-server has no reasoning-effort or fast tier.
"""
from __future__ import annotations

from typing import Any

# Order is the picker order. `default` is the provider's documented default.
_PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "model": "gpt-5.4",
        "efforts": ("none", "low", "medium", "high", "xhigh"),
        "default": "none",
        "fast": True,
        "fast_note": "Uses the API fast service tier (higher token price, lower latency).",
        "note": "",
    },
    "xai": {
        "model": "grok-4.7",
        "efforts": ("low", "medium", "high", "xhigh"),
        "default": "high",
        "fast": False,
        "fast_note": "Grok 4.7 Fast is not on the public xAI API.",
        "note": "Reasoning cannot be turned off.",
    },
    "local": {
        "model": "local",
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
}


def capability(provider: str) -> dict[str, Any]:
    key = (provider or "").strip().lower()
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
    }


def capabilities() -> dict[str, Any]:
    return {name: capability(name) for name in _PROVIDERS}


def normalize_effort(provider: str, effort: str | None) -> str:
    """Return a supported effort, or the provider default when the value is unknown."""
    spec = _PROVIDERS.get((provider or "").strip().lower()) or _PROVIDERS["local"]
    allowed = spec["efforts"]
    if not allowed:
        return ""
    value = (effort or "").strip().lower()
    if value in allowed:
        return value
    return str(spec["default"] or "")


def generation_kwargs(provider: str, *, effort: str | None, fast: bool) -> dict[str, Any]:
    """Chat Completions fields for this provider. Empty for local models."""
    spec = _PROVIDERS.get((provider or "").strip().lower())
    if not spec or not spec["efforts"]:
        return {}
    chosen = normalize_effort(provider, effort)
    out: dict[str, Any] = {}
    if chosen:
        out["reasoning_effort"] = chosen
    if spec["fast"] and fast:
        out["service_tier"] = "fast"
    return out
