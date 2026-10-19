"""Run independent Python work at the same time without dropping context vars."""
from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

T = TypeVar("T")
U = TypeVar("U")


def call_concurrent(*fns: Callable[[], T]) -> tuple[T, ...]:
    """Run callables together. Each gets its own copy of the current context."""
    if not fns:
        return ()
    if len(fns) == 1:
        return (fns[0](),)
    contexts = [contextvars.copy_context() for _ in fns]
    with ThreadPoolExecutor(max_workers=len(fns), thread_name_prefix="prometheus") as pool:
        futures = [pool.submit(ctx.run, fn) for ctx, fn in zip(contexts, fns)]
        return tuple(future.result() for future in futures)


def map_concurrent(fn: Callable[[T], U], items: Iterable[T], *, workers: int = 8) -> list[U]:
    """Map `fn` across items. Small inputs stay on the caller thread."""
    seq = list(items)
    if len(seq) < 8:
        return [fn(item) for item in seq]
    with ThreadPoolExecutor(max_workers=min(workers, len(seq)), thread_name_prefix="prometheus-map") as pool:
        return list(pool.map(fn, seq))
