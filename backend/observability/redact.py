"""Redact secrets and obvious PII before traces, spans, or structured logs hit disk."""
from __future__ import annotations

import re

_KEY_LINE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|token|authorization|bearer)\b([\"']?\s*[:=]\s*)([^\s,;]{6,})",
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+=/]{8,}")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_SK = re.compile(r"\b(?:sk|xai)-[A-Za-z0-9]{12,}\b")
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
_SECRET_KEY = re.compile(
    r"(?i)(?:^|[_.\-])(?:api[_-]?key|client[_-]?secret|secret|password|authorization|bearer|"
    r"access[_-]?token|refresh[_-]?token|id[_-]?token|token)$"
)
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
