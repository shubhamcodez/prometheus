"""Wave29/31 S5 — Playwright + axe a11y E2E on the launch-critical fixture.

Honest scope:
- Documented surface under ``tests/fixtures/a11y/`` (mirrors product ARIA).
- Keyboard reachability + axe serious/critical = 0 for covered flows.
- Wave31 closes additional ``keyboard_only`` flows (mode / first-run / sidecar)
  on the same fixture pattern as composer/approval.
- Does **not** claim packaged Tauri/React live E2E, NVDA/VoiceOver Go,
  claim ``a11y_e2e_flows_tested``, or Master Spec S5 Go.
  ``task_status_screen_reader`` stays automated_partial; desktop stays untested.

Requires Playwright Chromium (``poetry run playwright install chromium``).
Skip with ``PROMETHEUS_A11Y_E2E=0``.
"""
from __future__ import annotations

import http.server
import os
import socket
import threading
import unittest
from functools import partial
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "a11y"
PAGE = "launch-critical.html"


def _playwright_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False
    pw = sync_playwright().start()
    try:
        exe = Path(pw.chromium.executable_path)
        return exe.is_file()
    except Exception:
        return False
    finally:
        try:
            pw.stop()
        except Exception:
            pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _FixtureServer:
    def __init__(self, root: Path):
        self.root = root
        self.port = _free_port()
        handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        self._httpd.allow_reuse_address = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


def _axe_violations(page, *, impact_floor: set[str] | None = None) -> list[dict]:
    impact_floor = impact_floor or {"critical", "serious"}
    raw = page.evaluate(
        """async () => {
          if (typeof axe === 'undefined') return { error: 'axe missing' };
          const res = await axe.run(document, {
            runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
          });
          return {
            violations: (res.violations || []).map(v => ({
              id: v.id,
              impact: v.impact,
              help: v.help,
              nodes: (v.nodes || []).length,
            })),
          };
        }"""
    )
    if raw.get("error"):
        raise AssertionError(raw["error"])
    return [v for v in raw.get("violations") or [] if (v.get("impact") or "") in impact_floor]


@unittest.skipUnless(
    os.environ.get("PROMETHEUS_A11Y_E2E", "1").strip().lower()
    not in {"0", "false", "no", "off"},
    "Set PROMETHEUS_A11Y_E2E=0 to skip Playwright a11y E2E",
)
class S5A11yE2ETests(unittest.TestCase):
    """Independent keyboard + axe oracles on the documented launch-critical surface."""

    @classmethod
    def setUpClass(cls):
        if not (FIXTURE_DIR / PAGE).is_file():
            raise unittest.SkipTest(f"missing fixture {FIXTURE_DIR / PAGE}")
        if not (FIXTURE_DIR / "axe.min.js").is_file():
            raise unittest.SkipTest("vendored axe.min.js missing")
        if not _playwright_available():
            raise unittest.SkipTest(
                "Playwright Chromium missing; run: poetry run playwright install chromium"
            )
        from playwright.sync_api import sync_playwright

        cls._server = _FixtureServer(FIXTURE_DIR)
        cls._server.start()
        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try:
            cls._browser.close()
        except Exception:
            pass
        try:
            cls._pw.stop()
        except Exception:
            pass
        try:
            cls._server.stop()
        except Exception:
            pass

    def setUp(self):
        self.context = self._browser.new_context()
        self.page = self.context.new_page()
        self.page.goto(f"{self._server.origin}/{PAGE}", wait_until="domcontentloaded")
        self.page.wait_for_function("() => window.__a11yHarness")
        self.page.evaluate("() => window.__a11yHarness.reset()")

    def tearDown(self):
        try:
            self.context.close()
        except Exception:
            pass

    def _show(self, surface: str) -> None:
        self.page.evaluate("(id) => window.__a11yHarness.showSurface(id)", surface)

    def test_axe_critical_serious_clean_on_each_surface(self):
        for surface in ("composer", "approval", "task", "mode", "setup", "sidecar", "desktop"):
            with self.subTest(surface=surface):
                self._show(surface)
                bad = _axe_violations(self.page)
                self.assertEqual(
                    bad,
                    [],
                    f"axe critical/serious on {surface}: {bad}",
                )

    def test_composer_send_keyboard_reachability(self):
        """TC-0481-adjacent / flow composer_send_keyboard — Tab + type + Enter."""
        self._show("composer")
        # Focus first control in the composer surface (textarea).
        self.page.locator("#chat-input").focus()
        self.assertEqual(
            self.page.evaluate("() => document.activeElement && document.activeElement.id"),
            "chat-input",
        )
        self.page.keyboard.type("hello a11y")
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('send-oracle')||{}).textContent === 'sent:hello a11y'"
        )
        # Alternate path: Tab to Send and Activate.
        self.page.evaluate("() => window.__a11yHarness.reset()")
        self._show("composer")
        self.page.locator("#chat-input").focus()
        self.page.keyboard.type("via send button")
        self.page.locator("#chat-send").focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('send-oracle')||{}).textContent === 'sent:via send button'"
        )

    def test_approval_confirm_deny_keyboard(self):
        """TC-0483 / flow approval_confirm_keyboard."""
        self._show("approval")
        self.page.locator("#approval-confirm").focus()
        self.assertEqual(
            self.page.evaluate("() => document.activeElement && document.activeElement.id"),
            "approval-confirm",
        )
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('approval-oracle')||{}).textContent === 'approval:confirm'"
        )
        self.page.evaluate("() => window.__a11yHarness.reset()")
        self._show("approval")
        self.page.locator("#approval-deny").focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('approval-oracle')||{}).textContent === 'approval:deny'"
        )

    def test_task_status_aria_live_smoke_not_sr_oracle(self):
        """TC-0484 partial — aria-live updates; not NVDA/VoiceOver attestation."""
        self._show("task")
        live = self.page.locator("#task-status-live")
        self.assertEqual(live.get_attribute("aria-live"), "polite")
        before = live.inner_text()
        self.page.locator("#task-status-advance").focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('task-status-live')||{}).textContent.includes('Needs approval')"
        )
        after = live.inner_text()
        self.assertNotEqual(before, after)
        self.assertIn("Uncertainty", after)

    def test_mode_switch_while_running_keeps_pinned_mode(self):
        """TC-0485 keyboard_only — pinned mode unchanged while agentRunning."""
        self._show("mode")
        pinned = self.page.locator("#pinned-mode")
        self.assertEqual(pinned.get_attribute("data-pinned-mode"), "agent")
        # Open listbox with ArrowDown (no pointer), Escape restores trigger focus.
        self.page.locator("#mode-trigger").focus()
        self.page.keyboard.press("ArrowDown")
        self.assertEqual(
            self.page.locator("#mode-trigger").get_attribute("aria-expanded"),
            "true",
        )
        self.page.keyboard.press("Escape")
        self.assertEqual(
            self.page.evaluate("() => document.activeElement && document.activeElement.id"),
            "mode-trigger",
        )
        self.assertEqual(
            self.page.locator("#mode-trigger").get_attribute("aria-expanded"),
            "false",
        )
        # Re-open and activate Ask via keyboard.
        self.page.keyboard.press("ArrowDown")
        ask = self.page.locator('[role="option"][data-mode="ask"]')
        ask.focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('mode-oracle')||{}).textContent.includes('composer:ask')"
        )
        self.assertEqual(pinned.get_attribute("data-pinned-mode"), "agent")
        oracle = self.page.locator("#mode-oracle").inner_text()
        self.assertIn("pinned:agent", oracle)
        label = self.page.locator("#mode-trigger").get_attribute("aria-label") or ""
        self.assertIn("Pinned run mode unchanged", label)
        self.assertEqual(_axe_violations(self.page), [])

    def test_first_run_no_model_alternate_path_keyboard(self):
        """TC-0481 keyboard_only — Tab to Download alternate path (no pointer)."""
        self._show("setup")
        dlg = self.page.locator("#setup-dialog")
        self.assertEqual(dlg.get_attribute("role"), "dialog")
        # Natural Tab order inside dialog: key → Download → Not now → Save.
        self.page.locator("#setup-key").focus()
        self.page.keyboard.press("Tab")
        self.assertEqual(
            self.page.evaluate("() => document.activeElement && document.activeElement.id"),
            "setup-download",
        )
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('setup-oracle')||{}).textContent === 'setup:local-path'"
        )
        # Dismiss path also keyboard-reachable after reset.
        self.page.evaluate("() => window.__a11yHarness.reset()")
        self._show("setup")
        self.page.locator("#setup-key").focus()
        self.page.keyboard.press("Tab")  # Download
        self.page.keyboard.press("Tab")  # Not now
        self.assertEqual(
            self.page.evaluate("() => document.activeElement && document.activeElement.id"),
            "setup-dismiss",
        )
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('setup-oracle')||{}).textContent === 'setup:dismissed'"
        )
        self.assertEqual(_axe_violations(self.page), [])

    def test_sidecar_unavailable_retry_keyboard(self):
        """TC-0489 keyboard_only — actionable Retry via Enter and Space."""
        self._show("sidecar")
        panel = self.page.locator(".sidecar-panel")
        self.assertEqual(panel.get_attribute("role"), "alert")
        status = self.page.locator("#sidecar-status")
        self.assertTrue((status.inner_text() or "").strip())
        self.page.locator("#sidecar-retry").focus()
        self.assertEqual(
            self.page.evaluate("() => document.activeElement && document.activeElement.id"),
            "sidecar-retry",
        )
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('sidecar-oracle')||{}).textContent === 'sidecar:retry:1'"
        )
        self.assertIn("Retrying", self.page.locator("#sidecar-status").inner_text())
        # Space activation continues the retry counter (not a blank panel).
        self.page.locator("#sidecar-retry").focus()
        self.page.keyboard.press(" ")
        self.page.wait_for_function(
            "() => (document.getElementById('sidecar-oracle')||{}).textContent === 'sidecar:retry:2'"
        )
        self.assertEqual(_axe_violations(self.page), [])

    def test_desktop_takeover_fixture_stub_only(self):
        """TC-0486 stub — documents residual; not packaged Armed desktop Go."""
        self._show("desktop")
        self.page.locator("#desktop-takeover-stop").focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_function(
            "() => (document.getElementById('takeover-oracle')||{}).textContent === 'takeover:human'"
        )
        ownership = self.page.locator("#desktop-ownership")
        self.assertFalse(ownership.is_hidden())
        self.assertIn("Desktop inputs stopped", ownership.inner_text())


class S5A11yE2EContractAlignmentTests(unittest.TestCase):
    """YAML stays fail-closed for S5 Go / public claims even when fixture E2E is green."""

    def test_claim_a11y_e2e_still_unattested(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        d = evaluate_public_claim("accessibility_ready")
        self.assertFalse(d.ok)
        self.assertIn("a11y_e2e_flows_tested", d.missing_evidence or [])

    def test_s5_a11y_go_remains_false(self):
        from release_gates.a11y_readiness import a11y_readiness_report

        report = a11y_readiness_report()
        self.assertIs(report["s5_a11y_go"], False)
        self.assertFalse(report["default_ready"])
        self.assertFalse(report["all_flows_ready"])
        # Wave31: five keyboard_only fixture flows ready; SR + desktop residual.
        for flow_id in (
            "composer_send_keyboard",
            "approval_confirm_keyboard",
            "mode_switch_while_running",
            "first_run_no_model",
            "sidecar_unavailable",
        ):
            self.assertIn(flow_id, report["ready_ids"], flow_id)
        self.assertIn("task_status_screen_reader", report["automated_partial_ids"])
        self.assertIn("desktop_human_takeover", report["untested_ids"])


if __name__ == "__main__":
    unittest.main()
