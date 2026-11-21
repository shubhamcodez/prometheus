"""F13/F24: TLS-on, packaged browser pin, egress classifier, MCP SSRF (incl. redirects)."""
from __future__ import annotations

import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class BrowserTlsDefaultTests(unittest.TestCase):
    def test_ignore_https_errors_defaults_off(self):
        from tools.web_research import browser_ignore_https_errors

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            self.assertFalse(browser_ignore_https_errors())

    def test_ignore_https_errors_requires_explicit_flag(self):
        from tools.web_research import browser_ignore_https_errors

        with patch.dict(os.environ, {"PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS": "1"}):
            self.assertTrue(browser_ignore_https_errors())
        with patch.dict(os.environ, {"PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS": "true"}):
            self.assertTrue(browser_ignore_https_errors())
        with patch.dict(os.environ, {"PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS": "0"}):
            self.assertFalse(browser_ignore_https_errors())

    def test_playwright_context_passes_tls_default_and_blocks_service_workers(self):
        from agents.browser_use import playwright_session as ps

        captured: dict = {}

        class FakeBrowser:
            def new_context(self, **kwargs):
                captured.update(kwargs)

                class Ctx:
                    def new_page(self):
                        return object()

                    def on(self, *_a, **_k):
                        return None

                    def route(self, *_a, **_k):
                        return None

                    def close(self):
                        return None

                return Ctx()

        with (
            patch.dict(os.environ, {}, clear=False),
            patch.object(ps, "_SHARED_BROWSER", FakeBrowser()),
            patch.object(ps, "_SHARED_PW", object()),
            patch.object(ps, "_SHARED_HEADLESS", True),
            patch.object(ps.PlaywrightSession, "_arm", lambda self, page: None),
            patch.object(ps.PlaywrightSession, "_arm_public_routes", lambda self: None),
        ):
            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            session = ps.PlaywrightSession(headless=True)
            try:
                self.assertFalse(captured.get("ignore_https_errors"))
                self.assertEqual(captured.get("service_workers"), "block")
                proxy = captured.get("proxy") or {}
                self.assertTrue(str(proxy.get("server") or "").startswith("http://127.0.0.1:"))
                self.assertIsNotNone(getattr(session, "_https_pins", None))
            finally:
                session.close()


class PackagedBrowserPinTests(unittest.TestCase):
    def test_pin_manifest_lists_chromium_relative_dir(self):
        from agents.browser_use.playwright_bundle import load_playwright_pin, reset_playwright_pin_cache

        reset_playwright_pin_cache()
        pin = load_playwright_pin()
        self.assertEqual(pin.get("browser"), "chromium")
        self.assertIn("browsers/chromium", str(pin.get("relative_dir") or ""))

    def test_bundled_executable_resolved_under_data_root(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            launch_attempt_options,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "browsers" / "chromium" / ("chrome.exe" if os.name == "nt" else "chrome")
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"fake")
            found = find_bundled_browser_executable(root=root)
            self.assertEqual(found, str(exe.resolve()))
            with patch(
                "agents.browser_use.playwright_bundle.resolve_browser_executable",
                return_value=found,
            ):
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_PIN", None)
                    os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                    attempts = launch_attempt_options(headless=True)
            self.assertEqual(attempts[0].get("executable_path"), found)

    def test_env_executable_overrides_pin_dir(self):
        from agents.browser_use.playwright_bundle import reset_playwright_pin_cache, resolve_browser_executable

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / ("override.exe" if os.name == "nt" else "override")
            fake.write_bytes(b"x")
            with patch.dict(os.environ, {"PROMETHEUS_BROWSER_EXECUTABLE": str(fake)}):
                self.assertEqual(resolve_browser_executable(root=Path(tmp)), str(fake.resolve()))

    def test_empty_pin_dir_finds_nothing(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "browsers" / "chromium").mkdir(parents=True)
            self.assertIsNone(find_bundled_browser_executable(root=root))

    def test_missing_pin_dir_finds_nothing(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(find_bundled_browser_executable(root=Path(tmp)))

    def test_env_override_missing_fails_closed_no_fallback(self):
        from agents.browser_use.playwright_bundle import (
            browser_executable_override_missing,
            launch_attempt_options,
            packaged_browser_missing_message,
            require_packaged_browser_ready,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        missing = str(Path(tempfile.gettempdir()) / "prometheus-no-such-chrome-xyz")
        with patch.dict(
            os.environ,
            {
                "PROMETHEUS_BROWSER_EXECUTABLE": missing,
            },
            clear=False,
        ):
            os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_PIN", None)
            self.assertIsNotNone(browser_executable_override_missing())
            self.assertEqual(launch_attempt_options(headless=True), [])
            err = require_packaged_browser_ready()
            self.assertIsNotNone(err)
            self.assertIn("PROMETHEUS_BROWSER_EXECUTABLE", err)
            self.assertIn("fall back", packaged_browser_missing_message().lower())

    def test_require_pin_without_binary_fails_closed(self):
        from agents.browser_use.playwright_bundle import (
            launch_attempt_options,
            require_packaged_browser_ready,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                {
                    "PROMETHEUS_BROWSER_REQUIRE_PIN": "1",
                    "PROMETHEUS_DATA_DIR": tmp,
                },
                clear=False,
            ):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                with patch(
                    "agents.browser_use.playwright_bundle.find_bundled_browser_executable",
                    return_value=None,
                ):
                    self.assertEqual(launch_attempt_options(headless=True), [])
                    err = require_packaged_browser_ready(root=Path(tmp))
            self.assertIsNotNone(err)
            self.assertIn("REQUIRE_PIN", err)

    def test_require_pin_with_binary_only_uses_executable_path(self):
        from agents.browser_use.playwright_bundle import launch_attempt_options, reset_playwright_pin_cache

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / ("chrome.exe" if os.name == "nt" else "chrome")
            fake.write_bytes(b"x")
            with patch.dict(
                os.environ,
                {
                    "PROMETHEUS_BROWSER_REQUIRE_PIN": "1",
                    "PROMETHEUS_BROWSER_EXECUTABLE": str(fake),
                },
            ):
                attempts = launch_attempt_options(headless=True)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].get("executable_path"), str(fake.resolve()))
            self.assertNotIn("channel", attempts[0])


class PrivateEgressTests(unittest.TestCase):
    def test_metadata_and_private_literals_are_refused(self):
        from tools.web_research import (
            EGRESS_PRIVATE_ADDRESS,
            classify_browser_egress,
            pinned_browser_continue,
            public_web_url,
        )

        for url in (
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1/secret",
            "http://10.0.0.1/",
            "http://192.168.1.1/",
            "http://[::1]/",
            "http://[fe80::1]/",
            "http://100.64.0.1/",
        ):
            self.assertFalse(public_web_url(url), url)
            self.assertIsNone(pinned_browser_continue(url), url)
            self.assertEqual(classify_browser_egress(url), EGRESS_PRIVATE_ADDRESS, url)

    def test_https_keeps_hostname_when_tls_on_with_pin_table(self):
        from agents.browser_use.https_pin_proxy import HttpsPinTable
        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        pins = HttpsPinTable()
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("tools.web_research.socket.getaddrinfo", public),
        ):
            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            pinned = pinned_browser_continue(
                "https://shop.example/page", pin_table=pins
            )
        self.assertEqual(pinned, ("", {}))
        self.assertEqual(pins.lookup("shop.example"), "8.8.8.8")

    def test_https_without_pin_table_aborts_fail_closed(self):
        """Default HTTPS without CONNECT pin table must not leave TOCTOU open."""
        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with (
            patch.dict(os.environ, {}, clear=False),
            patch("tools.web_research.socket.getaddrinfo", public),
        ):
            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            os.environ.pop("PROMETHEUS_BROWSER_HTTPS_IP_PIN", None)
            self.assertIsNone(pinned_browser_continue("https://shop.example/page"))

    def test_https_pins_ip_only_with_dangerous_flag(self):
        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with (
            patch.dict(os.environ, {"PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS": "1"}),
            patch("tools.web_research.socket.getaddrinfo", public),
        ):
            pinned = pinned_browser_continue("https://shop.example/page")
        self.assertIsNotNone(pinned)
        url, headers = pinned
        self.assertTrue(url.startswith("https://8.8.8.8/"))
        self.assertEqual(headers.get("Host"), "shop.example")

    def test_https_ip_pin_without_ignore_aborts(self):
        """Without a pin table, HTTPS aborts (HTTPS_IP_PIN alone stays fail-closed)."""
        from tools.web_research import browser_https_ip_pin, pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with (
            patch.dict(
                os.environ,
                {"PROMETHEUS_BROWSER_HTTPS_IP_PIN": "1"},
                clear=False,
            ),
            patch("tools.web_research.socket.getaddrinfo", public),
        ):
            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            self.assertTrue(browser_https_ip_pin())
            self.assertIsNone(pinned_browser_continue("https://shop.example/page"))

    def test_https_ip_pin_with_ignore_pins(self):
        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with (
            patch.dict(
                os.environ,
                {
                    "PROMETHEUS_BROWSER_HTTPS_IP_PIN": "1",
                    "PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS": "1",
                },
            ),
            patch("tools.web_research.socket.getaddrinfo", public),
        ):
            pinned = pinned_browser_continue("https://shop.example/page")
        self.assertIsNotNone(pinned)
        url, headers = pinned
        self.assertTrue(url.startswith("https://8.8.8.8/"))
        self.assertEqual(headers.get("Host"), "shop.example")

    def test_http_still_pins_public_ip(self):
        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with patch("tools.web_research.socket.getaddrinfo", public):
            pinned = pinned_browser_continue("http://shop.example/page")
        self.assertIsNotNone(pinned)
        url, headers = pinned
        self.assertTrue(url.startswith("http://8.8.8.8/"))
        self.assertEqual(headers.get("Host"), "shop.example")

    def test_dns_rebinding_to_private_aborts_after_resolve(self):
        """Name that resolves only to a private address is refused (NET rebind class)."""
        from tools.web_research import EGRESS_PRIVATE_ADDRESS, classify_browser_egress, pinned_browser_continue

        def private_only(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", 0))]

        with patch("tools.web_research.socket.getaddrinfo", private_only):
            self.assertEqual(
                classify_browser_egress("http://shop.example/page"),
                EGRESS_PRIVATE_ADDRESS,
            )
            self.assertIsNone(pinned_browser_continue("http://shop.example/page"))
            self.assertIsNone(pinned_browser_continue("https://shop.example/page"))


class EgressClassifierMatrixTests(unittest.TestCase):
    def test_unresolved_name_is_dns_unresolved_not_private(self):
        from tools.web_research import (
            EGRESS_DNS_UNRESOLVED,
            EGRESS_PRIVATE_ADDRESS,
            classify_browser_egress,
        )

        def boom(host, *args, **kwargs):
            raise socket.gaierror(11001, "getaddrinfo failed")

        with patch("tools.web_research.socket.getaddrinfo", boom):
            reason = classify_browser_egress("http://shop.example/booking")
        self.assertEqual(reason, EGRESS_DNS_UNRESOLVED)
        self.assertNotEqual(reason, EGRESS_PRIVATE_ADDRESS)

    def test_mixed_public_and_private_answers_refuse(self):
        """Any private A/AAAA in the answer set aborts (poisoned / dual-homed DNS)."""
        from tools.web_research import EGRESS_PRIVATE_ADDRESS, classify_browser_egress, pinned_browser_continue

        def mixed(host, *args, **kwargs):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
            ]

        with patch("tools.web_research.socket.getaddrinfo", mixed):
            self.assertEqual(
                classify_browser_egress("http://shop.example/"),
                EGRESS_PRIVATE_ADDRESS,
            )
            self.assertIsNone(pinned_browser_continue("http://shop.example/"))

    def test_forbidden_schemes_and_websockets(self):
        from agents.browser_use.actions import navigation_url
        from tools.web_research import EGRESS_FORBIDDEN_SCHEME, classify_browser_egress, pinned_browser_continue

        for url in (
            "javascript:alert(1)",
            "file:///etc/passwd",
            "ws://example.com/socket",
            "wss://example.com/socket",
        ):
            self.assertEqual(classify_browser_egress(url), EGRESS_FORBIDDEN_SCHEME, url)
            self.assertIsNone(pinned_browser_continue(url), url)
        # Session goto path must refuse file: up front (not only at the route).
        self.assertIsNone(navigation_url("file:///C:/secret.txt"))
        self.assertIsNone(navigation_url("file:///etc/passwd"))

    def test_userinfo_urls_refused(self):
        from tools.web_research import EGRESS_USERINFO, classify_browser_egress

        self.assertEqual(
            classify_browser_egress("http://user:pass@example.com/"),
            EGRESS_USERINFO,
        )

    def test_redirect_hop_to_metadata_aborts_via_pin(self):
        """Independent oracle: each hop is classified; metadata Location must abort."""
        from tools.web_research import EGRESS_PRIVATE_ADDRESS, classify_browser_egress, pinned_browser_continue

        start = "http://shop.example/go"
        hop = "http://169.254.169.254/latest/meta-data/"

        def public(host, *args, **kwargs):
            if "169.254" in str(host) or str(host).startswith("169."):
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with patch("tools.web_research.socket.getaddrinfo", public):
            self.assertIsNotNone(pinned_browser_continue(start))
            self.assertEqual(classify_browser_egress(hop), EGRESS_PRIVATE_ADDRESS)
            self.assertIsNone(pinned_browser_continue(hop))

    def test_iframe_and_subresource_urls_use_same_classifier(self):
        from tools.web_research import EGRESS_PRIVATE_ADDRESS, classify_browser_egress

        # Subresource / iframe targets are the same URL policy as navigations.
        self.assertEqual(
            classify_browser_egress("http://10.0.0.9/iframe.html"),
            EGRESS_PRIVATE_ADDRESS,
        )
        self.assertEqual(
            classify_browser_egress("http://192.168.0.2/asset.js"),
            EGRESS_PRIVATE_ADDRESS,
        )

    def test_route_handler_aborts_websocket_resource_type(self):
        from agents.browser_use import playwright_session as ps

        aborted: list[str] = []
        continued: list[str] = []

        class FakeRequest:
            def __init__(self, url: str, resource_type: str = "document"):
                self.url = url
                self.resource_type = resource_type
                self.headers = {}

        class FakeRoute:
            def __init__(self, url: str, resource_type: str = "document"):
                self.request = FakeRequest(url, resource_type)

            def abort(self):
                aborted.append(self.request.url)

            def continue_(self, **_kwargs):
                continued.append(self.request.url)

        class FakeContext:
            def __init__(self):
                self._handler = None

            def route(self, _pattern, handler):
                self._handler = handler

            def new_page(self):
                return object()

            def on(self, *_a, **_k):
                return None

            def close(self):
                return None

        class FakeBrowser:
            def new_context(self, **_kwargs):
                return FakeContext()

        browser = FakeBrowser()
        with (
            patch.object(ps, "_SHARED_BROWSER", browser),
            patch.object(ps, "_SHARED_PW", object()),
            patch.object(ps, "_SHARED_HEADLESS", True),
            patch.object(ps.PlaywrightSession, "_arm", lambda self, page: None),
        ):
            session = ps.PlaywrightSession(headless=True)
            try:
                ctx = session._context
                self.assertIsNotNone(ctx._handler)
                ctx._handler(FakeRoute("wss://evil.example/ws", "websocket"))
                ctx._handler(FakeRoute("http://127.0.0.1/x", "image"))
                with patch("tools.web_research.socket.getaddrinfo") as gai:
                    gai.return_value = [
                        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))
                    ]
                    ctx._handler(FakeRoute("https://shop.example/", "document"))
            finally:
                session.close()

        self.assertIn("wss://evil.example/ws", aborted)
        self.assertIn("http://127.0.0.1/x", aborted)
        self.assertIn("https://shop.example/", continued)


class McpEgressTests(unittest.TestCase):
    def test_loopback_mcp_urls_are_allowed(self):
        from tools.web_research import mcp_http_url_allowed

        self.assertTrue(mcp_http_url_allowed("http://127.0.0.1:9/mcp"))
        self.assertTrue(mcp_http_url_allowed("http://localhost:9/mcp"))
        self.assertTrue(mcp_http_url_allowed("https://example.com/mcp"))

    def test_metadata_and_lan_mcp_urls_are_refused(self):
        from tools.web_research import mcp_http_url_allowed

        self.assertFalse(mcp_http_url_allowed("http://169.254.169.254/latest/meta-data/"))
        self.assertFalse(mcp_http_url_allowed("http://192.168.1.50/mcp"))
        self.assertFalse(mcp_http_url_allowed("http://10.0.0.5/mcp"))
        self.assertFalse(mcp_http_url_allowed("http://[fe80::1]/mcp"))
        self.assertFalse(mcp_http_url_allowed("http://user:pass@example.com/mcp"))

    def test_store_rejects_metadata_mcp_url(self):
        from plugins import store

        with tempfile.TemporaryDirectory() as tmp:
            with patch("plugins.store.data_root", return_value=Path(tmp)):
                with self.assertRaises(ValueError) as raised:
                    store.create_plugin({"name": "Meta", "url": "http://169.254.169.254/mcp"})
                self.assertIn("not allowed", str(raised.exception).lower())

    def test_mcp_json_fallback_refuses_private_host(self):
        from tools import remaining

        with self.assertRaises(RuntimeError) as raised:
            remaining._post_mcp("http://169.254.169.254/mcp", {"jsonrpc": "2.0"})
        self.assertIn("Refusing", str(raised.exception))

        with self.assertRaises(RuntimeError):
            remaining._post_mcp("http://192.168.0.2/mcp", {"jsonrpc": "2.0"})

    def test_mcp_client_refuses_private_host_before_post(self):
        from plugins import mcp_client

        with patch("plugins.mcp_client._post") as posted:
            with self.assertRaises(RuntimeError) as raised:
                mcp_client._http(
                    {"url": "http://10.1.2.3/mcp", "transport": "http"},
                    "tools/list",
                    {},
                )
            self.assertIn("Refusing", str(raised.exception))
            posted.assert_not_called()

    def test_mcp_urlopen_refuses_redirects(self):
        from tools.web_research import _McpNoRedirect

        handler = _McpNoRedirect()
        req = MagicMock()
        with self.assertRaises(RuntimeError) as raised:
            handler.redirect_request(req, None, 302, "Found", {}, "http://169.254.169.254/")
        self.assertIn("redirect", str(raised.exception).lower())

    def test_mcp_post_uses_no_redirect_opener(self):
        from plugins import mcp_client

        opened = MagicMock()
        opened.__enter__ = MagicMock(return_value=opened)
        opened.__exit__ = MagicMock(return_value=False)
        opened.read.return_value = b'{"jsonrpc":"2.0","result":{}}'
        opened.headers = {"Content-Type": "application/json"}

        with patch("tools.web_research.mcp_urlopen", return_value=opened) as opener:
            with patch("urllib.request.urlopen") as default_open:
                body, session = mcp_client._post(
                    "http://127.0.0.1:9/mcp",
                    "tools/list",
                    {},
                    "",
                    {},
                    session="",
                )
        opener.assert_called()
        default_open.assert_not_called()
        self.assertIsInstance(body, dict)


if __name__ == "__main__":
    unittest.main()
