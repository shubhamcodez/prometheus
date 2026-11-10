"""OpenAI-shaped client for the on-device Hexagon NPU model."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, Optional

from agents.local_models import _HTTP_ABORT_JOIN_SEC, _HttpAbort

CHAT_MODEL = "phi-3.5-mini-instruct-onnx-qnn"
VISION_MODEL = "phi-3.5-mini-instruct-onnx-qnn"


def chat_completion_limit_kwargs(
    provider: str,
    model: str,
    max_tokens: Optional[int] = None,
) -> dict[str, Any]:
    if max_tokens is None:
        return {}
    from memory.task_brief import clamp_local_new_tokens

    name = (provider or "").strip().lower()
    if name not in {"local", "npu"}:
        return {"max_tokens": max_tokens}
    limited = clamp_local_new_tokens(max_tokens, provider=name or "npu")
    if isinstance(limited, bool):
        return {"max_tokens": max_tokens}
    try:
        return {"max_tokens": int(limited)}
    except (TypeError, ValueError):
        return {"max_tokens": max_tokens}


def should_omit_temperature(provider: str, model: str) -> bool:
    return True


def _flatten_user_content(content: Any) -> str:
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
        return "\n".join(x for x in parts if x)
    return str(content or "")


class _ClosableRead:
    """Stand-in closed by Stop until the GenieX client is armed."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _NpuHttpAbort(_HttpAbort):
    """Close this completion's GenieX client, then wait until the read leaves.

    ``release_local_generation_for_run`` calls the lease abort before it
    drops the slot. The wait keeps that drop after the read leaves, including
    when Stop swaps in the real client mid-close. It polls until ``left`` is
    set or ``_HTTP_ABORT_JOIN_SEC`` elapses. A read that sets the flag at
    once returns without waiting out that bound. A read that never sets it
    cannot hold the slot past the bound.
    """

    def __init__(self, client: Any, left: threading.Event) -> None:
        super().__init__(client)
        self._left = left

    def __call__(self) -> None:
        self.fired = True
        seen: set[tuple[int, int]] = set()
        deadline = time.monotonic() + _HTTP_ABORT_JOIN_SEC
        while True:
            self._close_current(seen)
            if self._left.is_set():
                self._close_current(seen)
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self._left.wait(min(0.02, remaining))

    def _close_current(self, seen: set[tuple[int, int]]) -> None:
        stream = self.stream
        client = self.client
        key = (
            id(stream) if stream is not None else 0,
            id(client) if client is not None else 0,
        )
        if key in seen:
            return
        seen.add(key)
        _HttpAbort.__call__(self)


class _Completions:
    def create(self, model: str = CHAT_MODEL, messages: Optional[list] = None, stream: bool = False, **kwargs: Any):
        raw = kwargs.get("max_tokens", None)
        if raw is None:
            raw = kwargs.get("max_completion_tokens", None)
        if raw is None:
            raw = 256
        from memory.task_brief import clamp_local_new_tokens

        limited = clamp_local_new_tokens(raw, provider="npu")
        try:
            requested = int(limited)
        except (TypeError, ValueError):
            requested = 256
        norm: list[dict[str, str]] = []
        for message in messages or []:
            role = (message.get("role") or "user") if isinstance(message, dict) else "user"
            content = message.get("content") if isinstance(message, dict) else str(message)
            norm.append({"role": role, "content": _flatten_user_content(content)})
        # One local generation lease for this completion, released on the way out.
        # Stop closes the GenieX read through the lease abort and does not
        # return the slot until that read has left, or the join bound expires.
        from agents.local_models import (
            _ACTIVE_LEASE,
            _LocalGenerationSlot,
            _bind_http_abort,
            _generation_cancelled,
            _unbind_http_abort,
        )

        text = ""
        with _LocalGenerationSlot() as slot:
            if slot.held:
                from agents.geniex_bin import completion_or_none

                left = threading.Event()
                abort = _NpuHttpAbort(_ClosableRead(), left)
                lease = _ACTIVE_LEASE.get()
                if lease is not None:
                    lease.read_abort = abort
                try:
                    if not _bind_http_abort(abort):
                        left.set()
                        abort()
                    else:
                        try:
                            text = completion_or_none(norm, max_tokens=requested)
                            stopped = abort.fired or _generation_cancelled()
                            if text is None and not stopped:
                                from agents.npu_runtime import generate

                                text = generate(norm, max_new_tokens=min(requested, 512))
                            elif text is None:
                                text = ""
                        except Exception:
                            if abort.fired or _generation_cancelled():
                                text = ""
                            else:
                                raise
                        finally:
                            left.set()
                            _unbind_http_abort(abort)
                finally:
                    if lease is not None and getattr(lease, "read_abort", None) is abort:
                        lease.read_abort = None
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=text), delta=SimpleNamespace(content=text))]
        )


class _Chat:
    def __init__(self) -> None:
        self.completions = _Completions()


class _NpuClient:
    def __init__(self) -> None:
        self.chat = _Chat()


def _client(_api_key: str) -> _NpuClient:
    return _NpuClient()
