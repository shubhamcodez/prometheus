"""Model-specific pricing and usage accounting (F18).

Separates:
- reasoning *effort* (provider generation knobs — see effort.py)
- spend *caps* (token budgets — see config.get_spend_limits)
- *usage* (tokens charged to a run)
- *pricing* (USD from usage × model rates)

Rates are approximate list prices used for local estimates when the provider
does not return a cost field. Provider token counts are preferred over
character estimates when available.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

# USD per million tokens. Keys are provider → model-id (or "*" default).
# Local inference is free at the API boundary (electricity not billed here).
_RATES: dict[str, dict[str, tuple[float, float]]] = {
    "openai": {
        "gpt-5.4": (2.5, 15.0),
        "gpt-5.4-mini": (0.4, 1.6),
        "*": (2.5, 15.0),
    },
    "xai": {
        "grok-4.7": (3.0, 15.0),
        "*": (3.0, 15.0),
    },
    "anthropic": {
        "claude-opus-5-5": (5.0, 25.0),
        "claude-haiku-5-5": (1.0, 5.0),
        "*": (5.0, 25.0),
    },
    "deepseek": {
        "deepseek-flash": (0.14, 0.28),
        "*": (0.14, 0.28),
    },
    "glm": {
        "glm-5.3": (0.6, 2.2),
        "*": (0.6, 2.2),
    },
    "kimi": {
        "kimi-k3.1-pro": (0.6, 2.5),
        "*": (0.6, 2.5),
    },
    "local": {
        "*": (0.0, 0.0),
    },
}

# Legacy flat rates kept only for unlabeled rows that predate F18.
_LEGACY_IN = 0.5
_LEGACY_OUT = 1.5


def rates_for(provider: str | None, model_id: str | None = None) -> dict[str, float]:
    """Return usd_per_million_in/out for a provider/model pair."""
    key = (provider or "").strip().lower() or "openai"
    mid = (model_id or "").strip()
    table = _RATES.get(key) or {"*": (_LEGACY_IN, _LEGACY_OUT)}
    pair = table.get(mid) or table.get("*") or (_LEGACY_IN, _LEGACY_OUT)
    return {
        "usd_per_million_in": float(pair[0]),
        "usd_per_million_out": float(pair[1]),
        "provider": key,
        "model_id": mid,
    }


def estimate_usd(
    tokens_in: int,
    tokens_out: int,
    *,
    provider: str | None = None,
    model_id: str | None = None,
    cached_tokens: int = 0,
    cached_discount: float = 0.5,
) -> dict[str, Any]:
    """Price a token pair. Cached input tokens get ``cached_discount`` of the input rate."""
    rates = rates_for(provider, model_id)
    tin = max(0, int(tokens_in or 0))
    tout = max(0, int(tokens_out or 0))
    cached = max(0, min(tin, int(cached_tokens or 0)))
    full_in = tin - cached
    discount = max(0.0, min(1.0, float(cached_discount)))
    usd = (
        full_in * rates["usd_per_million_in"]
        + cached * rates["usd_per_million_in"] * discount
        + tout * rates["usd_per_million_out"]
    ) / 1_000_000
    return {
        "tokens_in": tin,
        "tokens_out": tout,
        "cached_tokens": cached,
        "usd": round(usd, 6),
        "cost_basis": "estimated",
        **rates,
    }


def extract_provider_usage(payload: Any) -> Optional[dict[str, Any]]:
    """Pull prompt/completion token counts from a provider response when present.

    Supports OpenAI-style ``usage`` objects and Anthropic-style
    ``usage.input_tokens`` / ``usage.output_tokens``. Returns None when the
    payload has no usable counts (caller should fall back to estimates).
    """
    if payload is None:
        return None
    usage = None
    if isinstance(payload, Mapping):
        usage = payload.get("usage")
    else:
        usage = getattr(payload, "usage", None)
    if usage is None:
        return None
    if not isinstance(usage, Mapping):
        # SDK objects expose attributes.
        raw = {
            "prompt_tokens": getattr(usage, "prompt_tokens", None),
            "completion_tokens": getattr(usage, "completion_tokens", None),
            "total_tokens": getattr(usage, "total_tokens", None),
            "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None),
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", None),
            "prompt_tokens_details": getattr(usage, "prompt_tokens_details", None),
        }
        usage = {k: v for k, v in raw.items() if v is not None}
    if not isinstance(usage, Mapping):
        return None

    tin = usage.get("prompt_tokens")
    if tin is None:
        tin = usage.get("input_tokens")
    tout = usage.get("completion_tokens")
    if tout is None:
        tout = usage.get("output_tokens")
    if tin is None and tout is None:
        return None
    cached = usage.get("cache_read_input_tokens")
    if cached is None:
        details = usage.get("prompt_tokens_details")
        if isinstance(details, Mapping):
            cached = details.get("cached_tokens")
        elif details is not None:
            cached = getattr(details, "cached_tokens", None)
    return {
        "tokens_in": max(0, int(tin or 0)),
        "tokens_out": max(0, int(tout or 0)),
        "cached_tokens": max(0, int(cached or 0)),
        "source": "provider",
    }


def price_usage(
    tokens_in: int,
    tokens_out: int,
    *,
    provider: str | None = None,
    model_id: str | None = None,
    source: str = "estimated",
    cached_tokens: int = 0,
) -> dict[str, Any]:
    """Build a billing row. ``source`` is ``provider`` or ``estimated``."""
    priced = estimate_usd(
        tokens_in,
        tokens_out,
        provider=provider,
        model_id=model_id,
        cached_tokens=cached_tokens,
    )
    basis = "actual" if source == "provider" else "estimated"
    priced["cost_basis"] = basis
    priced["usage_source"] = "provider" if source == "provider" else "estimated"
    return priced
