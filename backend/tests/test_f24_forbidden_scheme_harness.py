"""F24 Wave27/28: file:// / FORBIDDEN_SCHEME harness + HTTPS TOCTOU honesty.

Master Spec NET-13: prohibited schemes never execute. Residual docs prefer honest
policy-denial tests over requiring ``file://`` fixture navigation success.

Wave28: default HTTPS without a pin table aborts (fail closed). Product sessions
register pins and dial via CONNECT proxy (see ``test_https_pin_proxy``).

Does **not** claim: OS network sandbox, live NET-* matrix against a public host,
installer Chromium, or leap/Actions Go.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class F24ForbiddenSchemeUnitTests(unittest.TestCase):
    def test_classifier_and_pin_refuse_file_and_siblings(self):
        from tools.web_research import EGRESS_FORBIDDEN_SCHEME, classify_browser_egress, pinned_browser_continue

        for url in (
            "file:///etc/passwd",
            "file:///C:/Windows/win.ini",
            "FILE:///tmp/x",
            "javascript:alert(1)",
            "ws://example.com/socket",
            "wss://example.com/socket",
        ):
            self.assertEqual(classify_browser_egress(url), EGRESS_FORBIDDEN_SCHEME, url)
            self.assertIsNone(pinned_browser_continue(url), url)

    def test_navigation_url_refuses_file(self):
        from agents.browser_use.actions import navigation_url

        self.assertIsNone(navigation_url("file:///C:/secret.txt"))
        self.assertIsNone(navigation_url("file:///etc/passwd"))
        fixture = (
            Path(__file__).resolve().parents[1]
            / "agents"
            / "browser_use"
            / "fixtures"
            / "gate.html"
        )
        if fixture.is_file():
            self.assertIsNone(navigation_url(fixture.as_uri()))

    def test_apply_actions_goto_refuses_file(self):
        from agents.browser_use.actions import apply_actions
        from agents.browser_use.snapshot import PageSnapshot

        class Page:
            def __init__(self):
                self.version = 1
                self.opened = ""

            def snapshot(self):
                return PageSnapshot(self.version, "about:blank", "Blank", [])

            def goto(self, url):
                self.opened = url
                self.version += 1
                return f"Opened {url}"

        page = Page()
        refused = apply_actions(
            page, [{"action": "goto", "url": "file:///C:/secret.txt", "version": 1}]
        )
        self.assertEqual(refused[0], "Refusing that URL")
        self.assertEqual(page.opened, "")

    def test_route_handler_aborts_file_scheme(self):
        from agents.browser_use import playwright_session as ps

        aborted: list[str] = []

        class FakeRequest:
            def __init__(self, url: str, resource_type: str = "document"):
                self.url = url
                self.resource_type = resource_type
                self.headers = {}

        class FakeRoute:
            def __init__(self, url: str):
                self.request = FakeRequest(url)

            def abort(self):
                aborted.append(self.request.url)

            def continue_(self, **_kwargs):
                raise AssertionError("file: must not continue")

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

        with (
            patch.object(ps, "_SHARED_BROWSER", FakeBrowser()),
            patch.object(ps, "_SHARED_PW", object()),
            patch.object(ps, "_SHARED_HEADLESS", True),
            patch.object(ps.PlaywrightSession, "_arm", lambda self, page: None),
        ):
            session = ps.PlaywrightSession(headless=True)
            try:
                session._context._handler(FakeRoute("file:///C:/secret.txt"))
            finally:
                session.close()

        self.assertIn("file:///C:/secret.txt", aborted)

    def test_default_https_without_pin_table_aborts_toctou_honesty(self):
        """Fail closed: TLS-on HTTPS without CONNECT pin table must abort (no TOCTOU)."""
        import socket

        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            os.environ.pop("PROMETHEUS_BROWSER_HTTPS_IP_PIN", None)
            with patch("tools.web_research.socket.getaddrinfo", public):
                self.assertIsNone(pinned_browser_continue("https://shop.example/page"))

    def test_default_https_with_pin_table_registers_hostname_continue(self):
        """Product path: register checked IP, keep hostname (proxy dials the pin)."""
        import socket

        from agents.browser_use.https_pin_proxy import HttpsPinTable
        from tools.web_research import pinned_browser_continue

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        pins = HttpsPinTable()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS", None)
            with patch("tools.web_research.socket.getaddrinfo", public):
                pinned = pinned_browser_continue(
                    "https://shop.example/page", pin_table=pins
                )
        self.assertEqual(pinned, ("", {}))
        self.assertEqual(pins.lookup("shop.example"), "8.8.8.8")


@unittest.skipUnless(
    os.environ.get("PROMETHEUS_BROWSER_PIN_SMOKE", "1").strip().lower()
    not in {"0", "false", "no", "off"},
    "Set PROMETHEUS_BROWSER_PIN_SMOKE=0 to skip live Chromium F24 harness",
)
class F24ForbiddenSchemeLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise unittest.SkipTest(f"Playwright missing: {exc}") from exc
        pw = sync_playwright().start()
        try:
            exe = Path(pw.chromium.executable_path)
            if not exe.is_file():
                raise unittest.SkipTest(
                    "Playwright Chromium missing; run: poetry run playwright install chromium"
                )
            cls._exe = exe
        finally:
            try:
                pw.stop()
            except Exception:
                pass

    def test_goto_file_refuses_before_navigation(self):
        from agents.browser_use.playwright_session import PlaywrightSession, close_shared_browser

        fixture = (
            Path(__file__).resolve().parents[1]
            / "agents"
            / "browser_use"
            / "fixtures"
            / "gate.html"
        )
        if not fixture.is_file():
            self.skipTest("gate.html fixture missing")
        try:
            close_shared_browser()
        except Exception:
            pass
        session = PlaywrightSession(headless=True)
        try:
            result = session.goto(fixture.as_uri())
            self.assertEqual(result, "Refusing that URL")
        finally:
            session.close()
            try:
                close_shared_browser()
            except Exception:
                pass

    def test_open_fixture_loads_gate_without_file_scheme(self):
        from agents.browser_use.playwright_session import (
            BROWSER_FIXTURE_ORIGIN,
            PlaywrightSession,
            close_shared_browser,
        )

        fixture = (
            Path(__file__).resolve().parents[1]
            / "agents"
            / "browser_use"
            / "fixtures"
            / "gate.html"
        )
        if not fixture.is_file():
            self.skipTest("gate.html fixture missing")
        try:
            close_shared_browser()
        except Exception:
            pass
        session = PlaywrightSession(headless=True)
        try:
            opened = session.open_fixture(fixture)
            self.assertIn("Opened", opened)
            self.assertTrue(session.page_url().startswith(BROWSER_FIXTURE_ORIGIN))
            self.assertNotIn("file:", session.page_url().lower())
            self.assertIn("Find a gate", session.body_text())
            # Production classifier still forbids file: even with Chromium up.
            from tools.web_research import EGRESS_FORBIDDEN_SCHEME, classify_browser_egress

            self.assertEqual(
                classify_browser_egress(fixture.as_uri()),
                EGRESS_FORBIDDEN_SCHEME,
            )
        finally:
            session.close()
            try:
                close_shared_browser()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
