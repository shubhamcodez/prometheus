"""Load env (secrets), paths, and prometheus-config.yaml (provider + app settings)."""
from __future__ import annotations

import copy
import logging
import os
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


def is_packaged() -> bool:
    if getattr(sys, "frozen", False):
        return True
    return os.environ.get("PROMETHEUS_PACKAGED", "").strip().lower() in ("1", "true", "yes", "on")


def _packaged_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
        base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "Prometheus"


# Checkout runtime files live here. Python packages stay in backend/.
_USER_DATA_DIRNAME = "user_data"

# Repo-root names from when data_root() was the git repo. Moved once into user_data/.
_CHECKOUT_DATA_DIRS = (
    "memory",
    "identity",
    "chats",
    "custom_agents",
    "harness",
    "harness-library",
    "harness-runs",
    "models",
    "prometheus-observability",
    "prometheus-artifacts",
    "prometheus-shell-work",
    "profiles",
    "a2a",
    "automation",
    "batch-outbox",
)
_CHECKOUT_DATA_FILES = (
    "hardware.json",
    "prometheus-chats-dir.txt",
    "prometheus-workspace-root.txt",
    "prometheus-llm-provider.txt",
    "prometheus-grep-root.txt",
    "chat-encryption.txt",
    "cli-agent.txt",
    "memory-revisions.jsonl",
    "issue-queue.json",
    "agentignore",
    "jarvis-chats-dir.txt",
    "ada-chats-dir.txt",
)
_CHECKOUT_MIGRATED = False
_CHECKOUT_MIGRATING = False
_DATA_ROOT_RESOLVED: tuple[str, Path] | None = None


def _move_if_absent(src: Path, dest: Path) -> None:
    """Move src to dest. Leave both alone when dest is already there."""
    if not src.exists() or dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest))


def _rename_hidden_data_dirs(root: Path) -> None:
    """`.secrets` and `.voice-logs` become `secrets` and `voice-logs`."""
    _move_if_absent(root / ".secrets", root / "secrets")
    _move_if_absent(root / ".voice-logs", root / "voice-logs")


_POINTER_MAX = 4_096


def _read_pointer(path: Path) -> str:
    """A short path stored in a pointer file. A large file is left unread."""
    try:
        if not path.is_file() or path.stat().st_size > _POINTER_MAX:
            return ""
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_POINTER_MAX)
            if handle.read(1):
                return ""
        return text.strip()
    except OSError:
        return ""


def _retarget_chats_pointer(repo: Path, dest: Path) -> None:
    pointer = dest / "prometheus-chats-dir.txt"
    raw = _read_pointer(pointer)
    if not raw:
        return
    try:
        target = Path(raw).expanduser().resolve()
        old = (repo / "chats").resolve()
    except OSError:
        return
    if target == old:
        pointer.write_text(str((dest / "chats").resolve()), encoding="utf-8")


def _migrate_checkout_user_data(repo: Path, dest: Path) -> None:
    """Move checkout user files from the git repo into `user_data/`.

    Does not touch `backend/` except `prometheus-config.yaml`, which is settings.
    Skips a name when the destination already exists.
    """
    try:
        if dest.resolve() == repo.resolve():
            return
    except OSError:
        return
    for name in _CHECKOUT_DATA_DIRS:
        _move_if_absent(repo / name, dest / name)
    for name in _CHECKOUT_DATA_FILES:
        _move_if_absent(repo / name, dest / name)
    _move_if_absent(repo / ".secrets", dest / "secrets")
    _move_if_absent(repo / ".voice-logs", dest / "voice-logs")
    _move_if_absent(repo / "backend" / "prometheus-config.yaml", dest / "prometheus-config.yaml")
    _rename_hidden_data_dirs(dest)
    _retarget_chats_pointer(repo, dest)


def data_root() -> Path:
    """Writable app data.

    Checkout: `<repo>/user_data`. Packaged: `%APPDATA%\\Prometheus` (or the
    platform equivalent). Override with `PROMETHEUS_DATA_DIR`.
    The directory is created once per process for a given override. Later
    calls reuse that path instead of creating it again on every read.
    """
    global _CHECKOUT_MIGRATED, _CHECKOUT_MIGRATING, _DATA_ROOT_RESOLVED
    env_dir = (os.environ.get("PROMETHEUS_DATA_DIR") or "").strip()
    if _DATA_ROOT_RESOLVED is not None and _DATA_ROOT_RESOLVED[0] == env_dir:
        return _DATA_ROOT_RESOLVED[1]
    if env_dir:
        p = Path(env_dir).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        _rename_hidden_data_dirs(p)
        _DATA_ROOT_RESOLVED = (env_dir, p)
        return p
    if is_packaged():
        p = _packaged_data_dir()
        p.mkdir(parents=True, exist_ok=True)
        _rename_hidden_data_dirs(p)
        _DATA_ROOT_RESOLVED = (env_dir, p)
        return p
    repo = Path(__file__).resolve().parent.parent
    p = repo / _USER_DATA_DIRNAME
    p.mkdir(parents=True, exist_ok=True)
    if not _CHECKOUT_MIGRATED and not _CHECKOUT_MIGRATING:
        _CHECKOUT_MIGRATING = True
        try:
            _migrate_checkout_user_data(repo, p)
            _CHECKOUT_MIGRATED = True
        finally:
            _CHECKOUT_MIGRATING = False
    _DATA_ROOT_RESOLVED = (env_dir, p)
    return p


# Repo root (parent of backend/) — in a frozen sidecar this is still next to the exe bundle.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_DATA_ROOT = data_root()
# `.env` is a checkout file for local development. Packaged installs have none;
# saved keys live in the encrypted store under data_root/secrets.
if not is_packaged():
    load_dotenv(_REPO_ROOT / ".env")

def _config_yaml_path() -> Path:
    return data_root() / "prometheus-config.yaml"


CONFIG_YAML = _config_yaml_path()

# Legacy .txt settings, checked after the yaml. Prefer the data root.
_LLM_PROVIDER_FILES = (
    _DATA_ROOT / "prometheus-llm-provider.txt",
    _REPO_ROOT / "prometheus-llm-provider.txt",
)
_GREP_ROOT_FILES = (
    _DATA_ROOT / "prometheus-grep-root.txt",
    _REPO_ROOT / "prometheus-grep-root.txt",
)


_DEFAULTS: dict[str, Any] = {
    "llm_provider": "openai",
    "chat": {
        "history_limit": 80,
        "memory_query_recent_turns": 16,
        # After a reply, suggest the next user line. Tab accepts as a draft.
        "composer_predictions": True,
        # Collapse process/tool dumps; show a calm step strip instead.
        "quiet_progress": True,
    },
    "context": {
        "system_stable_tokens": 1800,
        "system_dynamic_tokens": 2400,
        "history_tokens": 6000,
        "memory_tokens": 1400,
        "facts_tokens": 500,
        "identity_tokens": 900,
        # Phase-3 NPU battery (n=100): keep query_pack (acc 0.17 ≥ 0.95× no_chunk 0.09);
        # salience_compact rejected (acc 0.0). off | query_pack | salience_compact
        "pack_mode": "query_pack",
    },
    "grep": {
        "default_root": None,
    },
    "models": {
        "routing_openai": "gpt-5.4-mini",
        "routing_xai": "grok-4.7",
        "routing_anthropic": "claude-haiku-5-5",
        "routing_deepseek": "deepseek-flash",
        "routing_glm": "glm-5.3-flash",
        "routing_kimi": "kimi-k3.1-pro-highspeed",
        "local_model_id": None,
        # OpenAI-compatible loopback server (Ollama, LM Studio, llama.cpp, …).
        # User may enter a port, host:port, or full URL; normalize on use.
        "local_endpoint": None,
        "local_endpoint_model": None,
        # Per-provider thinking effort and fast tier. See agents/models/effort.py.
        "generation": {
            "openai": {"effort": "none", "fast": False},
            "xai": {"effort": "high", "fast": False},
            "anthropic": {"effort": "medium", "fast": False},
            "deepseek": {"effort": "high", "fast": False},
            "glm": {"effort": "max", "fast": False},
            "kimi": {"effort": "max", "fast": False},
        },
    },
    "autonomy": "gated",
    "desktop_armed": False,
    "shell_enabled": False,
    "debug_enabled": False,
    "workspace_root": None,
    "folder_grants": [],
    "run_mode": "ask",
    "spend": {
        "max_tokens_per_run": 80000,
        "warn_tokens": 40000,
    },
    "quiet_hours": {
        "enabled": False,
        "start": "23:00",
        "end": "08:00",
        "timezone": "local",
    },
    # Nightly rewrite of MEMORY.md + fact consolidation. Memory itself stays on
    # when dreaming is disabled (same split as Devin's "nightly dreaming" toggle).
    "dreaming": {
        "enabled": True,
        "hour_local": 3,
        "lookback_hours": 36,
        "max_chats": 12,
        "max_turns_per_chat": 24,
    },
}


_LOG = logging.getLogger("prometheus.config")
_WRITE_LOCK = threading.Lock()


def _seed_packaged_config() -> None:
    if CONFIG_YAML.exists():
        return
    try:
        CONFIG_YAML.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_YAML.write_text(
            yaml.safe_dump(_DEFAULTS, default_flow_style=False, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    except OSError:
        pass


_seed_packaged_config()


def _deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _yaml_to_load() -> Path | None:
    return CONFIG_YAML if CONFIG_YAML.exists() else None


_SETTINGS_MAX = 256_000


def _read_settings(path: Path) -> tuple[bool, dict[str, Any]]:
    """Read settings. False means the file is too large and must stay on disk."""
    try:
        if path.stat().st_size > _SETTINGS_MAX:
            return False, {}
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_SETTINGS_MAX)
            if handle.read(1):
                return False, {}
        raw = yaml.safe_load(text) or {}
    except (OSError, yaml.YAMLError, UnicodeError) as exc:
        _LOG.warning("Failed to parse %s: %s", path, exc)
        return False, {}
    if not isinstance(raw, dict):
        return False, {}
    return True, raw


def _load_settings_for_update() -> dict[str, Any] | None:
    yml = _yaml_to_load()
    if yml is None:
        return {}
    ok, raw = _read_settings(yml)
    if not ok:
        return None
    return raw


def _load_raw_user_config() -> dict[str, Any]:
    """YAML file if present; otherwise legacy .txt files at repo root."""
    yml = _yaml_to_load()
    if yml is not None:
        _ok, raw = _read_settings(yml)
        return raw

    legacy: dict[str, Any] = {}
    llm_txt = next((path for path in _LLM_PROVIDER_FILES if path.exists()), None)
    if llm_txt is not None:
        p = _read_pointer(llm_txt).lower()
        if p in ("openai", "xai", "anthropic", "claude", "deepseek", "glm", "zai", "kimi", "moonshot"):
            legacy["llm_provider"] = p
    grep_txt = next((path for path in _GREP_ROOT_FILES if path.exists()), None)
    if grep_txt is not None:
        s = _read_pointer(grep_txt)
        if s:
            legacy.setdefault("grep", {})["default_root"] = s
    return legacy


_CONFIG_CACHE: dict[str, Any] | None = None
_CONFIG_CACHE_STAMP: tuple[int, int] | None = None
_SPEND_CACHE: tuple[tuple[int, int] | None, dict[str, int]] | None = None


def _invalidate_config_cache() -> None:
    global _CONFIG_CACHE, _CONFIG_CACHE_STAMP, _SPEND_CACHE
    _CONFIG_CACHE = None
    _CONFIG_CACHE_STAMP = None
    _SPEND_CACHE = None


def _merged_config() -> dict[str, Any]:
    """Live settings snapshot. Callers read it; they do not mutate it."""
    global _CONFIG_CACHE, _CONFIG_CACHE_STAMP
    yml = _yaml_to_load()
    try:
        if yml is not None and yml.exists():
            st = yml.stat()
            stamp = (int(st.st_mtime_ns), int(st.st_size))
        else:
            stamp = (0, 0)
    except OSError:
        stamp = (0, 0)
    if _CONFIG_CACHE is not None and stamp == _CONFIG_CACHE_STAMP:
        return _CONFIG_CACHE
    merged = _deep_merge(copy.deepcopy(_DEFAULTS), _load_raw_user_config())
    _CONFIG_CACHE = merged
    _CONFIG_CACHE_STAMP = stamp
    return merged


_PROVIDERS = ("openai", "xai", "anthropic", "deepseek", "glm", "kimi", "local")
_PROVIDER_ALIASES = {
    "claude": "anthropic",
    "zai": "glm",
    "z.ai": "glm",
    "moonshot": "kimi",
}


def _canonical_provider(provider: str) -> str:
    p = (provider or "").strip().lower()
    return _PROVIDER_ALIASES.get(p, p)


def get_llm_provider() -> str:
    """Current LLM provider: openai, xai, anthropic, deepseek, glm, kimi, or local."""
    prov = _canonical_provider(str(_merged_config().get("llm_provider") or "openai"))
    if prov not in _PROVIDERS:
        _LOG.warning("Invalid llm_provider %r; falling back to openai", prov)
        return "openai"
    return prov


def set_llm_provider(provider: str) -> None:
    """Set LLM provider; writes prometheus-config.yaml."""
    p = _canonical_provider(provider)
    if p not in _PROVIDERS:
        raise ValueError("provider must be 'openai', 'xai', 'anthropic', 'deepseek', 'glm', 'kimi', or 'local'")
    CONFIG_YAML.parent.mkdir(parents=True, exist_ok=True)
    raw = _load_settings_for_update()
    if raw is None:
        return
    raw["llm_provider"] = p
    _write_merged_yaml(raw)


def _key_from_store(name: str) -> str:
    try:
        from auth.key_store import get_key

        return get_key(name)
    except Exception:
        return ""


# provider, status field, canonical env name, env aliases (first hit wins), set_keys argument
_CLOUD_KEYS = (
    ("openai", "openai_set", "OPENAI_API_KEY", ("OPENAI_API_KEY",), "openai"),
    ("xai", "xai_set", "XAI_API_KEY", ("xAI_API_KEY", "XAI_API_KEY"), "xai"),
    ("anthropic", "anthropic_set", "ANTHROPIC_API_KEY", ("ANTHROPIC_API_KEY",), "anthropic"),
    ("deepseek", "deepseek_set", "DEEPSEEK_API_KEY", ("DEEPSEEK_API_KEY",), "deepseek"),
    ("glm", "glm_set", "ZAI_API_KEY", ("ZAI_API_KEY", "GLM_API_KEY"), "glm"),
    ("kimi", "kimi_set", "MOONSHOT_API_KEY", ("MOONSHOT_API_KEY", "KIMI_API_KEY"), "kimi"),
)
_MISSING_KEY = (
    "Add an API key in Settings, download a local model, or connect a localhost server, before chatting."
)


def _cloud_key_row(provider: str) -> tuple | None:
    p = _canonical_provider(provider)
    for row in _CLOUD_KEYS:
        if row[0] == p:
            return row
    return None


def _read_cloud_key(canonical: str, aliases: tuple[str, ...]) -> str:
    found = ""
    for name in aliases:
        val = (os.environ.get(name) or "").strip().strip('"')
        if val:
            found = val
            break
    if not found:
        found = _key_from_store(canonical)
    if found:
        os.environ[canonical] = found
    return found


def get_provider_api_key(provider: str) -> str:
    """API key for one provider. Local models do not need a key."""
    p = _canonical_provider(provider)
    if p == "local":
        return "local"
    row = _cloud_key_row(p)
    if row is None:
        raise ValueError(_MISSING_KEY)
    key = _read_cloud_key(row[2], row[3])
    if key:
        return key
    raise ValueError(_MISSING_KEY)


def get_openai_api_key() -> str:
    return get_provider_api_key("openai")


def get_xai_api_key() -> str:
    return get_provider_api_key("xai")


def get_anthropic_api_key() -> str:
    return get_provider_api_key("anthropic")


def get_llm_api_key() -> str:
    """API key for the current LLM provider. Local models do not need a key."""
    return get_provider_api_key(get_llm_provider())


def get_local_model_id() -> str:
    mid = (_merged_config().get("models") or {}).get("local_model_id")
    return str(mid or "").strip()


def set_local_model_id(model_id: str) -> None:
    raw = _load_settings_for_update()
    if raw is None:
        return
    models = dict(raw.get("models") or {})
    models["local_model_id"] = (model_id or "").strip() or None
    raw["models"] = models
    _write_merged_yaml(raw)


def get_local_endpoint() -> str:
    """Raw localhost URL / port saved for a system inference server."""
    mid = (_merged_config().get("models") or {}).get("local_endpoint")
    return str(mid or "").strip()


def get_local_endpoint_model() -> str:
    mid = (_merged_config().get("models") or {}).get("local_endpoint_model")
    return str(mid or "").strip()


def set_local_endpoint(endpoint: str | None, model: str | None = None) -> None:
    """Save or clear the OpenAI-compatible local inference endpoint."""
    raw = _load_settings_for_update()
    if raw is None:
        return
    models = dict(raw.get("models") or {})
    text = (endpoint or "").strip()
    models["local_endpoint"] = text or None
    if model is not None:
        models["local_endpoint_model"] = (model or "").strip() or None
    elif not text:
        models["local_endpoint_model"] = None
    raw["models"] = models
    _write_merged_yaml(raw)


def get_model_generation(provider: str | None = None) -> dict[str, Any]:
    """Saved effort and fast flag for a provider, clamped to what that API allows."""
    from agents.models.effort import capability, normalize_effort

    p = _canonical_provider(provider or get_llm_provider() or "openai")
    cap = capability(p)
    stored = ((_merged_config().get("models") or {}).get("generation") or {}).get(p) or {}
    if not isinstance(stored, dict):
        stored = {}
    effort = normalize_effort(p, str(stored.get("effort") or cap.get("default") or ""))
    fast = bool(stored.get("fast")) and bool(cap.get("fast"))
    return {"provider": cap["provider"], "effort": effort, "fast": fast}


def set_model_generation(
    provider: str | None = None,
    *,
    effort: str | None = None,
    fast: bool | None = None,
) -> dict[str, Any]:
    """Update thinking effort and/or fast mode for one provider."""
    from agents.models.effort import capability, normalize_effort

    p = _canonical_provider(provider or get_llm_provider() or "openai")
    cap = capability(p)
    raw = _load_settings_for_update()
    if raw is None:
        return get_model_generation(p)
    models = dict(raw.get("models") or {})
    generation = dict(models.get("generation") or {})
    current = dict(generation.get(p) or {})
    if effort is not None and cap.get("efforts"):
        current["effort"] = normalize_effort(p, effort)
    if fast is not None and cap.get("fast"):
        current["fast"] = bool(fast)
    elif fast is not None:
        current["fast"] = False
    generation[p] = current
    models["generation"] = generation
    raw["models"] = models
    _write_merged_yaml(raw)
    return get_model_generation(p)


def _load_raw_for_write() -> dict[str, Any] | None:
    yml = _yaml_to_load()
    if yml is None:
        return {}
    ok, raw = _read_settings(yml)
    if not ok:
        return None
    return raw


def _write_merged_yaml(raw: dict[str, Any]) -> None:
    with _WRITE_LOCK:
        if CONFIG_YAML.is_file():
            ok, _existing = _read_settings(CONFIG_YAML)
            if not ok:
                return
        CONFIG_YAML.parent.mkdir(parents=True, exist_ok=True)
        merged = _deep_merge(copy.deepcopy(_DEFAULTS), raw)
        tmp = CONFIG_YAML.with_suffix(".yaml.tmp")
        tmp.write_text(
            yaml.safe_dump(
                merged,
                default_flow_style=False,
                sort_keys=False,
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        tmp.replace(CONFIG_YAML)
        _invalidate_config_cache()


def chats_config_path() -> Path:
    """Path to file storing custom chats directory."""
    return data_root() / "prometheus-chats-dir.txt"


_CHATS_DIR_CACHE: tuple[tuple[tuple[str, int], ...], Path] | None = None
_CHATS_DIR_DEADLINE = 0.0


def invalidate_chats_dir_cache() -> None:
    global _CHATS_DIR_CACHE, _CHATS_DIR_DEADLINE
    _CHATS_DIR_CACHE = None
    _CHATS_DIR_DEADLINE = 0.0


def chats_dir() -> Path:
    """Directory where chat logs are stored."""
    global _CHATS_DIR_CACHE, _CHATS_DIR_DEADLINE
    now = time.monotonic()
    if _CHATS_DIR_CACHE is not None and now < _CHATS_DIR_DEADLINE:
        return _CHATS_DIR_CACHE[1]
    candidates = (
        chats_config_path(),
        _REPO_ROOT / "prometheus-chats-dir.txt",
    )
    stamps: list[tuple[str, int]] = []
    for p in candidates:
        try:
            stamps.append((str(p), p.stat().st_mtime_ns))
        except OSError:
            stamps.append((str(p), 0))
    key = tuple(stamps)
    if _CHATS_DIR_CACHE is not None and _CHATS_DIR_CACHE[0] == key:
        _CHATS_DIR_DEADLINE = now + 1.0
        return _CHATS_DIR_CACHE[1]
    resolved = _resolve_chats_dir(candidates)
    _CHATS_DIR_CACHE = (key, resolved)
    _CHATS_DIR_DEADLINE = now + 1.0
    return resolved


def _resolve_chats_dir(candidates: tuple[Path, ...]) -> Path:
    for p in candidates:
        s = _read_pointer(p)
        if not s:
            continue
        d = Path(s).expanduser()
        try:
            d = d.resolve()
        except OSError:
            pass
        if d.is_dir() or not d.exists():
            if not d.exists():
                try:
                    d.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
            return d
    return data_root() / "chats"


def get_grep_root() -> Path | None:
    """
    Optional default search root for file grep: prometheus-config.yaml grep.default_root,
    or prometheus-grep-root.txt / legacy prometheus-grep-root.txt if yaml is missing.
    """
    raw = (_merged_config().get("grep") or {}).get("default_root")
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    p = Path(s).expanduser().resolve()
    return p if p.is_dir() else None


def get_chat_history_limit() -> int:
    """Max chat log messages sent to the LLM each turn (clamped 1–2000)."""
    v = (_merged_config().get("chat") or {}).get("history_limit", 80)
    try:
        n = int(v)
        return max(1, min(n, 2000))
    except (TypeError, ValueError):
        return 80


def get_context_budgets() -> dict[str, int]:
    """Token budgets for context assembly (stable prefix + dynamic + history)."""
    raw = _merged_config().get("context") or {}
    defaults = _DEFAULTS["context"]
    out: dict[str, int] = {}
    for k, fallback in defaults.items():
        if not isinstance(fallback, int):
            continue
        try:
            out[k] = max(64, min(32_000, int(raw.get(k, fallback))))
        except (TypeError, ValueError):
            out[k] = int(fallback)
    return out


def get_context_pack_mode() -> str:
    """off | query_pack | salience_compact. Phase-3 keep adopted query_pack; salience_compact stays off."""
    raw = ((_merged_config().get("context") or {}).get("pack_mode") or "off")
    mode = str(raw).strip().lower()
    if mode in {"query_pack", "salience_compact", "off"}:
        return mode
    return "off"


def get_memory_query_recent_turns() -> int:
    """Recent messages folded into vector-memory retrieval query (clamped 1–120)."""
    v = (_merged_config().get("chat") or {}).get("memory_query_recent_turns", 16)
    try:
        n = int(v)
        return max(1, min(n, 120))
    except (TypeError, ValueError):
        return 32


def get_routing_model(provider: str) -> str:
    """Small/fast model for supervisor routing (falls back to env / defaults)."""
    models = _merged_config().get("models") or {}
    p = (provider or "").strip().lower()
    if p == "xai":
        env = (os.environ.get("XAI_ROUTING_MODEL") or "").strip()
        return env or str(models.get("routing_xai") or "grok-4.7")
    if p in ("anthropic", "claude"):
        env = (os.environ.get("ANTHROPIC_ROUTING_MODEL") or "").strip()
        return env or str(models.get("routing_anthropic") or "claude-haiku-5-5")
    if p == "deepseek":
        env = (os.environ.get("DEEPSEEK_ROUTING_MODEL") or "").strip()
        return env or str(models.get("routing_deepseek") or "deepseek-flash")
    if p in ("glm", "zai", "z.ai"):
        env = (os.environ.get("GLM_ROUTING_MODEL") or "").strip()
        return env or str(models.get("routing_glm") or "glm-5.3-flash")
    if p in ("kimi", "moonshot"):
        env = (os.environ.get("KIMI_ROUTING_MODEL") or "").strip()
        return env or str(models.get("routing_kimi") or "kimi-k3.1-pro-highspeed")
    if p == "local":
        return str(models.get("local_model_id") or "local")
    env = (os.environ.get("OPENAI_ROUTING_MODEL") or "").strip()
    return env or str(models.get("routing_openai") or "gpt-5.4-mini")


_AUTONOMY_LEVELS = ("recommend", "draft", "low_risk_auto", "gated", "limited_auto")


def get_autonomy_level() -> str:
    from agents.lifecycles.mode import AutonomyLevel, parse_autonomy

    v = str(_merged_config().get("autonomy") or AutonomyLevel.GATED.value).strip().lower()
    parsed = parse_autonomy(v, default=AutonomyLevel.GATED)
    if v and v not in _AUTONOMY_LEVELS:
        _LOG.warning("Invalid autonomy %r; falling back to gated", v)
    return parsed.value


def set_autonomy_level(level: str) -> None:
    from agents.lifecycles.mode import parse_autonomy

    v = (level or "").strip().lower()
    if v not in _AUTONOMY_LEVELS:
        raise ValueError(f"autonomy must be one of {_AUTONOMY_LEVELS}")
    raw = _load_settings_for_update()
    if raw is None:
        return
    raw["autonomy"] = parse_autonomy(v).value
    _write_merged_yaml(raw)


def is_desktop_armed() -> bool:
    env = (os.environ.get("PROMETHEUS_DESKTOP_ARMED") or "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    return bool(_merged_config().get("desktop_armed"))


def get_shell_enabled_pref() -> bool:
    """Packaged installs only. Off until the person turns shell on in Settings."""
    return bool(_merged_config().get("shell_enabled"))


def set_shell_enabled_pref(enabled: bool) -> bool:
    raw = _load_settings_for_update()
    if raw is None:
        return get_shell_enabled_pref()
    raw["shell_enabled"] = bool(enabled)
    _write_merged_yaml(raw)
    return bool(enabled)


def get_debug_enabled() -> bool:
    return bool(_merged_config().get("debug_enabled"))


def set_debug_enabled(enabled: bool) -> bool:
    raw = _load_settings_for_update()
    if raw is None:
        return get_debug_enabled()
    raw["debug_enabled"] = bool(enabled)
    _write_merged_yaml(raw)
    return bool(enabled)


def set_desktop_armed(armed: bool) -> None:
    raw = _load_settings_for_update()
    if raw is None:
        return
    raw["desktop_armed"] = bool(armed)
    _write_merged_yaml(raw)
    os.environ["PROMETHEUS_DESKTOP_ARMED"] = "1" if armed else "0"


def get_workspace_root() -> str:
    raw = (_merged_config().get("workspace_root") or "").strip()
    if raw:
        return raw
    marker = data_root() / "prometheus-workspace-root.txt"
    return _read_pointer(marker)


def get_folder_grants() -> list[dict[str, Any]]:
    raw = _merged_config().get("folder_grants") or []
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def set_folder_grants(grants: list[dict[str, Any]]) -> None:
    raw = _load_settings_for_update()
    if raw is None:
        return
    raw["folder_grants"] = [
        {"path": str(item.get("path") or ""), "mode": str(item.get("mode") or "read")}
        for item in grants
        if isinstance(item, dict) and str(item.get("path") or "").strip()
    ]
    _write_merged_yaml(raw)


def set_workspace_root(path: str) -> None:
    p = (path or "").strip()
    raw = _load_settings_for_update()
    if raw is None:
        return
    raw["workspace_root"] = p or None
    _write_merged_yaml(raw)
    marker = data_root() / "prometheus-workspace-root.txt"
    if p:
        marker.write_text(p, encoding="utf-8")
    elif marker.exists():
        marker.unlink()


def api_keys_status() -> dict[str, bool]:
    status: dict[str, bool] = {}
    for _provider, field, canonical, aliases, _arg in _CLOUD_KEYS:
        present = any((os.environ.get(name) or "").strip() for name in aliases) or bool(_key_from_store(canonical))
        status[field] = present
    return status


_RUN_MODES = ("ask", "plan", "draft", "agent", "architect")


def get_editor_model() -> str:
    """Model for the editor pass. Empty until the user names one that is not the architect model."""
    env = (os.environ.get("PROMETHEUS_EDITOR_MODEL") or "").strip()
    if env:
        return env
    models = _merged_config().get("models") or {}
    return str(models.get("editor") or "").strip()


def get_run_mode() -> str:
    from agents.lifecycles.mode import RunMode, parse_run_mode

    v = str(_merged_config().get("run_mode") or RunMode.ASK.value).strip().lower()
    parsed = parse_run_mode(v, default=RunMode.ASK)
    if v and v not in _RUN_MODES:
        _LOG.warning("Invalid run_mode %r; falling back to ask", v)
    return parsed.value


def set_run_mode(mode: str) -> str:
    from agents.lifecycles.mode import parse_run_mode

    v = (mode or "").strip().lower()
    if v not in _RUN_MODES:
        raise ValueError(f"run_mode must be one of {_RUN_MODES}")
    raw = _load_raw_for_write()
    if raw is None:
        raise ValueError("The settings file could not be read.")
    parsed = parse_run_mode(v).value
    raw["run_mode"] = parsed
    _write_merged_yaml(raw)
    return parsed


def get_spend_limits() -> dict[str, int]:
    global _SPEND_CACHE
    _merged_config()
    if _SPEND_CACHE is not None and _SPEND_CACHE[0] == _CONFIG_CACHE_STAMP:
        return dict(_SPEND_CACHE[1])
    spend = (_CONFIG_CACHE or {}).get("spend") or {}
    try:
        cap = max(1000, min(2_000_000, int(spend.get("max_tokens_per_run") or 80000)))
    except (TypeError, ValueError):
        cap = 80000
    try:
        warn = max(500, min(cap, int(spend.get("warn_tokens") or cap // 2)))
    except (TypeError, ValueError):
        warn = cap // 2
    result = {"max_tokens_per_run": cap, "warn_tokens": warn}
    _SPEND_CACHE = (_CONFIG_CACHE_STAMP, result)
    return dict(result)


def set_spend_limits(*, max_tokens_per_run: int | None = None, warn_tokens: int | None = None) -> dict[str, int]:
    cur = get_spend_limits()
    if max_tokens_per_run is not None:
        cur["max_tokens_per_run"] = max(1000, min(2_000_000, int(max_tokens_per_run)))
    if warn_tokens is not None:
        cur["warn_tokens"] = max(500, min(cur["max_tokens_per_run"], int(warn_tokens)))
    raw = _load_raw_for_write()
    if raw is None:
        raise ValueError("The settings file could not be read.")
    raw["spend"] = cur
    _write_merged_yaml(raw)
    return cur


def _parse_hhmm(value: str, fallback: str) -> str:
    raw = (value or "").strip()
    try:
        datetime.strptime(raw, "%H:%M")
        return raw
    except ValueError:
        try:
            datetime.strptime(fallback, "%H:%M")
            return fallback
        except ValueError:
            return "00:00"


def get_quiet_hours() -> dict[str, Any]:
    qh = _merged_config().get("quiet_hours") or {}
    start = _parse_hhmm(str(qh.get("start") or "23:00"), "23:00")
    end = _parse_hhmm(str(qh.get("end") or "08:00"), "08:00")
    tz = str(qh.get("timezone") or "local").strip() or "local"
    return {
        "enabled": bool(qh.get("enabled")),
        "start": start,
        "end": end,
        "timezone": tz[:80],
    }


def set_quiet_hours(
    *,
    enabled: bool | None = None,
    start: str | None = None,
    end: str | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    cur = get_quiet_hours()
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if start:
        cur["start"] = _parse_hhmm(str(start).strip(), cur["start"])
    if end:
        cur["end"] = _parse_hhmm(str(end).strip(), cur["end"])
    if timezone:
        cur["timezone"] = str(timezone).strip()[:80] or "local"
    raw = _load_raw_for_write()
    if raw is None:
        raise ValueError("The settings file could not be read.")
    raw["quiet_hours"] = cur
    _write_merged_yaml(raw)
    return cur


def get_composer_predictions() -> dict[str, Any]:
    chat = _merged_config().get("chat") or {}
    enabled = chat.get("composer_predictions")
    if enabled is None:
        enabled = True
    return {"enabled": bool(enabled)}


def set_composer_predictions(*, enabled: bool | None = None) -> dict[str, Any]:
    cur = get_composer_predictions()
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    raw = _load_raw_for_write()
    if raw is None:
        raise ValueError("The settings file could not be read.")
    chat = dict(raw.get("chat") or {})
    chat["composer_predictions"] = cur["enabled"]
    raw["chat"] = chat
    _write_merged_yaml(raw)
    return cur


def get_quiet_progress() -> dict[str, Any]:
    chat = _merged_config().get("chat") or {}
    enabled = chat.get("quiet_progress")
    if enabled is None:
        enabled = True
    return {"enabled": bool(enabled)}


def set_quiet_progress(*, enabled: bool | None = None) -> dict[str, Any]:
    cur = get_quiet_progress()
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    raw = _load_raw_for_write()
    if raw is None:
        raise ValueError("The settings file could not be read.")
    chat = dict(raw.get("chat") or {})
    chat["quiet_progress"] = cur["enabled"]
    raw["chat"] = chat
    _write_merged_yaml(raw)
    return cur


def get_dreaming_settings() -> dict[str, Any]:
    raw = (_merged_config().get("dreaming") or {})
    try:
        hour = int(raw.get("hour_local") if raw.get("hour_local") is not None else 3)
    except (TypeError, ValueError):
        hour = 3
    try:
        lookback = int(raw.get("lookback_hours") if raw.get("lookback_hours") is not None else 36)
    except (TypeError, ValueError):
        lookback = 36
    try:
        max_chats = int(raw.get("max_chats") if raw.get("max_chats") is not None else 12)
    except (TypeError, ValueError):
        max_chats = 12
    try:
        max_turns = int(raw.get("max_turns_per_chat") if raw.get("max_turns_per_chat") is not None else 24)
    except (TypeError, ValueError):
        max_turns = 24
    enabled = raw.get("enabled")
    if enabled is None:
        enabled = True
    return {
        "enabled": bool(enabled),
        "hour_local": max(0, min(23, hour)),
        "lookback_hours": max(6, min(168, lookback)),
        "max_chats": max(1, min(24, max_chats)),
        "max_turns_per_chat": max(4, min(40, max_turns)),
    }


def set_dreaming_settings(
    *,
    enabled: bool | None = None,
    hour_local: int | None = None,
    lookback_hours: int | None = None,
    max_chats: int | None = None,
    max_turns_per_chat: int | None = None,
) -> dict[str, Any]:
    cur = get_dreaming_settings()
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if hour_local is not None:
        cur["hour_local"] = max(0, min(23, int(hour_local)))
    if lookback_hours is not None:
        cur["lookback_hours"] = max(6, min(168, int(lookback_hours)))
    if max_chats is not None:
        cur["max_chats"] = max(1, min(24, int(max_chats)))
    if max_turns_per_chat is not None:
        cur["max_turns_per_chat"] = max(4, min(40, int(max_turns_per_chat)))
    raw = _load_raw_for_write()
    if raw is None:
        raise ValueError("The settings file could not be read.")
    raw["dreaming"] = cur
    _write_merged_yaml(raw)
    return cur


def in_quiet_hours(now: datetime | None = None) -> bool:
    """True when quiet hours are enabled and the current local/configured time is inside the window."""
    qh = get_quiet_hours()
    if not qh.get("enabled"):
        return False
    start = _parse_hhmm(str(qh.get("start") or "23:00"), "23:00")
    end = _parse_hhmm(str(qh.get("end") or "08:00"), "08:00")
    current = now or datetime.now()
    tz_name = str(qh.get("timezone") or "local").strip()
    if tz_name and tz_name.lower() != "local":
        try:
            from zoneinfo import ZoneInfo

            current = datetime.now(ZoneInfo(tz_name))
        except Exception:
            current = datetime.now()
    hhmm = current.strftime("%H:%M")
    if start <= end:
        return start <= hhmm < end
    return hhmm >= start or hhmm < end


_ENV_MAX = 64_000


def _read_dotenv(path: Path) -> tuple[dict[str, str], list[str]] | None:
    """Parse a dev `.env`, or None when the file is too large to rewrite safely."""
    try:
        if path.stat().st_size > _ENV_MAX:
            return None
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_ENV_MAX)
            more = handle.read(1)
    except OSError:
        return {}, []
    if more:
        return None
    existing: dict[str, str] = {}
    comments: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            comments.append(line)
            continue
        if "=" not in line:
            comments.append(line)
            continue
        k, _, v = line.partition("=")
        existing[k.strip()] = v.strip().strip('"').strip("'")
    return existing, comments


def write_api_keys(
    *,
    openai_key: str | None = None,
    xai_key: str | None = None,
    anthropic_key: str | None = None,
    deepseek_key: str | None = None,
    glm_key: str | None = None,
    kimi_key: str | None = None,
) -> None:
    """Persist keys in the encrypted store. A checkout `.env` is dev-only and is not user data."""
    supplied = {
        "openai": openai_key,
        "xai": xai_key,
        "anthropic": anthropic_key,
        "deepseek": deepseek_key,
        "glm": glm_key,
        "kimi": kimi_key,
    }
    env_path = None if is_packaged() else _REPO_ROOT / ".env"
    existing: dict[str, str] = {}
    comments: list[str] = []
    skip_env = False
    if env_path is not None and env_path.exists():
        parsed = _read_dotenv(env_path)
        if parsed is None:
            skip_env = True
        else:
            existing, comments = parsed
    sealed: dict[str, str | None] = {}
    for provider, _field, canonical, aliases, arg in _CLOUD_KEYS:
        value = supplied.get(provider)
        sealed[arg] = value
        if value is not None:
            val = value.strip()
            if "\n" in val or "\r" in val:
                raise ValueError("API key must not contain newlines")
            for name in aliases:
                existing.pop(name, None)
            if val:
                os.environ[canonical] = val
                for name in aliases:
                    if name != canonical:
                        os.environ.pop(name, None)
            else:
                for name in aliases:
                    os.environ.pop(name, None)
        if sealed[arg] is None:
            for name in aliases:
                if existing.get(name):
                    sealed[arg] = existing.get(name)
                    break
    sealed_ok = False
    try:
        from auth.key_store import set_keys

        sealed_ok = set_keys(**sealed) is not False
    except Exception as exc:
        _LOG.warning("encrypted key store write failed: %s", exc)
        for _provider, _field, canonical, _aliases, arg in _CLOUD_KEYS:
            val = sealed.get(arg)
            if val:
                existing[canonical] = val.strip()
    if env_path is None or skip_env:
        if env_path is None and not sealed_ok:
            raise RuntimeError("Could not store API keys")
        return
    secret_names = {name for _p, _f, _c, aliases, _a in _CLOUD_KEYS for name in aliases}
    lines = list(comments)
    for k, v in existing.items():
        if not v:
            continue
        if sealed_ok and k in secret_names:
            continue
        safe = v.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{k}="{safe}"')
    env_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass
