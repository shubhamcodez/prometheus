"""Versioned schema for prometheus-config.yaml (F25).

Validates and normalizes user settings. Unknown top-level keys are kept so
older clients and forward-compatible fields are not stripped on save.
"""
from __future__ import annotations

from typing import Any

# Bump when a breaking shape change requires a migration path.
CONFIG_SCHEMA_VERSION = 1

# Accepted on disk; confirm/assist are F05 aliases kept valid for merge with main.
_AUTONOMY_VALUES = frozenset(
    {
        "confirm",
        "assist",
        "recommend",
        "draft",
        "low_risk_auto",
        "gated",
        "limited_auto",
    }
)
_RUN_MODES = frozenset({"ask", "plan", "draft", "agent", "architect"})
_PROVIDERS = frozenset({"openai", "xai", "anthropic", "deepseek", "glm", "kimi", "local"})
_PROVIDER_ALIASES = {
    "claude": "anthropic",
    "zai": "glm",
    "z.ai": "glm",
    "moonshot": "kimi",
}
_PACK_MODES = frozenset({"off", "query_pack", "salience_compact"})


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off"):
            return False
    return default


def _as_int(value: Any, default: int, *, lo: int | None = None, hi: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    if lo is not None:
        number = max(lo, number)
    if hi is not None:
        number = min(hi, number)
    return number


def _as_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _canonical_provider(value: Any, default: str = "openai") -> str:
    text = str(value or "").strip().lower()
    text = _PROVIDER_ALIASES.get(text, text)
    if text in _PROVIDERS:
        return text
    return default


def validate_config_dict(raw: Any, *, defaults: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return (normalized_overlay, issues).

    `normalized_overlay` is the user layer to deep-merge onto defaults — not the
    full merged document. Fatal shape errors raise ValueError.
    """
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        raise ValueError("settings root must be a mapping")

    issues: list[str] = []
    out: dict[str, Any] = {}

    # Preserve unknown top-level keys (forward compatible).
    known = {
        "schema_version",
        "llm_provider",
        "chat",
        "context",
        "grep",
        "models",
        "autonomy",
        "desktop_armed",
        "shell_enabled",
        "debug_enabled",
        "workspace_root",
        "folder_grants",
        "run_mode",
        "spend",
        "quiet_hours",
        "dreaming",
        "coding_engine_v2",
        "patch_pipeline_v2",
        "sandbox_enforced",
        "verification_v2",
        "capability_gateway",
    }
    for key, value in raw.items():
        if key not in known:
            out[key] = value

    version = raw.get("schema_version", CONFIG_SCHEMA_VERSION)
    try:
        version_i = int(version)
    except (TypeError, ValueError):
        issues.append("schema_version invalid; using current")
        version_i = CONFIG_SCHEMA_VERSION
    if version_i > CONFIG_SCHEMA_VERSION:
        raise ValueError(f"settings schema_version {version_i} is newer than supported {CONFIG_SCHEMA_VERSION}")
    if version_i < 1:
        issues.append("schema_version below 1; treating as 1")
        version_i = 1
    out["schema_version"] = version_i

    if "llm_provider" in raw:
        provider = _canonical_provider(raw.get("llm_provider"), str(defaults.get("llm_provider") or "openai"))
        if _canonical_provider(raw.get("llm_provider"), "") != provider:
            issues.append(f"llm_provider {raw.get('llm_provider')!r} normalized to {provider}")
        out["llm_provider"] = provider

    if "autonomy" in raw:
        autonomy = str(raw.get("autonomy") or "").strip().lower()
        if autonomy not in _AUTONOMY_VALUES:
            issues.append(f"autonomy {raw.get('autonomy')!r} invalid; dropped")
        else:
            out["autonomy"] = autonomy

    if "run_mode" in raw:
        mode = str(raw.get("run_mode") or "").strip().lower()
        if mode not in _RUN_MODES:
            issues.append(f"run_mode {raw.get('run_mode')!r} invalid; dropped")
        else:
            out["run_mode"] = mode

    for flag in ("desktop_armed", "shell_enabled", "debug_enabled", "capability_gateway"):
        if flag in raw:
            out[flag] = _as_bool(raw.get(flag), bool(defaults.get(flag)))

    for flag in ("coding_engine_v2", "patch_pipeline_v2", "sandbox_enforced", "verification_v2"):
        if flag in raw:
            default_flag = bool(defaults.get(flag, True))
            out[flag] = _as_bool(raw.get(flag), default_flag)

    if "workspace_root" in raw:
        out["workspace_root"] = _as_optional_str(raw.get("workspace_root"))

    if "folder_grants" in raw:
        grants = raw.get("folder_grants")
        if not isinstance(grants, list):
            issues.append("folder_grants invalid; dropped")
        else:
            cleaned: list[dict[str, str]] = []
            for item in grants:
                if not isinstance(item, dict):
                    continue
                path = str(item.get("path") or "").strip()
                if not path:
                    continue
                mode = str(item.get("mode") or "read").strip().lower()
                if mode not in ("read", "read_write"):
                    mode = "read"
                cleaned.append({"path": path, "mode": mode})
            out["folder_grants"] = cleaned

    if "chat" in raw:
        chat_raw = raw.get("chat")
        if not isinstance(chat_raw, dict):
            issues.append("chat invalid; dropped")
        else:
            chat_defaults = defaults.get("chat") if isinstance(defaults.get("chat"), dict) else {}
            chat: dict[str, Any] = {}
            if "history_limit" in chat_raw:
                chat["history_limit"] = _as_int(chat_raw.get("history_limit"), int(chat_defaults.get("history_limit") or 80), lo=1, hi=500)
            if "memory_query_recent_turns" in chat_raw:
                chat["memory_query_recent_turns"] = _as_int(
                    chat_raw.get("memory_query_recent_turns"),
                    int(chat_defaults.get("memory_query_recent_turns") or 16),
                    lo=1,
                    hi=64,
                )
            if "composer_predictions" in chat_raw:
                chat["composer_predictions"] = _as_bool(
                    chat_raw.get("composer_predictions"),
                    bool(chat_defaults.get("composer_predictions", True)),
                )
            if "quiet_progress" in chat_raw:
                chat["quiet_progress"] = _as_bool(
                    chat_raw.get("quiet_progress"),
                    bool(chat_defaults.get("quiet_progress", True)),
                )
            for key, value in chat_raw.items():
                if key not in chat:
                    chat[key] = value
            out["chat"] = chat

    if "context" in raw:
        ctx_raw = raw.get("context")
        if not isinstance(ctx_raw, dict):
            issues.append("context invalid; dropped")
        else:
            ctx_defaults = defaults.get("context") if isinstance(defaults.get("context"), dict) else {}
            ctx: dict[str, Any] = {}
            for key in (
                "system_stable_tokens",
                "system_dynamic_tokens",
                "history_tokens",
                "memory_tokens",
                "facts_tokens",
                "identity_tokens",
            ):
                if key in ctx_raw:
                    ctx[key] = _as_int(ctx_raw.get(key), int(ctx_defaults.get(key) or 0), lo=0, hi=200_000)
            if "pack_mode" in ctx_raw:
                pack = str(ctx_raw.get("pack_mode") or "").strip().lower()
                if pack not in _PACK_MODES:
                    issues.append(f"context.pack_mode {ctx_raw.get('pack_mode')!r} invalid; dropped")
                else:
                    ctx["pack_mode"] = pack
            for key, value in ctx_raw.items():
                if key not in ctx:
                    ctx[key] = value
            out["context"] = ctx

    if "grep" in raw:
        grep_raw = raw.get("grep")
        if not isinstance(grep_raw, dict):
            issues.append("grep invalid; dropped")
        else:
            grep = dict(grep_raw)
            if "default_root" in grep_raw:
                grep["default_root"] = _as_optional_str(grep_raw.get("default_root"))
            out["grep"] = grep

    if "models" in raw:
        models_raw = raw.get("models")
        if not isinstance(models_raw, dict):
            issues.append("models invalid; dropped")
        else:
            models = dict(models_raw)
            for key in (
                "routing_openai",
                "routing_xai",
                "routing_anthropic",
                "routing_deepseek",
                "routing_glm",
                "routing_kimi",
                "local_model_id",
                "local_endpoint",
                "local_endpoint_model",
                "editor",
            ):
                if key in models_raw:
                    models[key] = _as_optional_str(models_raw.get(key))
            if "generation" in models_raw and not isinstance(models_raw.get("generation"), dict):
                issues.append("models.generation invalid; dropped")
                models.pop("generation", None)
            out["models"] = models

    if "spend" in raw:
        spend_raw = raw.get("spend")
        if not isinstance(spend_raw, dict):
            issues.append("spend invalid; dropped")
        else:
            spend_defaults = defaults.get("spend") if isinstance(defaults.get("spend"), dict) else {}
            out["spend"] = {
                "max_tokens_per_run": _as_int(
                    spend_raw.get("max_tokens_per_run"),
                    int(spend_defaults.get("max_tokens_per_run") or 80000),
                    lo=1000,
                    hi=2_000_000,
                ),
                "warn_tokens": _as_int(
                    spend_raw.get("warn_tokens"),
                    int(spend_defaults.get("warn_tokens") or 40000),
                    lo=500,
                    hi=2_000_000,
                ),
            }

    if "quiet_hours" in raw:
        qh_raw = raw.get("quiet_hours")
        if not isinstance(qh_raw, dict):
            issues.append("quiet_hours invalid; dropped")
        else:
            qh_defaults = defaults.get("quiet_hours") if isinstance(defaults.get("quiet_hours"), dict) else {}
            out["quiet_hours"] = {
                "enabled": _as_bool(qh_raw.get("enabled"), bool(qh_defaults.get("enabled"))),
                "start": str(qh_raw.get("start") or qh_defaults.get("start") or "23:00").strip()[:8],
                "end": str(qh_raw.get("end") or qh_defaults.get("end") or "08:00").strip()[:8],
                "timezone": str(qh_raw.get("timezone") or qh_defaults.get("timezone") or "local").strip()[:80] or "local",
            }

    if "dreaming" in raw:
        dream_raw = raw.get("dreaming")
        if not isinstance(dream_raw, dict):
            issues.append("dreaming invalid; dropped")
        else:
            dream_defaults = defaults.get("dreaming") if isinstance(defaults.get("dreaming"), dict) else {}
            dream: dict[str, Any] = {
                "enabled": _as_bool(dream_raw.get("enabled"), bool(dream_defaults.get("enabled", True))),
                # F17 key: preserved when present; default false when omitted on write paths that set the block.
                "cloud_consent": _as_bool(
                    dream_raw.get("cloud_consent") if "cloud_consent" in dream_raw else dream_defaults.get("cloud_consent"),
                    bool(dream_defaults.get("cloud_consent", False)),
                ),
                "hour_local": _as_int(dream_raw.get("hour_local"), int(dream_defaults.get("hour_local") or 3), lo=0, hi=23),
                "lookback_hours": _as_int(
                    dream_raw.get("lookback_hours"),
                    int(dream_defaults.get("lookback_hours") or 36),
                    lo=6,
                    hi=168,
                ),
                "max_chats": _as_int(dream_raw.get("max_chats"), int(dream_defaults.get("max_chats") or 12), lo=1, hi=24),
                "max_turns_per_chat": _as_int(
                    dream_raw.get("max_turns_per_chat"),
                    int(dream_defaults.get("max_turns_per_chat") or 24),
                    lo=4,
                    hi=40,
                ),
            }
            for key, value in dream_raw.items():
                if key not in dream:
                    dream[key] = value
            out["dreaming"] = dream

    return out, issues
