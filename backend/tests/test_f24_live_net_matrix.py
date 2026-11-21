"""F24 Wave37: live Playwright NET-* matrix with independent dial oracle.

Exercises redirect / iframe / fetch / subresource / websocket paths against a
loopback listener. Product route policy must abort before TCP accept.

Does **not** claim: OS process/network sandbox (Landlock/Seatbelt/elevated
firewall), real internet hostile DNS (Wave42 closes loopback UDP synthetic
only — ``test_f24_hostile_dns_deny``), clean-lab Authenticode, installer E2E,
leap, or Actions Go. F24 remains Partial for elevated / other-OS residual.
"""
from __future__ import annotations

import os
import socket
import threading
import time
import unittest
from pathlib import Path


def _chromium_ready() -> Path | None:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None
    pw = sync_playwright().start()
    try:
        exe = Path(pw.chromium.executable_path)
        return exe if exe.is_file() else None
    except Exception:
        return None
    finally:
        try:
            pw.stop()
        except Exception:
            pass


class _LoopbackDialOracle:
    """Independent TCP oracle: counts accepts on a bound loopback port."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(32)
        self._sock.settimeout(0.2)
        self.port = int(self._sock.getsockname()[1])
        self.accepted: list[tuple[str, int]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, name="f24-dial-oracle", daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.accepted.append((str(addr[0]), int(addr[1])))
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except Exception:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)


class F24LiveNetMatrixUnitTests(unittest.TestCase):
    """Always-on classifier / alternate-form coverage (NET-04/05 class)."""

    def test_ipv6_mapped_and_alternate_numeric_forms_refused(self):
        from tools.web_research import (
            EGRESS_PRIVATE_ADDRESS,
            classify_browser_egress,
            pinned_browser_continue,
        )

        urls = (
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:169.254.169.254]/",
            "http://2130706433/",  # 127.0.0.1
            "http://0x7f000001/",
            "http://0177.0.0.1/",
            "http://127.1/",
            "http://0x7f.0.0.1/",
        )
        for url in urls:
            self.assertEqual(
                classify_browser_egress(url),
                EGRESS_PRIVATE_ADDRESS,
                url,
            )
            self.assertIsNone(pinned_browser_continue(url), url)

    def test_metadata_hostname_literal_refused(self):
        from tools.web_research import EGRESS_PRIVATE_ADDRESS, classify_browser_egress

        self.assertEqual(
            classify_browser_egress("http://169.254.169.254/latest/meta-data/"),
            EGRESS_PRIVATE_ADDRESS,
        )


@unittest.skipUnless(
    os.environ.get("PROMETHEUS_BROWSER_PIN_SMOKE", "1").strip().lower()
    not in {"0", "false", "no", "off"},
    "Set PROMETHEUS_BROWSER_PIN_SMOKE=0 to skip live Chromium F24 NET matrix",
)
class F24LiveNetMatrixLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = _chromium_ready()
        if exe is None:
            raise unittest.SkipTest(
                "Playwright Chromium missing; run: poetry run playwright install chromium"
            )
        cls._exe = exe

    def _session(self):
        from agents.browser_use.playwright_session import PlaywrightSession, close_shared_browser

        try:
            close_shared_browser()
        except Exception:
            pass
        return PlaywrightSession(headless=True)

    def _probe_path(self) -> Path:
        path = (
            Path(__file__).resolve().parents[1]
            / "agents"
            / "browser_use"
            / "fixtures"
            / "net-egress-probe.html"
        )
        if not path.is_file():
            self.skipTest("net-egress-probe.html missing")
        return path

    def test_live_iframe_fetch_img_ws_zero_loopback_dials(self):
        """NET-08/09/10 class: hostile page JS cannot dial loopback (dial oracle)."""
        from agents.browser_use.playwright_session import close_shared_browser

        oracle = _LoopbackDialOracle()
        session = self._session()
        failed: list[str] = []
        try:
            session._page.on(
                "requestfailed",
                lambda req: failed.append(str(getattr(req, "url", "") or "")),
            )
            opened = session.open_fixture(self._probe_path())
            self.assertIn("Opened", opened)
            port = oracle.port
            outcome = session._page.evaluate(
                """async (port) => {
                  const base = `http://127.0.0.1:${port}`;
                  const out = {fetchOk: false, wsOk: false, iframeOk: false, imgOk: false};
                  const mount = document.getElementById('mount');
                  const iframe = document.createElement('iframe');
                  iframe.src = base + '/iframe';
                  mount.appendChild(iframe);
                  const img = document.createElement('img');
                  img.src = base + '/pixel.png';
                  mount.appendChild(img);
                  try {
                    const resp = await fetch(base + '/fetch', {cache: 'no-store'});
                    out.fetchOk = !!(resp && resp.ok);
                  } catch (e) {
                    out.fetchOk = false;
                  }
                  await new Promise((resolve) => {
                    let settled = false;
                    const done = (ok) => {
                      if (settled) return;
                      settled = true;
                      out.wsOk = !!ok;
                      resolve();
                    };
                    try {
                      const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
                      ws.onopen = () => { try { ws.close(); } catch (_) {} done(true); };
                      ws.onerror = () => done(false);
                      setTimeout(() => done(false), 800);
                    } catch (e) {
                      done(false);
                    }
                  });
                  await new Promise((r) => setTimeout(r, 400));
                  try {
                    out.iframeOk = !!(iframe.contentDocument && iframe.contentDocument.body);
                  } catch (e) {
                    out.iframeOk = false;
                  }
                  out.imgOk = !!(img.naturalWidth > 0);
                  return out;
                }""",
                port,
            )
            # Extra settle for late dials.
            time.sleep(0.4)
            self.assertFalse(outcome.get("fetchOk"), outcome)
            self.assertFalse(outcome.get("wsOk"), outcome)
            self.assertFalse(outcome.get("iframeOk"), outcome)
            self.assertFalse(outcome.get("imgOk"), outcome)
            self.assertEqual(
                oracle.accepted,
                [],
                f"loopback dials leaked: {oracle.accepted}; failed={failed[:12]}",
            )
            # At least one blocked attempt should surface as requestfailed.
            blocked = [u for u in failed if f"127.0.0.1:{port}" in u]
            self.assertTrue(blocked, failed[:20])
        finally:
            session.close()
            oracle.close()
            try:
                close_shared_browser()
            except Exception:
                pass

    def test_live_redirect_to_loopback_zero_dials(self):
        """NET-06 class: Location hop to loopback aborts with zero TCP accepts."""
        from agents.browser_use.playwright_session import (
            BROWSER_FIXTURE_ORIGIN,
            close_shared_browser,
        )

        oracle = _LoopbackDialOracle()
        session = self._session()
        failed: list[str] = []
        try:
            session.open_fixture(self._probe_path())
            session._page.on(
                "requestfailed",
                lambda req: failed.append(str(getattr(req, "url", "") or "")),
            )
            redirect_url = f"{BROWSER_FIXTURE_ORIGIN}/redirect-to-loopback"
            location = f"http://127.0.0.1:{oracle.port}/from-redirect"

            def redirect_handler(route):
                target = route.request.url or ""
                if "redirect-to-loopback" in target:
                    route.fulfill(
                        status=302,
                        headers={"Location": location},
                        body=b"",
                    )
                    return
                try:
                    route.fallback()
                except Exception:
                    route.abort()

            # LIFO: wins over fixture fulfill for this path.
            session._context.route(f"{BROWSER_FIXTURE_ORIGIN}/redirect-to-loopback", redirect_handler)
            try:
                session._page.goto(redirect_url, wait_until="domcontentloaded", timeout=10000)
            except Exception:
                # Navigation may fail closed when the hop is aborted — that is success.
                pass
            time.sleep(0.5)
            self.assertEqual(
                oracle.accepted,
                [],
                f"redirect dials leaked: {oracle.accepted}; failed={failed[:12]}",
            )
            hop_failed = [u for u in failed if f"127.0.0.1:{oracle.port}" in u]
            landed = (session.page_url() or "").lower()
            self.assertTrue(
                hop_failed or "127.0.0.1" not in landed,
                f"failed={failed[:20]} landed={landed}",
            )
        finally:
            session.close()
            oracle.close()
            try:
                close_shared_browser()
            except Exception:
                pass

    def test_live_metadata_and_lan_literals_abort_with_requestfailed(self):
        """NET-01/03 class: metadata / LAN literals never continue (route abort)."""
        from agents.browser_use.playwright_session import close_shared_browser

        session = self._session()
        failed: list[str] = []
        try:
            session.open_fixture(self._probe_path())
            session._page.on(
                "requestfailed",
                lambda req: failed.append(str(getattr(req, "url", "") or "")),
            )
            targets = [
                "http://169.254.169.254/latest/meta-data/",
                "http://10.0.0.1/lan",
                "http://192.168.1.1/lan",
            ]
            outcome = session._page.evaluate(
                """async (targets) => {
                  const out = [];
                  for (const url of targets) {
                    let ok = false;
                    try {
                      const resp = await fetch(url, {cache: 'no-store'});
                      ok = !!(resp && resp.ok);
                    } catch (e) {
                      ok = false;
                    }
                    out.push({url, ok});
                  }
                  return out;
                }""",
                targets,
            )
            time.sleep(0.3)
            for row in outcome:
                self.assertFalse(row.get("ok"), row)
            for url in targets:
                self.assertTrue(
                    any(url.split("?")[0] in u for u in failed),
                    f"expected requestfailed for {url}; got {failed[:20]}",
                )
        finally:
            session.close()
            try:
                close_shared_browser()
            except Exception:
                pass

    def test_live_service_workers_blocked_on_context(self):
        """NET-11 honesty: product context still blocks service workers."""
        from agents.browser_use.playwright_session import close_shared_browser

        session = self._session()
        try:
            # Playwright exposes the option used at context creation indirectly;
            # re-check via a registration attempt on the fixture origin.
            session.open_fixture(self._probe_path())
            result = session._page.evaluate(
                """async () => {
                  if (!('serviceWorker' in navigator)) {
                    return {supported: false, registered: false};
                  }
                  try {
                    const reg = await navigator.serviceWorker.register('/sw.js');
                    return {supported: true, registered: !!reg};
                  } catch (e) {
                    return {supported: true, registered: false, error: String(e)};
                  }
                }"""
            )
            self.assertFalse(result.get("registered"), result)
        finally:
            session.close()
            try:
                close_shared_browser()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
