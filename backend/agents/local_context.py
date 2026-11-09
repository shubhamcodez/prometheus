"""Per-model local context window (QA-36).

The window is min(model max, a memory budget, a default cap). The KV cache for
an 8B GQA model costs about 128 KB per token at fp16, so 16k tokens need ~2 GB on
top of the weights. Budget = memory left after the weights and an OS/app reserve.
"""
from __future__ import annotations

import os
from typing import Any

DEFAULT_CAP = 16384
FLOOR = 2048
_RESERVE_GB = 8.0

# Trained context by model family (used when a catalog row has no context_tokens).
_FAMILY_MAX = (
    ("llama31", 131072),
    ("llama-3.1", 131072),
    ("llama32", 131072),
    ("llama-3.2", 131072),
    ("qwen25", 32768),
    ("qwen2.5", 32768),
    ("qwen3", 32768),
    ("phi", 4096),
    ("smollm2", 8192),
    ("gemma", 8192),
    ("mistral", 32768),
)


def family_max_context(entry: dict[str, Any] | None) -> int | None:
    """Trained context from ``_FAMILY_MAX``. None when the row names no family.

    This is the table ``plan_local_launch`` uses. It does not apply the
    4096 fallback in ``model_max_context``.
    """
    entry = entry or {}
    key = f"{entry.get('id') or ''} {entry.get('repo_id') or ''}".lower()
    if not key.strip():
        return None
    for needle, size in _FAMILY_MAX:
        if needle in key:
            return int(size)
    return None


def model_max_context(entry: dict[str, Any] | None) -> int:
    entry = entry or {}
    try:
        val = int(entry.get("context_tokens") or 0)
    except (TypeError, ValueError):
        val = 0
    if val > 0:
        return val
    found = family_max_context(entry)
    if found:
        return found
    return 4096


def _kv_kb_per_token(entry: dict[str, Any]) -> float:
    size = float(entry.get("size_gb") or 4.0)
    if size <= 1.2:
        return 48.0
    if size <= 2.5:
        return 96.0
    return 128.0


def memory_budget_tokens(entry: dict[str, Any] | None, mem_gb: float | None) -> int:
    entry = entry or {}
    if not mem_gb or mem_gb <= 0:
        return 4096
    free_gb = mem_gb - float(entry.get("size_gb") or 4.0) - _RESERVE_GB
    if free_gb <= 0:
        return FLOOR
    tokens = int(free_gb * 0.5 * 1024 * 1024 / _kv_kb_per_token(entry))
    return max(FLOOR, tokens)


def _round_pow2(n: int) -> int:
    p = FLOOR
    while p * 2 <= n:
        p *= 2
    return p


def local_context_tokens(
    entry: dict[str, Any] | None,
    *,
    ram_gb: float | None = None,
    vram_gb: float | None = None,
    cap: int | None = None,
) -> int:
    """Context window to launch a local model with."""
    env = os.environ.get("PROMETHEUS_LOCAL_NCTX", "").strip()
    if env.isdigit() and int(env) >= 512:
        return int(env)
    if ram_gb is None and vram_gb is None:
        try:
            from agents.hardware import _system_ram_gb

            ram_gb = _system_ram_gb()
        except Exception:
            ram_gb = None
    mem = vram_gb if vram_gb else ram_gb
    n = min(model_max_context(entry), memory_budget_tokens(entry, mem), int(cap or DEFAULT_CAP))
    return _round_pow2(max(FLOOR, n))