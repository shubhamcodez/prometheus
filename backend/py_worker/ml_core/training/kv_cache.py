"""Keep static KV caches and incoming K/V in one dtype.

Unsloth allocates LFM's static cache in bfloat16. On Windows, 4-bit projections
can emit float32 keys, and ``index_copy_`` then raises. Casting onto the cache
dtype lets generate stay on the fused path.
"""

from __future__ import annotations

_INSTALLED = False


def align_kv_pair(cache_dtype, key_states, value_states):
    if getattr(key_states, "dtype", None) != cache_dtype:
        key_states = key_states.to(dtype=cache_dtype)
    if getattr(value_states, "dtype", None) != cache_dtype:
        value_states = value_states.to(dtype=cache_dtype)
    return key_states, value_states


def _wrap(original):
    def update(self, key_states, value_states, *args, **kwargs):
        if getattr(self, "is_initialized", False) and getattr(self, "keys", None) is not None:
            key_states, value_states = align_kv_pair(self.keys.dtype, key_states, value_states)
        elif getattr(value_states, "dtype", None) != getattr(key_states, "dtype", None):
            value_states = value_states.to(dtype=key_states.dtype)
        return original(self, key_states, value_states, *args, **kwargs)

    return update


def install_kv_dtype_guard() -> None:
    """Patch static cache updates once per process."""
    global _INSTALLED
    if _INSTALLED:
        return
    from transformers.cache_utils import StaticLayer, StaticSlidingWindowLayer

    StaticLayer.update = _wrap(StaticLayer.update)
    StaticSlidingWindowLayer.update = _wrap(StaticSlidingWindowLayer.update)
    _INSTALLED = True
