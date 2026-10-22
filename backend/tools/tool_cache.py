"""In-memory exact-match cache for idempotent tool reads.

AgentSysBench (arXiv:2608.15127, section 8.4) measured a 10-minute exact query
cache that removed 35.2% of redundant search calls and 11.65% of redundant
fetches. Entries stay in this process, expire, and are capped. Failures are
not stored, and nothing is written to disk: a query can contain personal text.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Optional


def _detach(value: Any) -> Any:
    """A caller can edit a cached dict or list without changing the stored entry."""
    if isinstance(value, dict):
        out = dict(value)
        for key, item in out.items():
            if isinstance(item, dict):
                out[key] = dict(item)
            elif isinstance(item, list):
                out[key] = list(item)
        return out
    if isinstance(value, list):
        return list(value)
    return value


class TtlCache:
    def __init__(self, *, ttl_sec: float, max_entries: int) -> None:
        self.ttl_sec = float(ttl_sec)
        self.max_entries = max(1, int(max_entries))
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Any:
        now = time.monotonic()
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                return None
            stored, value = hit
            if now - stored >= self.ttl_sec:
                self._data.pop(key, None)
                return None
            self._data.move_to_end(key)
            return _detach(value)

    def put(self, key: str, value: Any) -> None:
        now = time.monotonic()
        with self._lock:
            self._data[key] = (now, _detach(value))
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


def cache_key(*parts: Optional[str]) -> str:
    """Exact key after whitespace collapse and case folding.

    Distinct queries stay distinct. Only spacing and case are folded, which
    is still exact match, not a semantic cache.
    """
    cleaned: list[str] = []
    for part in parts:
        cleaned.append(" ".join((part or "").split()).casefold())
    return "\n".join(cleaned)
