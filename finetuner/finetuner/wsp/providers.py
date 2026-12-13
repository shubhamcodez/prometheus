"""Editor LLM providers for one-click weight-space programming."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class EditorProvider:
    provider_id: str
    label: str
    description: str
    kind: str  # openai | openai_compat | anthropic | scripted
    model: str = ""
    base_url: str = ""
    env_key: str = ""
    weightspace_llm: str = ""


# User-facing options on the finetune page.
EDITOR_PROVIDERS: dict[str, EditorProvider] = {
    "auto": EditorProvider(
        provider_id="auto",
        label="Auto (first available key)",
        description="Pick GPT, Claude, xAI, Kimi, or DeepSeek from Settings keys",
        kind="auto",
    ),
    "gpt": EditorProvider(
        provider_id="gpt",
        label="GPT (OpenAI)",
        description="OpenAI Chat Completions — needs OpenAI API key",
        kind="openai",
        model="gpt-5",
        env_key="OPENAI_API_KEY",
        weightspace_llm="openai:gpt-5",
    ),
    "claude": EditorProvider(
        provider_id="claude",
        label="Claude (Anthropic)",
        description="Anthropic Messages API — needs Anthropic API key",
        kind="anthropic",
        model="claude-sonnet-4-5",
        env_key="ANTHROPIC_API_KEY",
        weightspace_llm="anthropic:claude-sonnet-4-5",
    ),
    "xai": EditorProvider(
        provider_id="xai",
        label="xAI / Grok",
        description="xAI OpenAI-compatible API — needs xAI API key",
        kind="openai_compat",
        model="grok-4",
        base_url="https://api.x.ai/v1",
        env_key="XAI_API_KEY",
        weightspace_llm="openai:https://api.x.ai/v1|grok-4",
    ),
    "kimi": EditorProvider(
        provider_id="kimi",
        label="Kimi (Moonshot)",
        description="Moonshot OpenAI-compatible API — needs Kimi / Moonshot API key",
        kind="openai_compat",
        model="kimi-k2",
        base_url="https://api.moonshot.ai/v1",
        env_key="MOONSHOT_API_KEY",
        weightspace_llm="openai:https://api.moonshot.ai/v1|kimi-k2",
    ),
    "deepseek": EditorProvider(
        provider_id="deepseek",
        label="DeepSeek",
        description="DeepSeek OpenAI-compatible API — needs DeepSeek API key",
        kind="openai_compat",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        env_key="DEEPSEEK_API_KEY",
        weightspace_llm="openai:https://api.deepseek.com/v1|deepseek-chat",
    ),
    "scripted": EditorProvider(
        provider_id="scripted",
        label="Offline scripted (no API)",
        description="Tiny local weight nudge for plumbing tests — no cloud editor",
        kind="scripted",
        weightspace_llm="scripted",
    ),
}


def provider_list() -> list[EditorProvider]:
    order = ("auto", "gpt", "claude", "xai", "kimi", "deepseek", "scripted")
    return [EDITOR_PROVIDERS[pid] for pid in order if pid in EDITOR_PROVIDERS]


def get_provider(provider_id: str) -> EditorProvider | None:
    key = (provider_id or "").strip().lower()
    if key in EDITOR_PROVIDERS:
        return EDITOR_PROVIDERS[key]
    # Accept raw weightspace ids / legacy values.
    if key.startswith(("openai:", "anthropic:", "openrouter:", "scripted")):
        return EditorProvider(
            provider_id=key,
            label=key,
            description="Custom weightspace LLM id",
            kind="custom",
            weightspace_llm=provider_id.strip(),
        )
    return None


@dataclass(frozen=True)
class ResolvedEditor:
    provider_id: str
    label: str
    weightspace_llm: str
    api_key: str = ""
    base_url: str = ""
    env_key: str = ""


def _key_from(
    *,
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
    kimi_api_key: str = "",
    deepseek_api_key: str = "",
) -> dict[str, str]:
    return {
        "gpt": openai_api_key or os.environ.get("OPENAI_API_KEY", ""),
        "claude": anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", ""),
        "xai": xai_api_key or os.environ.get("XAI_API_KEY", ""),
        "kimi": (
            kimi_api_key
            or os.environ.get("MOONSHOT_API_KEY", "")
            or os.environ.get("KIMI_API_KEY", "")
        ),
        "deepseek": deepseek_api_key or os.environ.get("DEEPSEEK_API_KEY", ""),
    }


def resolve_provider(
    configured: str,
    *,
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
    kimi_api_key: str = "",
    deepseek_api_key: str = "",
) -> ResolvedEditor:
    """Map UI provider id (or raw llm string) to a concrete weightspace target."""
    raw = (configured or "").strip()
    env_override = (os.environ.get("WSP_LLM") or "").strip()
    if not raw and env_override:
        raw = env_override

    keys = _key_from(
        openai_api_key=openai_api_key,
        anthropic_api_key=anthropic_api_key,
        xai_api_key=xai_api_key,
        kimi_api_key=kimi_api_key,
        deepseek_api_key=deepseek_api_key,
    )

    provider = get_provider(raw) if raw else EDITOR_PROVIDERS["auto"]
    if provider is None:
        # Unknown free-text — pass through to weightspace.
        return ResolvedEditor(
            provider_id="custom",
            label=raw,
            weightspace_llm=raw,
        )

    if provider.provider_id == "auto" or provider.kind == "auto":
        for pid in ("gpt", "claude", "xai", "kimi", "deepseek"):
            if keys.get(pid):
                return resolve_provider(
                    pid,
                    openai_api_key=openai_api_key,
                    anthropic_api_key=anthropic_api_key,
                    xai_api_key=xai_api_key,
                    kimi_api_key=kimi_api_key,
                    deepseek_api_key=deepseek_api_key,
                )
        if os.environ.get("WSP_USE_LOCAL", "").strip().lower() in {"1", "true", "yes"}:
            return ResolvedEditor(
                provider_id="local",
                label="Local Inferna (:1234)",
                weightspace_llm="openai:http://127.0.0.1:1234/v1|local-model",
            )
        return ResolvedEditor(
            provider_id="scripted",
            label=EDITOR_PROVIDERS["scripted"].label,
            weightspace_llm="scripted",
        )

    if provider.kind == "scripted":
        return ResolvedEditor(
            provider_id="scripted",
            label=provider.label,
            weightspace_llm="scripted",
        )

    if provider.kind == "custom":
        return ResolvedEditor(
            provider_id=provider.provider_id,
            label=provider.label,
            weightspace_llm=provider.weightspace_llm or provider.provider_id,
        )

    api_key = keys.get(provider.provider_id, "")
    return ResolvedEditor(
        provider_id=provider.provider_id,
        label=provider.label,
        weightspace_llm=provider.weightspace_llm,
        api_key=api_key,
        base_url=provider.base_url,
        env_key=provider.env_key,
    )


def apply_provider_env(resolved: ResolvedEditor) -> None:
    """Export the selected provider key/base URL for weightspace's OpenAI/Anthropic clients."""
    if resolved.provider_id == "scripted":
        return
    if resolved.provider_id == "claude":
        if resolved.api_key:
            os.environ["ANTHROPIC_API_KEY"] = resolved.api_key
        return
    if resolved.provider_id == "gpt":
        if resolved.api_key:
            os.environ["OPENAI_API_KEY"] = resolved.api_key
        # Avoid leaking a previous compat base URL into OpenAI calls.
        os.environ.pop("OPENAI_BASE_URL", None)
        return
    # OpenAI-compatible (xAI / Kimi / DeepSeek / local).
    if resolved.api_key:
        os.environ["OPENAI_API_KEY"] = resolved.api_key
        if resolved.env_key:
            os.environ[resolved.env_key] = resolved.api_key
    if resolved.base_url:
        os.environ["OPENAI_BASE_URL"] = resolved.base_url
