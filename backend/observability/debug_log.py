"""Terminal lines for Settings → Debugging, and a stand-in for a missing console."""
from __future__ import annotations

import errno
import json
import logging
import threading
from collections import deque
from typing import Any

from .redact import redact_text

_LOCK = threading.Lock()
_LINES: deque[dict] = deque(maxlen=400)
_NEXT = 1
_INSTALLED = False

# Polled by the terminal itself — logging these would drown real traffic.
_SKIP_ACCESS_PATHS = frozenset(
    {
        "/debug/output",
        "/health",
        "/healthz",
    }
)


def record(text: str, level: str = "INFO") -> None:
    """Append one or more terminal lines. Empty lines are dropped."""
    global _NEXT
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    with _LOCK:
        for part in raw.split("\n"):
            line = redact_text(part, max_len=2000).rstrip()
            if not line:
                continue
            _LINES.append({"id": _NEXT, "level": str(level or "INFO"), "text": line})
            _NEXT += 1


def lines_after(after: int = 0, limit: int = 200) -> list[dict]:
    cursor = int(after or 0)
    with _LOCK:
        rows = [dict(row) for row in _LINES if int(row["id"]) > cursor]
    if len(rows) > limit:
        rows = rows[-limit:]
    return rows


def skip_access_path(path: str) -> bool:
    """True for routes that should not appear as access lines."""
    raw = (path or "").split("?", 1)[0]
    normalized = raw.rstrip("/") or "/"
    skipped = {p.rstrip("/") or "/" for p in _SKIP_ACCESS_PATHS}
    return normalized in skipped


def _response_detail(response: Any) -> str:
    """Short error detail from a JSON response body, if present."""
    try:
        status = int(getattr(response, "status_code", 0) or 0)
        if status < 400:
            return ""
        body = getattr(response, "body", None)
        if not body:
            return ""
        raw = body if isinstance(body, (bytes, bytearray)) else str(body).encode("utf-8", "replace")
        if len(raw) > 4000:
            return ""
        data = json.loads(raw.decode("utf-8", "replace"))
        if isinstance(data, dict) and data.get("detail") is not None:
            return str(data.get("detail"))[:240]
        if isinstance(data, str):
            return data[:240]
    except Exception:
        return ""
    return ""


def record_access(
    method: str,
    path: str,
    status: int,
    duration_ms: float,
    *,
    client: str = "",
    detail: str = "",
) -> None:
    """One uvicorn-style HTTP access line for the debug terminal."""
    if skip_access_path(path):
        return
    meth = (method or "?").upper()
    route = path or "/"
    code = int(status or 0)
    ms = max(0, int(round(float(duration_ms or 0))))
    level = "ERROR" if code >= 400 else "INFO"
    if client:
        line = f'{client} - "{meth} {route}" {code} {ms}ms'
    else:
        line = f"{meth} {route} {code} {ms}ms"
    note = (detail or "").strip()
    if note:
        line = f"{line} — {note}"
    record(line, level)


def record_http(request: Any, response: Any, duration_ms: float) -> None:
    """Record an ASGI request/response pair when Debugging is on."""
    try:
        from config import get_debug_enabled

        if not get_debug_enabled():
            return
    except Exception:
        return
    try:
        method = getattr(request, "method", None) or "?"
        path = getattr(getattr(request, "url", None), "path", None) or "/"
        if method.upper() == "OPTIONS" or skip_access_path(path):
            return
        status = int(getattr(response, "status_code", 0) or 0)
        client = ""
        peer = getattr(request, "client", None)
        if peer is not None:
            host = getattr(peer, "host", None) or ""
            port = getattr(peer, "port", None)
            if host and port:
                client = f"{host}:{port}"
            elif host:
                client = str(host)
        record_access(
            method,
            path,
            status,
            duration_ms,
            client=client,
            detail=_response_detail(response),
        )
    except Exception:
        return


class DebugHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.name and record.name not in ("root", "prometheus"):
                short = record.name
                if short.startswith("prometheus."):
                    short = short[len("prometheus.") :]
                msg = f"{short}: {msg}"
            if record.exc_info:
                msg = f"{msg}\n{logging.Formatter().formatException(record.exc_info)}"
            record_line(msg, record.levelname)
        except Exception:
            return


def record_line(text: str, level: str) -> None:
    record(text, level)


def _attach_handler(logger_name: str, *, level: int | None = None) -> None:
    log = logging.getLogger(logger_name)
    if not any(isinstance(handler, DebugHandler) for handler in log.handlers):
        log.addHandler(DebugHandler())
    if level is not None and (log.level == logging.NOTSET or log.level > level):
        log.setLevel(level)
    elif log.level in (logging.NOTSET, logging.WARNING, logging.ERROR, logging.CRITICAL):
        log.setLevel(logging.INFO)


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _attach_handler("prometheus", level=logging.INFO)
    # ASGI server errors (startup, unhandled exceptions). Access lines come from middleware.
    _attach_handler("uvicorn.error", level=logging.INFO)
    _attach_handler("uvicorn", level=logging.INFO)
    _INSTALLED = True


class DebugStream:
    """A console stand-in. Writes do not raise when Windows has no console."""

    def __init__(self, underlying, name: str = "stderr"):
        self._underlying = underlying
        self._name = name

    def write(self, data):
        text = data if isinstance(data, str) else str(data)
        try:
            if self._underlying is not None:
                self._underlying.write(text)
        except OSError:
            pass
        return len(text)

    def flush(self):
        try:
            if self._underlying is not None:
                self._underlying.flush()
        except OSError:
            pass

    def isatty(self):
        return False

    def fileno(self):
        raise OSError(errno.EBADF, "no console")

    def readable(self):
        return False

    def writable(self):
        return True


def guard_stdio() -> None:
    """Replace a missing or broken stdout/stderr so downloads cannot crash on Errno 22."""
    import sys

    for name in ("stdout", "stderr"):
        current = getattr(sys, name, None)
        broken = current is None
        if not broken:
            try:
                current.write("")
                current.flush()
            except OSError:
                broken = True
        if broken:
            setattr(sys, name, DebugStream(None, name=name))
