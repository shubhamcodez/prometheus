"""F13 Wave36: installer Chromium ship path (not clean-lab Go).

Proves the ARM64 packaged ship path wires Chromium into NSIS resources and that
pin resolution finds ``<install>/browsers/chromium`` without a Playwright cache
or Edge fallback when ``REQUIRE_PIN=1``.

Does **not** claim Authenticode, clean-lab, or S3 Go. Live launch smoke skips
when no Chromium is available to stage.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
SRC_TAURI = ROOT / "src-tauri"
BUILD_PS1 = ROOT / "scripts" / "build-windows.ps1"
STAGE_PS1 = ROOT / "scripts" / "stage-packaged-chromium.ps1"
WIN_CONF = SRC_TAURI / "tauri.windows.conf.json"
BUNDLE = BACKEND / "agents" / "browser_use" / "playwright_bundle.py"
PIN = BACKEND / "agents" / "browser_use" / "playwright_pin.json"
EVIDENCE_MD = ROOT / "docs" / "release" / "WAVE36-F13-INSTALLER-CHROMIUM.md"
EVIDENCE_JSON = ROOT / "docs" / "release" / "wave36-f13-installer-chromium.json"
CHECKLIST = (
    ROOT
    / "Prometheus_V5_Final_Engineering_Handoff"
    / "Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md"
)
STAGED_CHROME = SRC_TAURI / "resources" / "browsers" / "chromium" / "chrome.exe"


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


class F13InstallerChromiumShipWireTests(unittest.TestCase):
    def test_stage_script_and_build_wire_exist(self):
        self.assertTrue(STAGE_PS1.is_file(), STAGE_PS1)
        self.assertTrue(BUILD_PS1.is_file(), BUILD_PS1)
        stage = STAGE_PS1.read_text(encoding="utf-8")
        build = BUILD_PS1.read_text(encoding="utf-8")
        self.assertIn("resources\\browsers\\chromium", stage.replace("/", "\\"))
        self.assertIn("stage-packaged-chromium.ps1", build)
        self.assertIn("PROMETHEUS_SKIP_CHROMIUM_BUNDLE", build)
        self.assertIn("Chromium staging did not produce", build)

    def test_tauri_windows_resources_map_chromium_to_install_browsers(self):
        conf = json.loads(WIN_CONF.read_text(encoding="utf-8"))
        resources = (conf.get("bundle") or {}).get("resources") or {}
        self.assertIsInstance(resources, dict)
        self.assertEqual(
            resources.get("resources/browsers/chromium"),
            "browsers/chromium",
            resources,
        )

    def test_pin_note_mentions_install_relative_path(self):
        pin = json.loads(PIN.read_text(encoding="utf-8"))
        note = str(pin.get("note") or "")
        self.assertIn("<install>/browsers/chromium", note)
        self.assertIn("stage-packaged-chromium", note)

    def test_bundle_module_searches_install_dir(self):
        text = BUNDLE.read_text(encoding="utf-8")
        self.assertIn("install_browser_search_roots", text)
        self.assertIn("PROMETHEUS_INSTALL_DIR", text)
        self.assertIn("chrome-win64", text)

    def test_resolve_prefers_install_relative_when_data_empty(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            launch_attempt_options,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            install = Path(tmp) / "install"
            data.mkdir()
            chrome_dir = install / "browsers" / "chromium"
            chrome_dir.mkdir(parents=True)
            fake = chrome_dir / "chrome.exe"
            fake.write_bytes(b"MZ-fake-chromium")
            env = {
                "PROMETHEUS_DATA_DIR": str(data),
                "PROMETHEUS_INSTALL_DIR": str(install),
                "PROMETHEUS_BROWSER_REQUIRE_PIN": "1",
            }
            for key in ("PROMETHEUS_BROWSER_EXECUTABLE",):
                env.setdefault(key, "")
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                found = find_bundled_browser_executable()
                self.assertEqual(Path(found).resolve(), fake.resolve())
                attempts = launch_attempt_options(headless=True)
                self.assertEqual(len(attempts), 1)
                self.assertEqual(
                    Path(attempts[0]["executable_path"]).resolve(), fake.resolve()
                )
                self.assertNotIn("channel", attempts[0])

    def test_require_pin_fails_closed_without_data_or_install_binary(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            launch_attempt_options,
            reset_playwright_pin_cache,
            require_packaged_browser_ready,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            install = Path(tmp) / "install"
            data.mkdir()
            install.mkdir()
            env = {
                "PROMETHEUS_DATA_DIR": str(data),
                "PROMETHEUS_INSTALL_DIR": str(install),
                "PROMETHEUS_BROWSER_REQUIRE_PIN": "1",
                "PROMETHEUS_PACKAGED": "1",
            }
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                self.assertIsNone(find_bundled_browser_executable())
                self.assertEqual(launch_attempt_options(headless=True), [])
                err = require_packaged_browser_ready()
                self.assertIsNotNone(err)
                self.assertIn("browsers", err.lower())


@unittest.skipUnless(
    os.environ.get("PROMETHEUS_BROWSER_PIN_SMOKE", "1").strip().lower()
    not in {"0", "false", "no", "off"},
    "Set PROMETHEUS_BROWSER_PIN_SMOKE=0 to skip live install-relative Chromium smoke",
)
class F13InstallerChromiumLiveSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._exe = None
        if STAGED_CHROME.is_file():
            cls._exe = STAGED_CHROME
        else:
            cls._exe = _playwright_chromium_exe()
        if cls._exe is None:
            raise unittest.SkipTest(
                "No Chromium to stage; run poetry run playwright install chromium "
                "or scripts/stage-packaged-chromium.ps1"
            )

    def test_install_relative_require_pin_launches_without_playwright_cache(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            reset_playwright_pin_cache,
        )
        from playwright.sync_api import sync_playwright

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            install = Path(tmp) / "install"
            data.mkdir()
            pin_dir = install / "browsers" / "chromium"
            pin_dir.parent.mkdir(parents=True, exist_ok=True)
            src = self._exe.parent
            try:
                os.symlink(src, pin_dir, target_is_directory=True)
            except OSError:
                shutil.copytree(src, pin_dir)
            env = {
                "PROMETHEUS_DATA_DIR": str(data),
                "PROMETHEUS_INSTALL_DIR": str(install),
                "PROMETHEUS_BROWSER_REQUIRE_PIN": "1",
            }
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                found = find_bundled_browser_executable()
                self.assertIsNotNone(found)
                self.assertTrue(Path(found).is_file())
                # Ensure we are not pointing at the Playwright cache path as the pin.
                self.assertIn(
                    str((install / "browsers" / "chromium").resolve()).lower(),
                    str(Path(found).resolve()).lower(),
                )
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(
                        executable_path=found, headless=True
                    )
                    try:
                        page = browser.new_page()
                        page.set_content(
                            "<html><body><p id='ok'>f13-install-ship</p></body></html>"
                        )
                        self.assertEqual(
                            page.locator("#ok").inner_text(), "f13-install-ship"
                        )
                    finally:
                        browser.close()


class F13InstallerChromiumEvidenceTests(unittest.TestCase):
    def test_evidence_documents_ship_path_and_keeps_partial(self):
        self.assertTrue(EVIDENCE_MD.is_file(), EVIDENCE_MD)
        text = EVIDENCE_MD.read_text(encoding="utf-8")
        self.assertIn("Wave36", text)
        self.assertIn("browsers/chromium", text)
        self.assertIn("stage-packaged-chromium", text)
        self.assertIn("Partial", text)
        self.assertIn("leap", text.lower())
        self.assertIn("#1", text)
        self.assertIn("Not Go", text)
        self.assertIn("S3", text)
        self.assertRegex(text, r"S3[^\n]*Not Go")
        self.assertNotRegex(text.lower(), r"(?<!not\s)(?<!claim\s)s3\s+is\s+go\b")

    def test_evidence_json_records_ship_wire(self):
        self.assertTrue(EVIDENCE_JSON.is_file(), EVIDENCE_JSON)
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(int(payload.get("wave") or 0), 36)
        self.assertEqual(str(payload.get("finding") or ""), "F13")
        self.assertEqual(str(payload.get("status") or "").lower(), "partial")
        self.assertTrue(payload.get("ship_path_wired"))
        self.assertIn("clean-lab", str(payload.get("residual") or "").lower())
        gates = payload.get("gates") or {}
        self.assertIn("#1", str(gates.get("leap") or ""))

    def test_checklist_mentions_wave36(self):
        text = CHECKLIST.read_text(encoding="utf-8")
        self.assertIn("Wave36", text)
        self.assertIn("F13", text)


if __name__ == "__main__":
    unittest.main()
