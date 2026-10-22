"""Dev-only voice session log. No tokens, no audio, off in a packaged install."""
from __future__ import annotations

import json
import os
import re
import time
from collections import deque
from pathlib import Path
from typing import Any

_SID = re.compile(r"^[a-z0-9]{4,64}$")
_SECRET = re.compile(r"token|secret|authorization|api[_-]?key|password", re.I)
_AUDIO_TYPES = frozenset(
    {
        "response.output_audio.delta",
        "response.audio.delta",
        "input_audio_buffer.append",
    }
)
_MAX_LINE = 16_000
_MAX_ENTRIES = 500
_SUMMARY_TAIL = 25
_SUMMARY_MARKS = 40
_SUMMARY_AUDIO = 20
_SUMMARY_LINE_MAX = 20_000
_SUMMARY_KINDS = frozenset(
    {"start", "token.ok", "mic.ok", "env", "ws.open", "ws.close", "server.token", "stop", "error"}
)
_SUMMARY_AUDIO_KINDS = frozenset({"audio.out.first", "audio.out", "audio.in"})


def voice_log_enabled() -> bool:
    if os.environ.get("VOICE_LOG") == "1":
        return True
    try:
        from config import is_packaged

        return not is_packaged()
    except Exception:
        return False


def voice_log_dir() -> Path:
    from config import data_root

    return data_root() / "voice-logs"


def _redact(value: Any, depth: int = 0) -> Any:
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if isinstance(value, str):
        if len(value) > 400:
            return value[:400] + f"…[{len(value)} chars]"
        return value
    if depth >= 4:
        return "[depth]"
    if isinstance(value, list):
        cut = [_redact(item, depth + 1) for item in value[:50]]
        if len(value) > 50:
            cut.append(f"…[{len(value)} items]")
        return cut
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        event_type = value.get("type") if isinstance(value.get("type"), str) else ""
        if event_type in _AUDIO_TYPES:
            raw = value.get("delta") or value.get("audio") or ""
            if isinstance(raw, str):
                pad = 2 if raw.endswith("==") else 1 if raw.endswith("=") else 0
                nbytes = max(0, (len(raw) * 3) // 4 - pad)
            else:
                nbytes = 0
            return {"type": event_type, "bytes": nbytes}
        for key, item in value.items():
            if _SECRET.search(str(key)):
                continue
            out[str(key)] = _redact(item, depth + 1)
        return out
    return str(value)[:400]


def accept_voice_log(session_id: Any, entries: Any) -> int:
    """Return the HTTP status for one log post. 204 writes the file."""
    if not voice_log_enabled():
        return 404
    if not isinstance(session_id, str) or not _SID.fullmatch(session_id):
        return 400
    if not isinstance(entries, list):
        return 400
    directory = voice_log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = (directory / f"{session_id}.ndjson").resolve()
    if path.parent != directory.resolve():
        return 400
    lines: list[str] = []
    for entry in entries[:_MAX_ENTRIES]:
        try:
            line = json.dumps(_redact(entry), ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            continue
        if len(line) > _MAX_LINE:
            continue
        lines.append(line)
    if lines:
        with path.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
            fh.flush()
    return 204


def append_server_voice_log(session_id: str, kind: str, fields: dict | None = None) -> None:
    """One server-side line. Swallows errors so a log never fails the voice request."""
    if not isinstance(session_id, str) or not _SID.fullmatch(session_id):
        return
    payload = {"ts": int(time.time() * 1000), "kind": kind, "src": "server"}
    if fields:
        payload.update(fields)
    try:
        accept_voice_log(session_id, [payload])
    except Exception:
        return


def summarize_voice_log(session_id: str) -> str:
    path = voice_log_dir() / f"{session_id}.ndjson"
    if not path.is_file():
        return f"no log for {session_id}"
    marks: deque[str] = deque(maxlen=_SUMMARY_MARKS)
    audio: deque[str] = deque(maxlen=_SUMMARY_AUDIO)
    tail: deque[dict] = deque(maxlen=_SUMMARY_TAIL)
    counts: dict[str, int] = {}
    total = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            while True:
                line = handle.readline(_SUMMARY_LINE_MAX)
                if not line:
                    break
                if len(line) >= _SUMMARY_LINE_MAX and not line.endswith(("\n", "\r")):
                    while True:
                        extra = handle.readline(_SUMMARY_LINE_MAX)
                        if not extra or len(extra) < _SUMMARY_LINE_MAX or extra.endswith(("\n", "\r")):
                            break
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict):
                    continue
                total += 1
                tail.append(row)
                kind = row.get("kind")
                if kind in _SUMMARY_KINDS:
                    stamp = row.get("t", row.get("ts", ""))
                    marks.append(
                        f"{stamp}ms {kind} {row.get('type') or ''} {row.get('message') or ''}".rstrip()
                    )
                elif kind == "server" and row.get("type"):
                    name = str(row["type"])
                    counts[name] = counts.get(name, 0) + 1
                elif kind in _SUMMARY_AUDIO_KINDS:
                    audio.append(json.dumps(row, ensure_ascii=False))
    except OSError:
        return f"no log for {session_id}"
    lines = [f"{path} ({total} lines)"]
    lines.extend(marks)
    if counts:
        lines.append("server events:")
        for name, n in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            lines.append(f"  {n} {name}")
    lines.extend(audio)
    if tail:
        lines.append("last 25:")
        for row in tail:
            lines.append(json.dumps(row, ensure_ascii=False))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    sid = sys.argv[1] if len(sys.argv) > 1 else ""
    print(summarize_voice_log(sid) if sid else "usage: python -m tools.voice_log <sessionId>")
