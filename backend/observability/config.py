"""Paths for observability data (traces, evals, optimization).

Writes go to prometheus-observability.
"""
from __future__ import annotations

from pathlib import Path


def _root() -> Path:
    try:
        from config import data_root

        return data_root()
    except Exception:
        return Path(__file__).resolve().parent.parent.parent


def obs_dir() -> Path:
    return _root() / "prometheus-observability"


def _bind() -> None:
    global OBS_DIR, TRACES_DIR, EVALS_DIR, OPT_DIR
    OBS_DIR = obs_dir()
    TRACES_DIR = OBS_DIR / "traces"
    EVALS_DIR = OBS_DIR / "evals"
    OPT_DIR = OBS_DIR / "optimization"


OBS_DIR = obs_dir()
TRACES_DIR = OBS_DIR / "traces"
EVALS_DIR = OBS_DIR / "evals"
OPT_DIR = OBS_DIR / "optimization"
_DIRS_READY: str | None = None
_JSON_SNAPSHOT_MAX = 1_000_000
_JSONL_LINE_MAX = 64_000


def ensure_dirs() -> None:
    """Create observability folders once per data directory."""
    global _DIRS_READY
    _bind()
    key = str(OBS_DIR)
    if _DIRS_READY == key:
        return
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    EVALS_DIR.mkdir(parents=True, exist_ok=True)
    OPT_DIR.mkdir(parents=True, exist_ok=True)
    (OBS_DIR / "logs").mkdir(parents=True, exist_ok=True)
    _DIRS_READY = key


def _tail_lines(path: Path, max_lines: int) -> list[str]:
    try:
        size = path.stat().st_size
    except OSError:
        return []
    if size <= 0:
        return []
    take = min(size, max(max_lines, 1) * 900)
    try:
        with path.open("rb") as fh:
            if size > take:
                fh.seek(-take, 2)
            data = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    lines = data.splitlines()
    if size > take and lines:
        lines = lines[1:]
    return lines[-max_lines:]


def read_jsonl_records(*relative: str, limit: int = 200) -> list[dict]:
    """Tail Prometheus jsonl, oldest first, then clip to limit."""
    import json

    rows: list[dict] = []
    want = max(limit * 4, 200)
    for path in jsonl_read_paths(*relative):
        if not path.exists():
            continue
        for line in _tail_lines(path, want):
            line = line.strip()
            if not line or len(line) > _JSONL_LINE_MAX:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            try:
                from .secure_persist import decode_line_obj, is_sealed_envelope

                if is_sealed_envelope(rec):
                    opened = decode_line_obj(rec)
                    if isinstance(opened, dict):
                        rows.append(opened)
                    continue
            except Exception:
                pass
            rows.append(rec)
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    return rows[-max(1, limit) :]


def jsonl_read_paths(*relative: str) -> list[Path]:
    """Path of a jsonl file under prometheus-observability."""
    return [obs_dir() / Path(*relative)]
