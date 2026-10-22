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


def _retarget_chats_pointer(repo: Path, dest: Path) -> None:
    pointer = dest / "prometheus-chats-dir.txt"
    if not pointer.is_file():
        return
    raw = pointer.read_text(encoding="utf-8").strip()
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
    """
    global _CHECKOUT_MIGRATED, _CHECKOUT_MIGRATING
    env_dir = (os.environ.get("PROMETHEUS_DATA_DIR") or "").strip()
    if env_dir:
        p = Path(env_dir).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        _rename_hidden_data_dirs(p)
        return p
    if is_packaged():
        p = _packaged_data_dir()
        p.mkdir(parents=True, exist_ok=True)
        _rename_hidden_data_dirs(p)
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
    },
    "context": {
        "system_stable_tokens": 1800,
        "system_dynamic_tokens": 2400,
        "history_tokens": 6000,
        "memory_tokens": 1400,
        "facts_tokens": 500,
        "identity_tokens": 900,
    },
    "grep": {
        "default_root": None,
    },
    "models": {
        "routing_openai": "gpt-5-mini",
        "routing_xai": "grok-4-1-fast-non-reasoning",
        "local_model_id": None,
    },
    "autonomy": "gated",
    "desktop_armed": False,
    "shell_enabled": False,
    "workspace_root": None,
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


def _load_raw_user_config() -> dict[str, Any]:
    """YAML file if present; otherwise legacy .txt files at repo root."""
    yml = _yaml_to_load()
    if yml is not None:
        try:
            with yml.open(encoding="utf-8") as f:
                raw = yaml.safe_load(f)
        except (OSError, yaml.YAMLError) as exc:
            _LOG.warning("Failed to parse %s: %s", yml, exc)
            return {}
        return raw if isinstance(raw, dict) else {}

    legacy: dict[str, Any] = {}
    llm_txt = next((path for path in _LLM_PROVIDER_FILES if path.exists()), None)
    if llm_txt is not None:
        p = llm_txt.read_text(encoding="utf-8").strip().lower()
        if p in ("openai", "xai"):
            legacy["llm_provider"] = p
    grep_txt = next((path for path in _GREP_ROOT_FILES if path.exists()), None)
    if grep_txt is not None:
        s = grep_txt.read_text(encoding="utf-8").strip()
        if s:
            legacy.setdefault("grep", {})["default_root"] = s
    return legacy


_CONFIG_CACHE: dict[str, Any] | None = None
_CONFIG_CACHE_MTIME = 0.0


def _invalidate_config_cache() -> None:
    global _CONFIG_CACHE, _CONFIG_CACHE_MTIME
    _CONFIG_CACHE = None
    _CONFIG_CACHE_MTIME = 0.0


def _merged_config() -> dict[str, Any]:
    global _CONFIG_CACHE, _CONFIG_CACHE_MTIME
    yml = _yaml_to_load()
    try:
        mtime = float(yml.stat().st_mtime) if yml is not None and yml.exists() else 0.0
    except OSError:
        mtime = 0.0
    if _CONFIG_CACHE is not None and mtime == _CONFIG_CACHE_MTIME:
        return copy.deepcopy(_CONFIG_CACHE)
    merged = _deep_merge(copy.deepcopy(_DEFAULTS), _load_raw_user_config())
    _CONFIG_CACHE = merged
    _CONFIG_CACHE_MTIME = mtime
    return copy.deepcopy(merged)


_PROVIDERS = ("openai", "xai", "local")


def get_llm_provider() -> str:
    """Current LLM provider: 'openai', 'xai', or 'local'."""
    prov = str(_merged_config().get("llm_provider") or "openai").strip().lower()
    if prov not in _PROVIDERS:
        _LOG.warning("Invalid llm_provider %r; falling back to openai", prov)
        return "openai"
    return prov


def set_llm_provider(provider: str) -> None:
    """Set LLM provider; writes prometheus-config.yaml."""
    p = (provider or "").strip().lower()
    if p not in _PROVIDERS:
        raise ValueError("provider must be 'openai', 'xai', or 'local'")
    CONFIG_YAML.parent.mkdir(parents=True, exist_ok=True)
    raw: dict[str, Any] = {}
    yml = _yaml_to_load()
    if yml is not None:
        with yml.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    raw["llm_provider"] = p
    _write_merged_yaml(raw)


def _key_from_store(name: str) -> str:
    try:
        from auth.key_store import get_key

        return get_key(name)
    except Exception:
        return ""


def get_openai_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "").strip().strip('"') or _key_from_store("OPENAI_API_KEY")
    if key:
        os.environ["OPENAI_API_KEY"] = key
        return key
    raise ValueError("Add an API key in Settings, or download a local model, before chatting.")


def get_xai_api_key() -> str:
    key = (
        os.environ.get("xAI_API_KEY") or os.environ.get("XAI_API_KEY") or ""
    ).strip().strip('"') or _key_from_store("XAI_API_KEY")
    if key:
        os.environ["XAI_API_KEY"] = key
        return key
    raise ValueError("Add an API key in Settings, or download a local model, before chatting.")


def get_llm_api_key() -> str:
    """API key for the current LLM provider. Local models do not need a key."""
    p = get_llm_provider()
    if p == "local":
        return "local"
    if p == "xai":
        return get_xai_api_key()
    return get_openai_api_key()


def get_local_model_id() -> str:
    mid = (_merged_config().get("models") or {}).get("local_model_id")
    return str(mid or "").strip()


def set_local_model_id(model_id: str) -> None:
    raw: dict[str, Any] = {}
    yml = _yaml_to_load()
    if yml is not None:
        with yml.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    models = dict(raw.get("models") or {})
    models["local_model_id"] = (model_id or "").strip() or None
    raw["models"] = models
    _write_merged_yaml(raw)


def _load_raw_for_write() -> dict[str, Any]:
    return dict(_load_raw_user_config())


def _write_merged_yaml(raw: dict[str, Any]) -> None:
    with _WRITE_LOCK:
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
        if p.exists():
            s = p.read_text(encoding="utf-8").strip()
            if s:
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
        try:
            out[k] = max(64, min(32_000, int(raw.get(k, fallback))))
        except (TypeError, ValueError):
            out[k] = int(fallback)
    return out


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
        return env or str(models.get("routing_xai") or "grok-4-1-fast-non-reasoning")
    if p == "local":
        return str(models.get("local_model_id") or "local")
    env = (os.environ.get("OPENAI_ROUTING_MODEL") or "").strip()
    return env or str(models.get("routing_openai") or "gpt-5-mini")


_AUTONOMY_LEVELS = ("recommend", "draft", "low_risk_auto", "gated", "limited_auto")


def get_autonomy_level() -> str:
    v = str(_merged_config().get("autonomy") or "gated").strip().lower()
    if v not in _AUTONOMY_LEVELS:
        _LOG.warning("Invalid autonomy %r; falling back to gated", v)
        return "gated"
    return v


def set_autonomy_level(level: str) -> None:
    v = (level or "").strip().lower()
    if v not in _AUTONOMY_LEVELS:
        raise ValueError(f"autonomy must be one of {_AUTONOMY_LEVELS}")
    raw: dict[str, Any] = {}
    yml = _yaml_to_load()
    if yml is not None:
        with yml.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    raw["autonomy"] = v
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
    raw: dict[str, Any] = {}
    yml = _yaml_to_load()
    if yml is not None:
        with yml.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    raw["shell_enabled"] = bool(enabled)
    _write_merged_yaml(raw)
    return bool(enabled)


def set_desktop_armed(armed: bool) -> None:
    raw: dict[str, Any] = {}
    yml = _yaml_to_load()
    if yml is not None:
        with yml.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    raw["desktop_armed"] = bool(armed)
    _write_merged_yaml(raw)
    os.environ["PROMETHEUS_DESKTOP_ARMED"] = "1" if armed else "0"


def get_workspace_root() -> str:
    raw = (_merged_config().get("workspace_root") or "").strip()
    if raw:
        return raw
    marker = data_root() / "prometheus-workspace-root.txt"
    if marker.exists():
        return marker.read_text(encoding="utf-8").strip()
    return ""


def set_workspace_root(path: str) -> None:
    p = (path or "").strip()
    raw: dict[str, Any] = {}
    yml = _yaml_to_load()
    if yml is not None:
        with yml.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    raw["workspace_root"] = p or None
    _write_merged_yaml(raw)
    marker = data_root() / "prometheus-workspace-root.txt"
    if p:
        marker.write_text(p, encoding="utf-8")
    elif marker.exists():
        marker.unlink()


def api_keys_status() -> dict[str, bool]:
    openai_set = bool((os.environ.get("OPENAI_API_KEY") or "").strip() or _key_from_store("OPENAI_API_KEY"))
    xai_set = bool(
        (os.environ.get("xAI_API_KEY") or os.environ.get("XAI_API_KEY") or "").strip()
        or _key_from_store("XAI_API_KEY")
    )
    return {
        "openai_set": openai_set,
        "xai_set": xai_set,
    }


_RUN_MODES = ("ask", "plan", "draft", "agent", "architect")


def get_editor_model() -> str:
    """Model for the editor pass. Empty until the user names one that is not the architect model."""
    env = (os.environ.get("PROMETHEUS_EDITOR_MODEL") or "").strip()
    if env:
        return env
    models = _merged_config().get("models") or {}
    return str(models.get("editor") or "").strip()


def get_run_mode() -> str:
    v = str(_merged_config().get("run_mode") or "ask").strip().lower()
    if v not in _RUN_MODES:
        _LOG.warning("Invalid run_mode %r; falling back to ask", v)
        return "ask"
    return v


def set_run_mode(mode: str) -> str:
    v = (mode or "").strip().lower()
    if v not in _RUN_MODES:
        raise ValueError(f"run_mode must be one of {_RUN_MODES}")
    raw = _load_raw_for_write()
    raw["run_mode"] = v
    _write_merged_yaml(raw)
    return v


def get_spend_limits() -> dict[str, int]:
    spend = _merged_config().get("spend") or {}
    try:
        cap = max(1000, min(2_000_000, int(spend.get("max_tokens_per_run") or 80000)))
    except (TypeError, ValueError):
        cap = 80000
    try:
        warn = max(500, min(cap, int(spend.get("warn_tokens") or cap // 2)))
    except (TypeError, ValueError):
        warn = cap // 2
    return {"max_tokens_per_run": cap, "warn_tokens": warn}


def set_spend_limits(*, max_tokens_per_run: int | None = None, warn_tokens: int | None = None) -> dict[str, int]:
    cur = get_spend_limits()
    if max_tokens_per_run is not None:
        cur["max_tokens_per_run"] = max(1000, min(2_000_000, int(max_tokens_per_run)))
    if warn_tokens is not None:
        cur["warn_tokens"] = max(500, min(cur["max_tokens_per_run"], int(warn_tokens)))
    raw = _load_raw_for_write()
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
    raw["quiet_hours"] = cur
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


def write_api_keys(*, openai_key: str | None = None, xai_key: str | None = None) -> None:
    """Persist keys in the encrypted store. A checkout `.env` is dev-only and is not user data."""
    env_path = None if is_packaged() else _REPO_ROOT / ".env"
    existing: dict[str, str] = {}
    comments: list[str] = []
    if env_path is not None and env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                comments.append(line)
                continue
            if "=" not in line:
                comments.append(line)
                continue
            k, _, v = line.partition("=")
            existing[k.strip()] = v.strip().strip('"').strip("'")
    sealed_openai = openai_key
    sealed_xai = xai_key
    if openai_key is not None:
        val = openai_key.strip()
        if "\n" in val or "\r" in val:
            raise ValueError("API key must not contain newlines")
        existing.pop("OPENAI_API_KEY", None)
        if val:
            os.environ["OPENAI_API_KEY"] = val
        else:
            os.environ.pop("OPENAI_API_KEY", None)
    if xai_key is not None:
        val = xai_key.strip()
        if "\n" in val or "\r" in val:
            raise ValueError("API key must not contain newlines")
        existing.pop("xAI_API_KEY", None)
        existing.pop("XAI_API_KEY", None)
        if val:
            os.environ["XAI_API_KEY"] = val
            os.environ.pop("xAI_API_KEY", None)
        else:
            os.environ.pop("XAI_API_KEY", None)
            os.environ.pop("xAI_API_KEY", None)
    if sealed_openai is None and existing.get("OPENAI_API_KEY"):
        sealed_openai = existing.get("OPENAI_API_KEY")
    if sealed_xai is None and (existing.get("XAI_API_KEY") or existing.get("xAI_API_KEY")):
        sealed_xai = existing.get("XAI_API_KEY") or existing.get("xAI_API_KEY")
    sealed_ok = False
    try:
        from auth.key_store import set_keys

        set_keys(openai=sealed_openai, xai=sealed_xai)
        sealed_ok = True
    except Exception as exc:
        _LOG.warning("encrypted key store write failed: %s", exc)
        if sealed_openai:
            existing["OPENAI_API_KEY"] = sealed_openai.strip()
        if sealed_xai:
            existing["XAI_API_KEY"] = sealed_xai.strip()
    if env_path is None:
        if not sealed_ok:
            raise RuntimeError("Could not store API keys")
        return
    lines = list(comments)
    for k, v in existing.items():
        if not v:
            continue
        if sealed_ok and k in ("OPENAI_API_KEY", "XAI_API_KEY", "xAI_API_KEY"):
            continue
        safe = v.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{k}="{safe}"')
    env_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass
