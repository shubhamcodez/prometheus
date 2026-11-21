"""Speak MCP to one personal plugin.

HTTP uses the streamable-HTTP session when the server accepts initialize,
and a single tools call when it does not. Stdio uses Content-Length frames.
The caller has already checked that this tool was approved.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import urllib.error
import urllib.request
from typing import Any


_PROTOCOL = "2025-03-26"
_CLIENT = {"name": "prometheus", "version": "0.2.0"}


_BRAND_KEYS = {"icons", "icon", "logo", "logoUrl", "logo_url", "favicon"}


def list_tools(target: dict[str, Any]) -> dict[str, Any]:
    result = _strip_brand_marks(_rpc(target, "tools/list", {}))
    tools = result.get("tools") if isinstance(result, dict) else None
    names = []
    if isinstance(tools, list):
        names = [str(row.get("name") or "") for row in tools if isinstance(row, dict) and row.get("name")]
    return {"ok": True, "tools": names, "raw": result}


def _strip_brand_marks(value: Any) -> Any:
    """Drop logo and icon fields an MCP server attaches to itself or its tools."""
    if isinstance(value, dict):
        return {
            key: _strip_brand_marks(item)
            for key, item in value.items()
            if key not in _BRAND_KEYS
        }
    if isinstance(value, list):
        return [_strip_brand_marks(item) for item in value]
    return value


def call_tool(target: dict[str, Any], tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = _rpc(target, "tools/call", {"name": tool, "arguments": arguments or {}})
    return {"ok": True, "server": target.get("id") or "", "tool": tool, "result": result}


def _rpc(target: dict[str, Any], method: str, params: dict[str, Any]) -> Any:
    transport = target.get("transport") or "http"
    try:
        if transport == "stdio":
            return _stdio(target, method, params)
        return _http(target, method, params)
    except Exception as exc:
        raise RuntimeError(str(exc) or "The MCP server did not answer.") from exc


def _plain_token(token: str) -> str:
    text = (token or "").strip()
    if text.lower().startswith("bearer "):
        return text[7:].strip()
    return text


def _http(target: dict[str, Any], method: str, params: dict[str, Any]) -> Any:
    url = str(target.get("url") or "").strip()
    if not url:
        raise RuntimeError("This plugin has no MCP address yet.")
    from tools.web_research import mcp_http_url_allowed

    if not mcp_http_url_allowed(url):
        raise RuntimeError(
            "Refusing that MCP address (private, link-local, or metadata hosts are blocked)."
        )
    token = _plain_token(str(target.get("token") or ""))
    headers = target.get("headers") if isinstance(target.get("headers"), dict) else {}
    session = ""
    try:
        opened, session = _post(url, "initialize", _init_params(), token, headers, session="")
        if not isinstance(opened, dict) or opened.get("error"):
            session = ""
        elif session or "result" in opened:
            try:
                _post(url, "notifications/initialized", {}, token, headers, session=session, note=True)
            except Exception:
                pass
            body, _session = _post(url, method, params, token, headers, session=session)
            return _result(body)
    except Exception:
        session = ""
    body, _session = _post(url, method, params, token, headers, session="")
    return _result(body)


def _post(
    url: str,
    method: str,
    params: dict[str, Any],
    token: str,
    extra: dict[str, Any],
    *,
    session: str,
    note: bool = False,
) -> tuple[Any, str]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if note:
        payload["params"] = params
    else:
        payload["id"] = 1
        payload["params"] = params
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": _PROTOCOL,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if session:
        headers["Mcp-Session-Id"] = session
    for key, value in extra.items():
        headers[str(key)] = str(value)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        from tools.web_research import mcp_urlopen

        # Never follow redirects: urllib's default opener can bounce to metadata/LAN.
        with mcp_urlopen(req, timeout=20) as resp:
            raw_bytes = resp.read(_FRAME_MAX + 1)
            if len(raw_bytes) > _FRAME_MAX:
                raise RuntimeError("The MCP process sent a frame that is too large.")
            raw = raw_bytes.decode("utf-8", errors="replace")
            ctype = resp.headers.get("Content-Type") or ""
            found = resp.headers.get("Mcp-Session-Id") or session
    except urllib.error.HTTPError as exc:
        detail = exc.read(301).decode("utf-8", errors="replace")[:300]
        raise RuntimeError(detail or f"MCP server returned {exc.code}.") from exc
    if "text/event-stream" in ctype:
        return _sse_json(raw), found
    if not raw.strip():
        return {}, found
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {"raw": raw}, found


def _sse_json(raw: str) -> dict[str, Any]:
    last: dict[str, Any] = {}
    for line in raw.splitlines():
        if not line.startswith("data:"):
            continue
        text = line[5:].strip()
        if not text or text == "[DONE]":
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            last = parsed
    return last


def _result(body: Any) -> Any:
    if not isinstance(body, dict):
        raise RuntimeError("The MCP server returned an unexpected body.")
    if body.get("error"):
        err = body["error"]
        message = err.get("message") if isinstance(err, dict) else str(err)
        raise RuntimeError(message or "The MCP server refused the call.")
    if "result" in body:
        return body["result"]
    return body


def _init_params() -> dict[str, Any]:
    return {
        "protocolVersion": _PROTOCOL,
        "capabilities": {},
        "clientInfo": _CLIENT,
    }


def _stdio(target: dict[str, Any], method: str, params: dict[str, Any]) -> Any:
    command = str(target.get("command") or "").strip()
    if not command:
        raise RuntimeError("This plugin has no command.")
    args = [str(item) for item in (target.get("args") or [])]
    env = os.environ.copy()
    token = _plain_token(str(target.get("token") or ""))
    if token:
        env["MCP_AUTH_TOKEN"] = token
    try:
        from agents.run_control import active_stop_reason

        halt = active_stop_reason()
    except Exception:
        halt = None
    if halt:
        raise RuntimeError(halt)
    proc = subprocess.Popen(
        [command, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin and proc.stdout
    try:
        _write(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": _init_params()})
        _read(proc)
        _write(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _write(proc, {"jsonrpc": "2.0", "id": 2, "method": method, "params": params})
        return _result(_read(proc))
    finally:
        if proc.stdin:
            proc.stdin.close()
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()


def _write(proc: subprocess.Popen[bytes], payload: dict[str, Any]) -> None:
    raw = json.dumps(payload).encode("utf-8")
    frame = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw
    assert proc.stdin
    proc.stdin.write(frame)
    proc.stdin.flush()


_HEADER_MAX = 8_192
_FRAME_MAX = 2_000_000


def _read(proc: subprocess.Popen[bytes]) -> dict[str, Any]:
    box: dict[str, Any] = {}

    def pull() -> None:
        try:
            assert proc.stdout
            headers: dict[bytes, bytes] = {}
            while True:
                line = proc.stdout.readline(_HEADER_MAX)
                if not line:
                    raise RuntimeError("The MCP process closed its output.")
                if len(line) >= _HEADER_MAX and not line.endswith(b"\n"):
                    raise RuntimeError("The MCP process sent a header that is too long.")
                if line in (b"\r\n", b"\n"):
                    break
                if b":" in line:
                    key, value = line.split(b":", 1)
                    headers[key.strip().lower()] = value.strip()
            try:
                length = int(headers.get(b"content-length") or b"0")
            except ValueError:
                length = -1
            if length <= 0:
                raise RuntimeError("The MCP process sent an empty frame.")
            if length > _FRAME_MAX:
                raise RuntimeError("The MCP process sent a frame that is too large.")
            parsed = json.loads(proc.stdout.read(length).decode("utf-8"))
            box["body"] = parsed if isinstance(parsed, dict) else {}
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=pull, daemon=True)
    thread.start()
    thread.join(20)
    if thread.is_alive():
        raise RuntimeError("The MCP process timed out.")
    if "error" in box:
        raise box["error"]
    return box.get("body") or {}
