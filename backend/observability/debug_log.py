"""Terminal lines for Settings → Debugging, and a stand-in for a missing console."""
from __future__ import annotations

import errno
import logging
import threading
from collections import deque

from .redact import redact_text

_LOCK = threading.Lock()
_LINES: deque[dict] = deque(maxlen=400)
_NEXT = 1
_INSTALLED = False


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


class DebugHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info:
                msg = f"{msg}\n{logging.Formatter().formatException(record.exc_info)}"
            record_line(msg, record.levelname)
        except Exception:
            return


def record_line(text: str, level: str) -> None:
    record(text, level)


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    root = logging.getLogger("prometheus")
    if not any(isinstance(handler, DebugHandler) for handler in root.handlers):
        root.addHandler(DebugHandler())
    if root.level in (logging.NOTSET, logging.WARNING, logging.ERROR, logging.CRITICAL):
        root.setLevel(logging.INFO)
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
