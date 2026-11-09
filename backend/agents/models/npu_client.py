"""OpenAI-shaped client for the on-device Hexagon NPU model."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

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
        from agents.local_models import _LocalGenerationSlot

        with _LocalGenerationSlot() as slot:
            if slot.held:
                from agents.geniex_bin import completion_or_none

                text = completion_or_none(norm, max_tokens=requested)
                if text is None:
                    from agents.npu_runtime import generate

                    text = generate(norm, max_new_tokens=min(requested, 512))
            else:
                text = ""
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
