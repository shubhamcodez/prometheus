"""Models / API clients (OpenAI, xAI, Claude, DeepSeek, GLM, Kimi, local)."""
from . import anthropic_client
from . import local_client
from . import npu_client
from . import openai_client
from . import xai_client
from .openai_compat import CLIENTS as _COMPAT_CLIENTS

_ALIASES = {
    "claude": "anthropic",
    "zai": "glm",
    "z.ai": "glm",
    "moonshot": "kimi",
}


def get_llm_client(provider: str):
    """Return the client for a cloud provider, 'local', or 'npu'."""
    p = _ALIASES.get((provider or "").strip().lower(), (provider or "").strip().lower())
    if p == "xai":
        return xai_client
    if p == "anthropic":
        return anthropic_client
    if p in _COMPAT_CLIENTS:
        return _COMPAT_CLIENTS[p]
    if p == "npu":
        return npu_client
    if p == "local":
        return local_client
    return openai_client


# Re-export for code that imports by name
from .openai_client import (
    chat,
    chat_stream,
    chat_completion_limit_kwargs,
    classify_task,
    should_omit_temperature,
    vision_desktop_action,
)

__all__ = [
    "chat",
    "chat_stream",
    "chat_completion_limit_kwargs",
    "classify_task",
    "should_omit_temperature",
    "vision_desktop_action",
    "get_llm_client",
    "openai_client",
    "xai_client",
    "anthropic_client",
    "local_client",
    "npu_client",
]
