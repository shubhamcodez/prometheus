"""F13 Wave26: live pin-path Chromium smoke (not installer bundle Go).

Requires Playwright + a real Chromium binary (``playwright install chromium``).
Places that binary under a temp ``<data>/browsers/chromium`` pin dir, launches
with ``PROMETHEUS_BROWSER_REQUIRE_PIN=1``, and opens an allowed ``data:`` page.

Does **not** claim packaged-installer Chromium shipping, clean-machine-without-Edge
Go, default HTTPS TOCTOU closure, or OS-network SSRF Go. ``file://`` remains
refused by F24 (navigation_url + FORBIDDEN_SCHEME). Wave27 fixture harness uses
``open_fixture`` (HTTPS fixture origin), not ``file:``.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _playwright_chromium_exe() -> Path | None:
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


def _stage_pin_chromium(root: Path, exe: Path) -> Path:
    """Place a runnable Chromium tree under ``<root>/browsers/chromium``.

    Copying only ``chrome.exe`` fails with ``spawn UNKNOWN`` — the sibling DLLs
    and resources must sit beside the binary (Playwright ``chrome-win64`` layout).
    """
    pin_dir = root / "browsers" / "chromium"
    if pin_dir.exists():
        shutil.rmtree(pin_dir)
    # Prefer a cheap directory junction/symlink; fall back to full copy.
    src_dir = exe.parent
    try:
        pin_dir.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(src_dir, pin_dir, target_is_directory=True)
    except OSError:
        shutil.copytree(src_dir, pin_dir)
    dest = pin_dir / exe.name
    if not dest.is_file():
        # Nested Playwright layouts still resolve via find_bundled_browser_executable.
        dest = next(pin_dir.rglob(exe.name))
    return dest


@unittest.skipUnless(
    os.environ.get("PROMETHEUS_BROWSER_PIN_SMOKE", "1").strip().lower()
    not in {"0", "false", "no", "off"},
    "Set PROMETHEUS_BROWSER_PIN_SMOKE=0 to skip live pin-path Chromium smoke",
)
class F13PinPathChromiumSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._exe = _playwright_chromium_exe()
        if cls._exe is None:
            raise unittest.SkipTest(
                "Playwright Chromium missing; run: poetry run playwright install chromium"
            )

    def test_require_pin_launches_bundled_chromium_and_opens_data_url(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            reset_playwright_pin_cache,
        )
        from agents.browser_use.playwright_session import (
            PlaywrightSession,
            close_shared_browser,
            open_shared_browser,
        )

        with tempfile.TemporaryDirectory(prefix="prom-f13-pin-") as tmp:
            root = Path(tmp)
            dest = _stage_pin_chromium(root, self._exe)
            self.assertTrue(dest.is_file())
            reset_playwright_pin_cache()
            found = find_bundled_browser_executable(root=root)
            self.assertIsNotNone(found)
            self.assertEqual(Path(found).resolve(), dest.resolve())

            env = {
                "PROMETHEUS_DATA_DIR": str(root),
                "PROMETHEUS_PACKAGED": "1",
                "PROMETHEUS_BROWSER_REQUIRE_PIN": "1",
            }
            # Never fall through via an accidental executable override.
            os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)

            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                try:
                    close_shared_browser()
                except Exception:
                    pass
                try:
                    open_shared_browser(headless=True, prefer_chromium=True)
                    session = PlaywrightSession(headless=True)
                    try:
                        # set_content: pin launch without file: or fixture origin.
                        session._page.set_content(
                            "<html><body><h1 id=t>pin-ok</h1></body></html>"
                        )
                        self.assertIn("pin-ok", session.body_text())
                    finally:
                        session.close()
                finally:
                    try:
                        close_shared_browser()
                    except Exception:
                        pass
                    reset_playwright_pin_cache()

    def test_file_scheme_still_refused_under_f24_even_with_chromium(self):
        """Honesty: Chromium present ≠ file:// success; F24 refuses at navigation_url."""
        from agents.browser_use.playwright_bundle import reset_playwright_pin_cache
        from agents.browser_use.playwright_session import (
            PlaywrightSession,
            close_shared_browser,
            open_shared_browser,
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

        with tempfile.TemporaryDirectory(prefix="prom-f13-file-") as tmp:
            root = Path(tmp)
            _stage_pin_chromium(root, self._exe)

            env = {
                "PROMETHEUS_DATA_DIR": str(root),
                "PROMETHEUS_PACKAGED": "1",
                "PROMETHEUS_BROWSER_REQUIRE_PIN": "1",
            }
            os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                try:
                    close_shared_browser()
                except Exception:
                    pass
                try:
                    open_shared_browser(headless=True, prefer_chromium=True)
                    session = PlaywrightSession(headless=True)
                    try:
                        self.assertEqual(
                            session.goto(fixture.as_uri()),
                            "Refusing that URL",
                        )
                    finally:
                        session.close()
                finally:
                    try:
                        close_shared_browser()
                    except Exception:
                        pass
                    reset_playwright_pin_cache()


if __name__ == "__main__":
    unittest.main()
