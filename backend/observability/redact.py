"""Redact secrets and obvious PII before traces, spans, or structured logs hit disk."""
from __future__ import annotations

import re
from typing import Any

_KEY_LINE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|token|authorization|bearer)\b([\"']?\s*[:=]\s*)([^\s,;]{6,})",
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+=/]{8,}")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_SK = re.compile(r"\b(?:sk|xai)-[A-Za-z0-9]{12,}\b")
_SK_ANT = re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{16,}\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")
_GITHUB = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")
_GITHUB_PAT = re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b")
_SLACK = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_GITLAB = re.compile(r"\bglpat-[A-Za-z0-9\-_]{16,}\b")
_STRIPE = re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{10,}\b")
_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,48}PRIVATE KEY-----[\s\S]{0,8000}?-----END [A-Z0-9 ]{0,48}PRIVATE KEY-----"
)
_PEM_OPEN = re.compile(r"-----BEGIN [A-Z0-9 ]{0,48}PRIVATE KEY-----[A-Za-z0-9+/=\s]{0,4000}")
_AWS = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
_QUERY_SECRET = re.compile(r"(?i)([?&](?:token|access_token|api_key|key|secret|password)=)[^&\s]+")
_URL_USERINFO = re.compile(r"(https?://)(?:[^/\s:@]*):[^/\s@]+@")
_ENV_SECRET = re.compile(
    r"(?i)\b(?:OPENAI|XAI|ANTHROPIC|DEEPSEEK|ZAI|MOONSHOT|PROMETHEUS)_API_(?:KEY|TOKEN)\s*=\s*([^\s\"']{8,})"
)
_SECRET_KEY = re.compile(
    r"(?i)(?:^|[_.\-])(?:api[_-]?key|client[_-]?secret|secret|password|authorization|bearer|"
    r"access[_-]?token|refresh[_-]?token|id[_-]?token|token)$"
)
# Undo/restore blobs stay intact so /undo is not corrupted by pattern redaction.
_RESTORE_BLOB_KEYS = frozenset(
    {"before", "after", "content", "text", "body", "original", "originals"}
)
_RESTORE_KINDS = frozenset({"overlay_turn", "workspace_write", "shell_files"})
_REDACT_LOOKAHEAD = 256


def redact_for_model(text: str, limit: int = 20000) -> str:
    """Strip secrets without the short default cap used for trace lines."""
    return redact_text(text or "", max_len=max(1, int(limit)))


def _redact_window(raw: str, max_len: int) -> str:
    """The kept text plus a short tail so a secret at the cut is still matched."""
    keep = max(1, int(max_len)) + _REDACT_LOOKAHEAD
    if len(raw) > keep:
        return raw[:keep]
    return raw


def redact_text(text: str, *, emails: bool = False, max_len: int = 4000) -> str:
    raw = _redact_window(text or "", max_len)
    raw = _URL_USERINFO.sub(r"\1", raw)
    raw = _BEARER.sub("Bearer ***", raw)
    raw = _KEY_LINE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", raw)
    raw = _ENV_SECRET.sub(lambda m: m.group(0).split("=", 1)[0] + "=***", raw)
    raw = _SK_ANT.sub("***", raw)
    raw = _SK.sub("***", raw)
    raw = _JWT.sub("[jwt]", raw)
    raw = _GITHUB.sub("[gh_token]", raw)
    raw = _GITHUB_PAT.sub("[gh_token]", raw)
    raw = _SLACK.sub("[slack_token]", raw)
    raw = _GITLAB.sub("[gl_token]", raw)
    raw = _STRIPE.sub("[stripe_key]", raw)
    raw = _PEM.sub("[private_key]", raw)
    raw = _PEM_OPEN.sub("[private_key]", raw)
    raw = _AWS.sub("[aws_key]", raw)
    raw = _QUERY_SECRET.sub(r"\1***", raw)
    if emails:
        raw = _EMAIL.sub("[email]", raw)
    if len(raw) > max_len:
        raw = raw[: max_len - 1] + "…"
    return raw


def _secret_key(key) -> bool:
    return isinstance(key, str) and _SECRET_KEY.search(key) is not None


def redact_value(value):
    if isinstance(value, str):
        return redact_text(value, max_len=2000)
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            if _secret_key(key) and item not in (None, ""):
                redacted[key] = "***"
            else:
                redacted[key] = redact_value(item)
        return redacted
    if isinstance(value, list):
        return [redact_value(item) for item in value[:40]]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value[:40])
    return value


def _redact_checkpoint_value(value: Any, *, preserve_blobs: bool) -> Any:
    """Scrub secret-named fields and patterns; optionally keep undo file blobs."""
    if isinstance(value, str):
        if preserve_blobs:
            return value
        return redact_text(value, max_len=4000)
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for key, item in value.items():
            if _secret_key(key) and item not in (None, ""):
                out[key] = "***"
                continue
            key_s = key if isinstance(key, str) else ""
            if preserve_blobs and key_s in _RESTORE_BLOB_KEYS and isinstance(item, str):
                out[key] = item
                continue
            if key_s == "files" and isinstance(item, dict):
                # shell_files: keep each label's before blob; scrub other fields.
                nested: dict[Any, Any] = {}
                for label, row in item.items():
                    if isinstance(row, dict):
                        nested[label] = _redact_checkpoint_value(row, preserve_blobs=True)
                    else:
                        nested[label] = _redact_checkpoint_value(row, preserve_blobs=False)
                out[key] = nested
                continue
            if key_s in _RESTORE_BLOB_KEYS and isinstance(item, dict):
                out[key] = _redact_checkpoint_value(item, preserve_blobs=True)
                continue
            out[key] = _redact_checkpoint_value(item, preserve_blobs=preserve_blobs)
        return out
    if isinstance(value, list):
        return [_redact_checkpoint_value(item, preserve_blobs=preserve_blobs) for item in value[:80]]
    if isinstance(value, tuple):
        return tuple(
            _redact_checkpoint_value(item, preserve_blobs=preserve_blobs) for item in value[:80]
        )
    return value


def redact_for_checkpoint(kind: str, summary: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Redact checkpoint summary and accidental secret fields before disk write.

    Restore kinds keep ``before`` / ``after`` / overlay file bodies so ``/undo``
    still works. Secret-named keys (api_key, password, …) are always stripped.
    """
    safe_summary = redact_text(summary or "", max_len=300)
    if not isinstance(payload, dict):
        return safe_summary, {}
    preserve = (kind or "") in _RESTORE_KINDS
    if preserve and (kind or "") == "overlay_turn":
        # Overlay payloads are path -> prior file text. Keep bodies; scrub secret keys only.
        safe_payload: dict[str, Any] = {}
        for key, item in payload.items():
            if _secret_key(key) and item not in (None, ""):
                safe_payload[key] = "***"
            elif isinstance(item, str):
                safe_payload[key] = item
            else:
                safe_payload[key] = _redact_checkpoint_value(item, preserve_blobs=True)
        return safe_summary, safe_payload
    return safe_summary, _redact_checkpoint_value(payload, preserve_blobs=preserve)

