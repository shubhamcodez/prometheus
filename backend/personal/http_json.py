"""Small JSON HTTP helper for Bluesky and Mastodon. Callers pass the password only in the body."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
from urllib.parse import urlparse


def request_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    form: bool = False,
    timeout: int = 30,
) -> tuple[int, Any]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("That address is not allowed.")
    data = None
    hdrs = {"Accept": "application/json", "User-Agent": "Prometheus"}
    if headers:
        hdrs.update({str(key): str(value) for key, value in headers.items()})
    if payload is not None:
        if form:
            data = urllib.parse.urlencode({key: "" if value is None else str(value) for key, value in payload.items()}).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            data = json.dumps(payload).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read(1_000_000)
            status = int(res.status)
    except urllib.error.HTTPError as exc:
        raw = exc.read(20_000)
        status = int(exc.code)
    except urllib.error.URLError:
        return 0, {"error": "The network did not answer."}
    try:
        body = json.loads(raw.decode("utf-8", errors="replace") or "null")
    except json.JSONDecodeError:
        body = {"error": "The server did not return JSON."}
    return status, body
