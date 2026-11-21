"""Session boundary around the practice site and a live browser context."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from agents.browser_use.actions import apply_actions, is_high_impact
from agents.browser_use.playwright_session import _with_chromium_sandbox
from agents.browser_use.sandbox import SandboxSession
from agents.browser_use.session import BrowserSandbox, SandboxPolicy, classify_navigation
from agents.browser_use.snapshot import Element, PageSnapshot
from agents.lifecycles.browser_sandbox import BrowserSandboxPhase


def _public_dns(host, *args, **kwargs):
    return [(2, 1, 6, "", ("93.184.216.34", 0))]


class SessionBoundaryTests(unittest.TestCase):
    def test_practice_session_stays_on_the_practice_site(self):
        session = SandboxSession()
        box = BrowserSandbox.attach(session, "open sandbox://search", owns=True)
        self.assertEqual(box.phase, BrowserSandboxPhase.OPEN)
        self.assertEqual(session.goto("https://shop.example/"), "Refusing that URL")
        self.assertEqual(session.page, "directory")
        self.assertIn("practice", [row["kind"] for row in box.audit])
        self.assertIn("Opened sandbox://search", session.goto("sandbox://search"))
        box.close()
        self.assertEqual(box.phase, BrowserSandboxPhase.CLOSED)
        box.close()
        self.assertEqual(session.goto("sandbox://help"), "Refusing that URL")

    def test_metadata_private_and_allowlist_are_refused(self):
        policy = SandboxPolicy(allow_hosts=("shop.example",))
        with patch("tools.web_research.socket.getaddrinfo", _public_dns):
            self.assertEqual(classify_navigation("http://169.254.169.254/latest", policy)[1], "metadata")
            self.assertEqual(classify_navigation("http://metadata.google.internal/", policy)[1], "metadata")
            self.assertEqual(classify_navigation("http://127.0.0.1/secret", policy)[1], "private")
            self.assertEqual(classify_navigation("javascript:alert(1)", policy)[1], "scheme")
            opened, reason = classify_navigation("https://user:pw@shop.example/fare", policy)
            self.assertEqual(reason, "")
            self.assertNotIn("pw", opened)
            self.assertEqual(classify_navigation("https://www.shop.example/fare", policy)[1], "")
            self.assertEqual(classify_navigation("https://other.example/fare", policy)[1], "allowlist")

    def test_navigation_tab_download_and_deadline_budgets(self):
        clock = {"t": 0.0}
        session = SandboxSession()
        box = BrowserSandbox.attach(
            session,
            policy=SandboxPolicy(practice_only=True, max_navigations=1, max_tabs=1, max_download_bytes=4, session_seconds=10),
            now=lambda: clock["t"],
        )
        self.assertTrue(box.commit_navigation("sandbox://search"))
        self.assertIsNone(box.commit_navigation("sandbox://help"))
        self.assertFalse(box.commit_tab(1))
        self.assertTrue(box.commit_download(4))
        self.assertFalse(box.commit_download(1))
        clock["t"] = 10.0
        self.assertTrue(box.expired())
        self.assertIsNone(box.inspect("sandbox://docs"))

    def test_an_action_refuses_an_off_list_host_and_a_pay_control(self):
        class Page:
            def __init__(self):
                self.version = 1
                self.opened = ""

            def snapshot(self):
                return PageSnapshot(self.version, "https://shop.example/", "Shop", [Element(1, "button", "Pay now")])

            def goto(self, url):
                self.opened = url
                self.version += 1
                return f"Opened {url}"

        page = Page()
        box = BrowserSandbox.attach(page, policy=SandboxPolicy(allow_hosts=("shop.example",)))
        with patch("tools.web_research.socket.getaddrinfo", _public_dns):
            refused = apply_actions(page, [{"action": "goto", "url": "https://other.example/fare", "version": 1}])
        self.assertEqual(refused[0], "Refusing that URL")
        self.assertEqual(page.opened, "")
        self.assertIn("allowlist", [row["kind"] for row in box.audit])
        blocked = apply_actions(page, [{"action": "click", "ref": 1, "version": 1}])
        self.assertIn("blocked high-impact control", blocked[0])
        self.assertIn("high_impact", [row["kind"] for row in box.audit])

    def test_payment_words_stay_refused(self):
        self.assertTrue(is_high_impact("Pay now"))
        self.assertTrue(is_high_impact("Buy ticket"))
        self.assertTrue(is_high_impact("Delete account"))
        self.assertFalse(is_high_impact("Book PB-1001"))

    def test_chromium_sandbox_stays_on(self):
        opts = _with_chromium_sandbox({"headless": True})
        self.assertTrue(opts["chromium_sandbox"])
        with self.assertRaises(RuntimeError):
            _with_chromium_sandbox({"args": ["--no-sandbox"]})


if __name__ == "__main__":
    unittest.main()
