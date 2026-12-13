from __future__ import annotations

import os
import hashlib
import re
import sys
from pathlib import Path

APP_NAME = "finetuner"
DEFAULT_MODEL_ID = "Qwen/Qwen3-0.6B"

# Open-source small instruct models pre-loaded for new projects.
DEFAULT_MODELS: list[tuple[str, str]] = [
    ("Qwen3-0.6B", "Qwen/Qwen3-0.6B"),
    ("Qwen2.5-0.5B-Instruct", "Qwen/Qwen2.5-0.5B-Instruct"),
]


def project_root() -> Path:
    """Repo root in source checkouts; install directory when frozen."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def app_data_dir() -> Path:
    """Settings / legacy AppData home (config.json, etc.)."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("USERPROFILE", str(Path.home()))
    path = Path(base) / ".finetuner"
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    """Root for downloaded models, finetune runs, and caches.

    Defaults to the project folder so weights live next to the code.
    Override with FINETUNER_DATA_DIR or FINETUNER_HOME.
    """
    override = os.environ.get("FINETUNER_DATA_DIR") or os.environ.get("FINETUNER_HOME")
    if override:
        path = Path(override).expanduser().resolve()
    else:
        path = project_root()
    path.mkdir(parents=True, exist_ok=True)
    return path


def models_dir() -> Path:
    path = data_dir() / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def runs_dir() -> Path:
    path = data_dir() / "runs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir() -> Path:
    path = data_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def configure_hf_cache() -> Path:
    """Point Hugging Face Hub/transformers caches at the project cache dir."""
    root = cache_dir() / "huggingface"
    root.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(root))
    os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(root / "hub"))
    os.environ.setdefault("TRANSFORMERS_CACHE", str(root / "transformers"))
    return root


def config_path() -> Path:
    return app_data_dir() / "config.json"


def repo_slug(repo_id: str) -> str:
    return safe_component(repo_id.replace("/", "__"))


def safe_component(value: str, max_length: int = 80) -> str:
    """Turn an untrusted display name/model id into one non-traversing path component."""
    original = str(value).strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", original).strip(" ._")
    cleaned = cleaned or "item"
    if cleaned in {".", ".."} or cleaned.upper() in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        cleaned = f"item_{cleaned.lower().strip('.')}"
    digest = hashlib.sha256(original.encode("utf-8")).hexdigest()[:10]
    return f"{cleaned[:max_length]}--{digest}"


def model_download_path(repo_id: str) -> Path:
    return models_dir() / repo_slug(repo_id)


def bundled_assets_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets"
    return Path(__file__).resolve().parents[2] / "assets"


def logo_path() -> Path:
    bundled = bundled_assets_dir() / "inferna-logo.png"
    if bundled.exists():
        return bundled
    return Path(__file__).resolve().parents[2] / "inferna-logo.png"


def icon_path() -> Path:
    assets = bundled_assets_dir()
    for name in ("icon.ico", "inferna-icon.png"):
        candidate = assets / name
        if candidate.exists():
            return candidate
    return logo_path()


def sample_dataset_path() -> Path:
    return bundled_assets_dir() / "sample_sft.jsonl"
