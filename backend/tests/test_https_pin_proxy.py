"""F24 Wave28: HTTPS CONNECT pin proxy closes default DNS TOCTOU with TLS on.

Does **not** claim: OS network sandbox, live hostile DNS NET-* E2E, installer
Chromium, or leap/Actions Go.
"""
from __future__ import annotations

import socket
import threading
import unittest
from unittest.mock import patch

from agents.browser_use.https_pin_proxy import HttpsPinProxy, HttpsPinTable


class HttpsPinTableTests(unittest.TestCase):
    def test_remember_and_lookup_normalizes(self):
        pins = HttpsPinTable()
        pins.remember("Shop.Example.", "8.8.8.8")
        self.assertEqual(pins.lookup("shop.example"), "8.8.8.8")
        self.assertEqual(pins.lookup("8.8.8.8"), "8.8.8.8")

    def test_lookup_miss_is_none(self):
        self.assertIsNone(HttpsPinTable().lookup("missing.example"))


class HttpsPinProxyConnectTests(unittest.TestCase):
    def test_connect_dials_pinned_ip_not_rebind_target(self):
        """NET-07 class: CONNECT uses the registered public IP under simulated rebind."""
        dialed: list[tuple[str, int]] = []
        barrier = threading.Event()

        def dial(ip: str, port: int) -> socket.socket:
            dialed.append((ip, port))
            # Accept a one-shot local peer so the tunnel can establish.
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port_local = srv.getsockname()[1]

            def accept_once():
                conn, _ = srv.accept()
                conn.close()
                srv.close()

            threading.Thread(target=accept_once, daemon=True).start()
            sock = socket.create_connection(("127.0.0.1", port_local), timeout=2.0)
            barrier.set()
            return sock

        pins = HttpsPinTable()
        pins.remember("shop.example", "8.8.8.8")
        proxy = HttpsPinProxy(pins, dial=dial)
        try:
            url = proxy.start()
            host, port_s = url.rsplit(":", 1)
            self.assertEqual(host, "http://127.0.0.1")
            client = socket.create_connection(("127.0.0.1", int(port_s)), timeout=2.0)
            try:
                client.sendall(
                    b"CONNECT shop.example:443 HTTP/1.1\r\nHost: shop.example:443\r\n\r\n"
                )
                resp = b""
                while b"\r\n\r\n" not in resp and len(resp) < 4096:
                    chunk = client.recv(256)
                    if not chunk:
                        break
                    resp += chunk
            finally:
                client.close()
            self.assertTrue(resp.startswith(b"HTTP/1.1 200"), resp[:80])
            self.assertEqual(dialed, [("8.8.8.8", 443)])
        finally:
            proxy.stop()

    def test_connect_without_pin_is_forbidden(self):
        dialed: list[tuple[str, int]] = []

        def dial(ip: str, port: int) -> socket.socket:
            dialed.append((ip, port))
            raise AssertionError("must not dial")

        proxy = HttpsPinProxy(HttpsPinTable(), dial=dial)
        try:
            url = proxy.start()
            port = int(url.rsplit(":", 1)[1])
            client = socket.create_connection(("127.0.0.1", port), timeout=2.0)
            try:
                client.sendall(
                    b"CONNECT evil.example:443 HTTP/1.1\r\nHost: evil.example:443\r\n\r\n"
                )
                resp = b""
                while b"\r\n\r\n" not in resp and len(resp) < 4096:
                    chunk = client.recv(256)
                    if not chunk:
                        break
                    resp += chunk
            finally:
                client.close()
            self.assertTrue(resp.startswith(b"HTTP/1.1 403"), resp[:80])
            self.assertEqual(dialed, [])
        finally:
            proxy.stop()

    def test_connect_refuses_blocked_pin_value(self):
        dialed: list[tuple[str, int]] = []

        def dial(ip: str, port: int) -> socket.socket:
            dialed.append((ip, port))
            raise AssertionError("must not dial private")

        pins = HttpsPinTable()
        # Direct table poison: proxy must still refuse blocked addresses.
        pins.remember("shop.example", "127.0.0.1")
        proxy = HttpsPinProxy(pins, dial=dial)
        try:
            url = proxy.start()
            port = int(url.rsplit(":", 1)[1])
            client = socket.create_connection(("127.0.0.1", port), timeout=2.0)
            try:
                client.sendall(
                    b"CONNECT shop.example:443 HTTP/1.1\r\nHost: shop.example:443\r\n\r\n"
                )
                resp = b""
                while b"\r\n\r\n" not in resp and len(resp) < 4096:
                    chunk = client.recv(256)
                    if not chunk:
                        break
                    resp += chunk
            finally:
                client.close()
            self.assertTrue(resp.startswith(b"HTTP/1.1 403"), resp[:80])
            self.assertEqual(dialed, [])
        finally:
            proxy.stop()


class HttpsPinContinuePolicyTests(unittest.TestCase):
    def test_https_ip_pin_with_table_allows_hostname_continue(self):
        """With CONNECT proxy table, HTTPS_IP_PIN no longer needs ignore to proceed."""
        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))]

        pins = HttpsPinTable()
        with (
            patch.dict(
                __import__("os").environ,
                {"PROMETHEUS_BROWSER_HTTPS_IP_PIN": "1"},
                clear=False,
            ),
            patch("tools.web_research.socket.getaddrinfo", public),
        ):
            import os

            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            pinned = pinned_browser_continue(
                "https://shop.example/page", pin_table=pins
            )
        self.assertEqual(pinned, ("", {}))
        self.assertEqual(pins.lookup("shop.example"), "1.1.1.1")


if __name__ == "__main__":
    unittest.main()
