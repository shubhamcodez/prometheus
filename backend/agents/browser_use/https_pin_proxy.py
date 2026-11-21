"""Local CONNECT proxy that dials only pre-validated public IPs (F24 HTTPS TOCTOU).

Playwright cannot rewrite an HTTPS URL to an IP while keeping certificate
verification against the original hostname. This proxy closes that gap:

1. The route handler resolves once and stores ``hostname → public IP``.
2. Chromium keeps the hostname (TLS / SNI / cert validation stay on).
3. Chromium's CONNECT goes through this loopback proxy, which dials the pinned
   IP — a later DNS rebind cannot move the TCP connection to a private address.

Not an OS network sandbox. In-repo live NET-* with a loopback dial oracle is
covered by ``tests.test_f24_live_net_matrix``. Wave42 closes the in-repo
**public hostile DNS deny synthetic** (loopback UDP nameserver → classify /
continue / CONNECT refuse) via ``hostile_dns_synthetic``; real internet
hostile DNS and Chromium/system resolver hijack remain out of scope.
"""
from __future__ import annotations

import ipaddress
import select
import socket
import threading
from typing import Callable


def _normalize_host(host: str) -> str:
    text = (host or "").strip().lower().rstrip(".")
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return text.split("%", 1)[0]


class HttpsPinTable:
    """Thread-safe map of hostname (or IP literal) → validated public IP."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._host_to_ip: dict[str, str] = {}

    def remember(self, host: str, ip: str) -> None:
        name = _normalize_host(host)
        address = _normalize_host(ip)
        if not name or not address:
            return
        with self._lock:
            self._host_to_ip[name] = address
            # URL-rewritten HTTP(S) continues may CONNECT to the IP literal.
            self._host_to_ip[address] = address

    def lookup(self, host: str) -> str | None:
        name = _normalize_host(host)
        if not name:
            return None
        with self._lock:
            return self._host_to_ip.get(name)

    def clear(self) -> None:
        with self._lock:
            self._host_to_ip.clear()


def _is_blocked_ip(raw: str) -> bool:
    try:
        from tools.web_research import _blocked_address

        return bool(_blocked_address(ipaddress.ip_address(_normalize_host(raw))))
    except Exception:
        return True


class HttpsPinProxy:
    """Minimal HTTP proxy: CONNECT (and absolute-form HTTP) to pinned IPs only."""

    def __init__(
        self,
        pin_table: HttpsPinTable,
        *,
        dial: Callable[[str, int], socket.socket] | None = None,
    ) -> None:
        self._pins = pin_table
        self._dial = dial or self._default_dial
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._port = 0

    @staticmethod
    def _default_dial(ip: str, port: int) -> socket.socket:
        if _is_blocked_ip(ip):
            raise OSError("blocked address")
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(20.0)
        try:
            sock.connect((ip, port))
        except Exception:
            sock.close()
            raise
        return sock

    @property
    def port(self) -> int:
        return self._port

    def server_url(self) -> str:
        if not self._port:
            raise RuntimeError("HTTPS pin proxy is not started")
        return f"http://127.0.0.1:{self._port}"

    def start(self) -> str:
        if self._sock is not None:
            return self.server_url()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(64)
        sock.settimeout(0.5)
        self._sock = sock
        self._port = int(sock.getsockname()[1])
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._serve,
            name="prometheus-https-pin-proxy",
            daemon=True,
        )
        self._thread.start()
        return self.server_url()

    def stop(self) -> None:
        self._stop.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._port = 0

    def _serve(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                client, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            worker = threading.Thread(
                target=self._handle_client,
                args=(client,),
                name="prometheus-https-pin-conn",
                daemon=True,
            )
            worker.start()

    def _handle_client(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            client.settimeout(20.0)
            first = _recv_line(client)
            if not first:
                return
            method, target, _version = _parse_request_line(first)
            _drain_headers(client)
            if method == "CONNECT":
                host, port = _split_host_port(target, default_port=443)
                ip = self._pins.lookup(host)
                if not ip or _is_blocked_ip(ip):
                    _send_raw(client, b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                    return
                try:
                    upstream = self._dial(ip, port)
                except OSError:
                    _send_raw(client, b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
                    return
                _send_raw(client, b"HTTP/1.1 200 Connection Established\r\n\r\n")
                _tunnel(client, upstream)
                return
            # Absolute-form HTTP (rare for our HTTPS-focused path; fail closed
            # unless the URL host is already pinned).
            if not target.startswith("http://"):
                _send_raw(client, b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                return
            from urllib.parse import urlparse

            parsed = urlparse(target)
            host = parsed.hostname or ""
            port = parsed.port or 80
            ip = self._pins.lookup(host)
            if not ip or _is_blocked_ip(ip):
                _send_raw(client, b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                return
            try:
                upstream = self._dial(ip, port)
            except OSError:
                _send_raw(client, b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
                return
            # Rebuild a relative request for the origin server.
            path = parsed.path or "/"
            if parsed.query:
                path = f"{path}?{parsed.query}"
            head = f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n"
            upstream.sendall(head.encode("ascii", errors="ignore"))
            _tunnel(client, upstream)
        except Exception:
            return
        finally:
            try:
                client.close()
            except Exception:
                pass
            if upstream is not None:
                try:
                    upstream.close()
                except Exception:
                    pass


def _recv_line(sock: socket.socket) -> str:
    buf = bytearray()
    while len(buf) < 8192:
        chunk = sock.recv(1)
        if not chunk:
            break
        buf.extend(chunk)
        if buf.endswith(b"\n"):
            break
    return buf.decode("latin-1", errors="ignore").strip()


def _drain_headers(sock: socket.socket) -> None:
    while True:
        line = _recv_line(sock)
        if line == "":
            return


def _parse_request_line(line: str) -> tuple[str, str, str]:
    parts = line.split()
    if len(parts) < 2:
        return "", "", ""
    method = parts[0].upper()
    target = parts[1]
    version = parts[2] if len(parts) > 2 else "HTTP/1.1"
    return method, target, version


def _split_host_port(target: str, *, default_port: int) -> tuple[str, int]:
    text = (target or "").strip()
    if text.startswith("["):
        end = text.find("]")
        if end > 0:
            host = text[1:end]
            rest = text[end + 1 :]
            if rest.startswith(":") and rest[1:].isdigit():
                return host, int(rest[1:])
            return host, default_port
    if text.count(":") == 1:
        host, _, port_s = text.partition(":")
        if port_s.isdigit():
            return host, int(port_s)
    return text, default_port


def _send_raw(sock: socket.socket, data: bytes) -> None:
    try:
        sock.sendall(data)
    except OSError:
        return


def _tunnel(a: socket.socket, b: socket.socket) -> None:
    sockets = [a, b]
    try:
        a.settimeout(None)
        b.settimeout(None)
    except Exception:
        pass
    while True:
        try:
            readable, _, errored = select.select(sockets, [], sockets, 60.0)
        except Exception:
            return
        if errored or not readable:
            return
        for src in readable:
            dst = b if src is a else a
            try:
                data = src.recv(65536)
            except OSError:
                return
            if not data:
                return
            try:
                dst.sendall(data)
            except OSError:
                return
