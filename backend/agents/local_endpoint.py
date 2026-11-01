"""OpenAI-compatible local inference servers (Ollama, LM Studio, llama.cpp, …)."""
from __future__ import annotations

import ipaddress
import json
import re
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse, urlunparse

# Synthetic local_model_id when chat uses a system inference server instead of a GGUF.
EXTERNAL_MODEL_ID = "external"

_PORT_RE = re.compile(r"^\d{1,5}$")
_HOSTPORT_RE = re.compile(
    r"^(?P<host>localhost|127\.0\.0\.1|\[::1\]|::1)(?::(?P<port>\d{1,5}))?$",
    re.IGNORECASE,
)


def _is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    if h in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return bool(ipaddress.ip_address(h).is_loopback)
    except ValueError:
        return False


def normalize_endpoint(raw: str) -> str:
    """Turn a port, host:port, or URL into an OpenAI-compatible base URL ending in /v1.

    Accepts: ``11434``, ``localhost:11434``, ``http://127.0.0.1:1234``,
    ``http://localhost:11434/v1``. Only loopback hosts are allowed.
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("Enter a localhost URL or port (for example 11434 or http://127.0.0.1:1234/v1).")

    if _PORT_RE.match(text):
        port = int(text)
        if not (1 <= port <= 65535):
            raise ValueError("Port must be between 1 and 65535.")
        return f"http://127.0.0.1:{port}/v1"

    if "://" not in text:
        m = _HOSTPORT_RE.match(text)
        if not m:
            raise ValueError(
                "Use a loopback address (localhost / 127.0.0.1) or a port number only."
            )
        host = m.group("host")
        port = m.group("port") or "11434"
        if not (1 <= int(port) <= 65535):
            raise ValueError("Port must be between 1 and 65535.")
        if host.lower() in ("::1", "[::1]"):
            return f"http://[::1]:{port}/v1"
        return f"http://{host}:{port}/v1"

    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Endpoint must use http:// or https://.")
    host = parsed.hostname or ""
    if not _is_loopback_host(host):
        raise ValueError("Only localhost / 127.0.0.1 / ::1 inference servers are allowed.")
    port = parsed.port
    netloc = parsed.netloc
    if not port:
        # urlparse keeps IPv6 brackets in netloc; hostname is unbracketed.
        if host == "::1":
            netloc = "[::1]"
        elif ":" not in (parsed.netloc or ""):
            netloc = host
    path = (parsed.path or "").rstrip("/")
    if not path or path == "/":
        path = "/v1"
    elif not path.endswith("/v1"):
        path = f"{path}/v1"
    return urlunparse((parsed.scheme, netloc, path, "", "", ""))


def probe_models(base_url: str, *, timeout_sec: float = 3.0) -> list[str]:
    """List model ids from ``GET {base}/models``. Empty list if the server has none."""
    url = (base_url or "").rstrip("/") + "/models"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "Authorization": "Bearer local"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read(1_000_000)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(
            f"Could not reach {base_url}. Is Ollama, LM Studio, or another local server running?"
        ) from exc
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise RuntimeError("Server replied, but /models was not JSON.") from exc
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[str] = []
    for row in rows:
        if isinstance(row, dict):
            mid = str(row.get("id") or "").strip()
            if mid:
                out.append(mid)
    return out


def probe_endpoint(raw: str, *, model: str | None = None, timeout_sec: float = 3.0) -> dict[str, Any]:
    """Normalize, probe, and return a payload for Settings / connect."""
    base = normalize_endpoint(raw)
    models = probe_models(base, timeout_sec=timeout_sec)
    chosen = (model or "").strip()
    if not chosen:
        chosen = models[0] if models else ""
    elif models and chosen not in models:
        # Still allow a typed name (Ollama tags can lag the list briefly).
        pass
    return {
        "ok": True,
        "raw": (raw or "").strip(),
        "base_url": base,
        "model": chosen,
        "models": models,
        "ready": True,
    }
