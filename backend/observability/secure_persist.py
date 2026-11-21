"""F16 — optional encrypt-at-rest for traces/checkpoints + bounded retention.

Defaults stay plaintext (same honesty as ``PROMETHEUS_ENCRYPT_CHATS``). When
``PROMETHEUS_ENCRYPT_TRACES=1`` / ``PROMETHEUS_ENCRYPT_CHECKPOINTS=1``, disk rows
are sealed via ``auth.secret_box`` (DPAPI on Windows). Public retention fields
(``ts`` / ``created_at`` / id / summary) stay outside the box so list/prune do
not require opening every payload.

Retention: ``PROMETHEUS_TRACE_RETENTION_DAYS`` (default 30; ``0`` disables age
prune). Age prune runs on rotate and via ``prune_traces``. Checkpoint age prune
uses ``PROMETHEUS_CHECKPOINT_RETENTION_DAYS`` (default 30; ``0`` disables).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Optional

KIND_TRACE = "prometheus.trace.v1"
KIND_CHECKPOINT = "prometheus.checkpoint.v1"

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    return default


def traces_encrypted() -> bool:
    return _env_flag("PROMETHEUS_ENCRYPT_TRACES", False)


def checkpoints_encrypted() -> bool:
    return _env_flag("PROMETHEUS_ENCRYPT_CHECKPOINTS", False)


def retention_days(env_name: str, default: int = 30) -> int:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def trace_retention_days() -> int:
    return retention_days("PROMETHEUS_TRACE_RETENTION_DAYS", 30)


def checkpoint_retention_days() -> int:
    return retention_days("PROMETHEUS_CHECKPOINT_RETENTION_DAYS", 30)


def is_sealed_envelope(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and obj.get("prometheus_sealed") is True
        and isinstance(obj.get("box"), dict)
        and "blob" in (obj.get("box") or {})
    )


def wrap_record(kind: str, record: dict[str, Any], *, encrypt: bool) -> dict[str, Any]:
    """Return plaintext ``record`` or a sealed envelope with clear retention fields."""
    if not encrypt or not isinstance(record, dict):
        return record
    from auth.secret_box import seal_json

    box = seal_json(record)
    envelope: dict[str, Any] = {
        "prometheus_sealed": True,
        "kind": kind,
        "box": box,
    }
    if "ts" in record:
        envelope["ts"] = record.get("ts")
    if "created_at" in record:
        envelope["created_at"] = record.get("created_at")
    for key in ("id", "run_id", "summary"):
        if key in record:
            envelope[key] = record.get(key)
    # Checkpoint ``kind`` (shell / workspace_write / …) must not collide with envelope kind.
    if kind == KIND_CHECKPOINT and "kind" in record:
        envelope["record_kind"] = record.get("kind")
    return envelope


def unwrap_record(obj: Any) -> Optional[dict[str, Any]]:
    """Open a sealed envelope or return a plaintext dict unchanged."""
    if not isinstance(obj, dict):
        return None
    if not is_sealed_envelope(obj):
        return obj
    from auth.secret_box import open_json

    opened = open_json(obj.get("box"))
    return opened if isinstance(opened, dict) else None


def encode_line(record: dict[str, Any], *, encrypt: bool, kind: str = KIND_TRACE) -> str:
    return json.dumps(wrap_record(kind, record, encrypt=encrypt), ensure_ascii=False)


def decode_line_obj(obj: Any) -> Optional[dict[str, Any]]:
    return unwrap_record(obj)


def envelope_age_ts(obj: dict[str, Any]) -> Optional[float]:
    """Best-effort timestamp for retention without opening the box."""
    for key in ("ts", "created_at"):
        raw = obj.get(key)
        if raw is None:
            continue
        try:
            return float(raw)
        except (TypeError, ValueError):
            continue
    if is_sealed_envelope(obj):
        opened = unwrap_record(obj)
        if isinstance(opened, dict):
            for key in ("ts", "created_at"):
                raw = opened.get(key)
                if raw is None:
                    continue
                try:
                    return float(raw)
                except (TypeError, ValueError):
                    continue
    return None


def prune_jsonl_file(
    path: Path,
    *,
    max_age_days: int,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Drop lines older than ``max_age_days``. ``0`` = no age prune (no rewrite)."""
    if max_age_days <= 0:
        return {"ok": True, "skipped": True, "reason": "retention_disabled", "path": str(path)}
    if not path.is_file():
        return {"ok": True, "skipped": True, "reason": "missing", "path": str(path)}
    cutoff = float(now if now is not None else time.time()) - (max_age_days * 86400.0)
    kept: list[str] = []
    dropped = 0
    kept_n = 0
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": str(path)}
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            kept.append(line)
            kept_n += 1
            continue
        if not isinstance(obj, dict):
            kept.append(line)
            kept_n += 1
            continue
        ts = envelope_age_ts(obj)
        if ts is not None and ts < cutoff:
            dropped += 1
            continue
        kept.append(json.dumps(obj, ensure_ascii=False) if is_sealed_envelope(obj) else line)
        kept_n += 1
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        payload = ("\n".join(kept) + ("\n" if kept else "")).encode("utf-8")
        with open(tmp, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except TypeError:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "error": str(exc), "path": str(path)}
    return {
        "ok": True,
        "path": str(path),
        "kept": kept_n,
        "dropped": dropped,
        "cutoff_ts": cutoff,
        "max_age_days": max_age_days,
    }


def prune_traces(
    *,
    max_age_days: Optional[int] = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    from .config import ensure_dirs
    from .trace import TRACE_FILE, _trace_path

    ensure_dirs()
    days = trace_retention_days() if max_age_days is None else max(0, int(max_age_days))
    path = _trace_path()
    primary = prune_jsonl_file(path, max_age_days=days, now=now)
    rotated = path.with_suffix(".jsonl.1")
    secondary = prune_jsonl_file(rotated, max_age_days=days, now=now)
    return {
        "ok": bool(primary.get("ok")) and bool(secondary.get("ok")),
        "primary": primary,
        "rotated": secondary,
        "max_age_days": days,
        "file": TRACE_FILE,
    }


def prune_checkpoints(
    root: Path,
    *,
    max_age_days: Optional[int] = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    days = checkpoint_retention_days() if max_age_days is None else max(0, int(max_age_days))
    if days <= 0:
        return {"ok": True, "skipped": True, "reason": "retention_disabled", "removed": 0}
    if not root.is_dir():
        return {"ok": True, "skipped": True, "reason": "missing", "removed": 0}
    cutoff = float(now if now is not None else time.time()) - (days * 86400.0)
    removed = 0
    errors: list[str] = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        for path in folder.glob("cp_*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"{path.name}:{exc}")
                continue
            if not isinstance(data, dict):
                continue
            ts = envelope_age_ts(data)
            if ts is None or ts >= cutoff:
                continue
            try:
                path.unlink()
                removed += 1
            except OSError as exc:
                errors.append(f"{path.name}:{exc}")
    return {
        "ok": not errors,
        "removed": removed,
        "errors": errors[:12],
        "max_age_days": days,
        "cutoff_ts": cutoff,
    }
