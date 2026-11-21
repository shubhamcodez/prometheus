"""Run coroutines from sync tests even when a plugin left an asyncio loop running.

Windows CI (anyio/langsmith pytest plugins + Playwright) can leave
``asyncio.get_running_loop()`` succeeding inside sync ``unittest`` methods.
``asyncio.run`` and Playwright's Sync API then fail. Running the work on a
fresh thread avoids both failures without nesting event loops.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
from typing import Any, Coroutine, TypeVar

T = TypeVar("T")

# Keep the real stdlib entry before conftest may monkeypatch ``asyncio.run``.
_REAL_ASYNCIO_RUN = asyncio.run


def run(coro: Coroutine[Any, Any, T]) -> T:
    """Like ``asyncio.run``, but safe when the current thread already has a loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _REAL_ASYNCIO_RUN(coro)

    def _in_thread() -> T:
        return _REAL_ASYNCIO_RUN(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_in_thread).result()


def call_sync(fn, *args, **kwargs):
    """Run a sync callable on a thread with no running loop (Playwright Sync API)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return fn(*args, **kwargs)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args, **kwargs).result()
