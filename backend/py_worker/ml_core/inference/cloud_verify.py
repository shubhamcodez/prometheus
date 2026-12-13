"""Draft-then-verify using a local draft and a large cloud target model.

Closed OpenAI/Anthropic/xAI APIs cannot score arbitrary client-proposed draft tokens,
so this path drafts locally then asks the cloud model to accept or rewrite the draft.
It is not distribution-preserving speculative decoding; it keeps an OpenAI-compatible
local serve surface when VRAM cannot host draft+target together.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from py_worker.ml_core.inference.http_server import CallbackBackend, GenerationBackend
from py_worker.ml_core.inference.specs import SpeculativeCloudProvider


_PROVIDER_ENDPOINTS = {
    SpeculativeCloudProvider.OPENAI.value: (
        "https://api.openai.com/v1/chat/completions",
        "OPENAI_API_KEY",
    ),
    SpeculativeCloudProvider.ANTHROPIC.value: (
        "https://api.anthropic.com/v1/messages",
        "ANTHROPIC_API_KEY",
    ),
    SpeculativeCloudProvider.XAI.value: (
        "https://api.x.ai/v1/chat/completions",
        "XAI_API_KEY",
    ),
}

_VERIFY_SYSTEM = (
    "You are verifying a draft answer from a smaller local model. "
    "If the draft is correct and complete, repeat it verbatim. "
    "Otherwise rewrite a corrected final answer. "
    "Return only the final answer text."
)

DEFAULT_CLOUD_MODELS = {
    SpeculativeCloudProvider.OPENAI.value: "gpt-4.1-mini",
    SpeculativeCloudProvider.ANTHROPIC.value: "claude-sonnet-4-20250514",
    SpeculativeCloudProvider.XAI.value: "grok-2-latest",
}


def default_cloud_model(provider: str) -> str:
    return DEFAULT_CLOUD_MODELS.get(provider, "")


@dataclass(frozen=True)
class CloudCredentials:
    provider: str
    api_key: str
    model: str


def resolve_cloud_api_key(
    provider: str,
    *,
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
) -> str:
    """Prefer in-memory project keys, then process env (never config.json)."""
    memory = {
        SpeculativeCloudProvider.OPENAI.value: openai_api_key,
        SpeculativeCloudProvider.ANTHROPIC.value: anthropic_api_key,
        SpeculativeCloudProvider.XAI.value: xai_api_key,
    }
    if provider in memory and memory[provider]:
        return memory[provider]
    env_name = _PROVIDER_ENDPOINTS.get(provider, ("", ""))[1]
    return os.environ.get(env_name, "") if env_name else ""


def build_credentials(
    provider: str,
    model: str,
    *,
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
) -> CloudCredentials:
    SpeculativeCloudProvider(provider)  # validate
    key = resolve_cloud_api_key(
        provider,
        openai_api_key=openai_api_key,
        anthropic_api_key=anthropic_api_key,
        xai_api_key=xai_api_key,
    )
    if not key:
        env_name = _PROVIDER_ENDPOINTS[provider][1]
        raise RuntimeError(
            f"No API key for {provider}. Set {env_name} or enter the key in Settings."
        )
    if not model:
        raise RuntimeError("cloud_verify requires speculative_cloud_model")
    return CloudCredentials(provider, key, model)


DEFAULT_CLOUD_TIMEOUT_S = 120.0


def _post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    opener: Callable[..., Any] | None = None,
    timeout_s: float = DEFAULT_CLOUD_TIMEOUT_S,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=timeout_s) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        raise RuntimeError(f"Cloud verify HTTP {exc.code}: {detail}") from exc
    except TimeoutError as exc:
        raise RuntimeError(
            f"Cloud verify timed out after {timeout_s:.0f}s contacting {url}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Cloud verify request failed: {exc}") from exc
    parsed = json.loads(body)
    if not isinstance(parsed, dict):
        raise RuntimeError("Cloud verify returned a non-object JSON payload")
    return parsed


def _openai_compatible_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        raise RuntimeError("Cloud verify returned no choices")
    message = choices[0].get("message") if isinstance(choices[0].get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            str(part.get("text") or "") if isinstance(part, dict) else str(part) for part in content
        )
    text = str(content or "").strip()
    if not text:
        raise RuntimeError("Cloud verify returned an empty reply")
    return text


def _anthropic_content(payload: dict[str, Any]) -> str:
    blocks = payload.get("content") or []
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    text = "".join(parts).strip()
    if not text:
        raise RuntimeError("Cloud verify returned an empty Anthropic reply")
    return text


def cloud_verify_rewrite(
    user_prompt: str,
    draft: str,
    credentials: CloudCredentials,
    *,
    max_tokens: int = 512,
    opener: Callable[..., Any] | None = None,
    timeout_s: float = DEFAULT_CLOUD_TIMEOUT_S,
) -> str:
    """Ask the cloud target to accept or rewrite the local draft."""
    url, _ = _PROVIDER_ENDPOINTS[credentials.provider]
    draft_text = (draft or "").strip()
    if not draft_text:
        # Empty local draft: still ask the cloud model for a full answer.
        draft_text = "(local draft was empty)"
    verify_user = (
        f"Original request:\n{user_prompt}\n\n"
        f"Local draft:\n{draft_text}\n\n"
        "Final answer:"
    )
    if credentials.provider == SpeculativeCloudProvider.ANTHROPIC.value:
        payload = {
            "model": credentials.model,
            "max_tokens": max(1, min(max_tokens, 4096)),
            "system": _VERIFY_SYSTEM,
            "messages": [{"role": "user", "content": verify_user}],
        }
        headers = {
            "content-type": "application/json",
            "x-api-key": credentials.api_key,
            "anthropic-version": "2023-06-01",
        }
        return _anthropic_content(
            _post_json(url, headers, payload, opener=opener, timeout_s=timeout_s)
        )

    payload = {
        "model": credentials.model,
        "max_tokens": max(1, min(max_tokens, 4096)),
        "messages": [
            {"role": "system", "content": _VERIFY_SYSTEM},
            {"role": "user", "content": verify_user},
        ],
    }
    headers = {
        "content-type": "application/json",
        "authorization": f"Bearer {credentials.api_key}",
    }
    return _openai_compatible_content(
        _post_json(url, headers, payload, opener=opener, timeout_s=timeout_s)
    )


def wrap_draft_backend(
    draft_backend: GenerationBackend,
    credentials: CloudCredentials,
    *,
    opener: Callable[..., Any] | None = None,
    timeout_s: float = DEFAULT_CLOUD_TIMEOUT_S,
) -> GenerationBackend:
    """Compose local draft generation with cloud verify/rewrite."""

    def generate(prompt: str, max_tokens: int) -> str:
        draft = draft_backend.generate(prompt, max_tokens)
        return cloud_verify_rewrite(
            prompt,
            draft,
            credentials,
            max_tokens=max_tokens,
            opener=opener,
            timeout_s=timeout_s,
        )

    model_id = f"{draft_backend.model_id()}+{credentials.provider}:{credentials.model}"
    return CallbackBackend(generate, model_id)
