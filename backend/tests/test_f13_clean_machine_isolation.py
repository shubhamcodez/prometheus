"""F13 Wave47: deepen clean-machine isolation beyond Wave38 synthetic.

Isolated install prefix, PATH/env scrub of Edge **and** Chrome, REQUIRE_PIN,
install-relative Chromium, AppLocker-like deny basenames, decoy never invoked,
Hyper-V probe honesty.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_MD = ROOT / "docs" / "release" / "WAVE47-F13-F24-PARTIALS.md"
EVIDENCE_JSON = ROOT / "docs" / "release" / "wave47-f13-f24-partials.json"


class F13CleanMachineIsolationUnitTests(unittest.TestCase):
    def test_scrub_path_drops_edge_and_chrome(self) -> None:
        from tools.clean_lab_isolation import (
            path_contains_denied_browser_dirs,
            scrub_path_for_clean_lab,
        )

        raw = os.pathsep.join(
            [
                r"C:\Windows\System32",
                r"C:\Program Files\Microsoft\Edge\Application",
                r"C:\Program Files\Google\Chrome\Application",
                r"C:\Tools",
            ]
        )
        scrubbed = scrub_path_for_clean_lab(raw, scrub_chrome=True)
        self.assertIn("System32", scrubbed)
        self.assertIn("Tools", scrubbed)
        self.assertEqual(path_contains_denied_browser_dirs(scrubbed), [])

    def test_applocker_like_deny_basenames(self) -> None:
        from tools.clean_lab_isolation import applocker_like_would_deny

        self.assertTrue(applocker_like_would_deny("msedge.exe"))
        self.assertTrue(applocker_like_would_deny(r"C:\decoy\chrome.exe"))
        # Deny list is basename-based (PATH / CreateProcess name). Install-relative
        # pin still uses executable_path and never looks up PATH chrome/msedge.
        self.assertTrue(applocker_like_would_deny(r"D:\install\browsers\chromium\chrome.exe"))
        self.assertFalse(applocker_like_would_deny("prometheus-backend.exe"))

    def test_prefix_env_require_pin_and_decoys(self) -> None:
        from tools.clean_lab_isolation import (
            clean_lab_env,
            isolation_report,
            make_clean_lab_prefix,
            write_decoy_chrome,
            write_decoy_msedge,
        )

        with tempfile.TemporaryDirectory(prefix="prom-f13-iso-") as tmp:
            prefix = make_clean_lab_prefix(Path(tmp))
            write_decoy_msedge(prefix.decoy_bin)
            write_decoy_chrome(prefix.decoy_bin)
            fake_chrome = prefix.chromium_pin_dir()
            fake_chrome.mkdir(parents=True)
            pin = fake_chrome / "chrome.exe"
            pin.write_bytes(b"MZ-pin")
            env = clean_lab_env(prefix, require_pin=True, scrub_chrome=True)
            self.assertEqual(env["PROMETHEUS_BROWSER_REQUIRE_PIN"], "1")
            self.assertEqual(env["PROMETHEUS_INSTALL_DIR"], str(prefix.install))
            self.assertEqual(env["PLAYWRIGHT_BROWSERS_PATH"], str(prefix.pw_browsers))
            self.assertTrue(env["PATH"].startswith(str(prefix.decoy_bin)))
            report = isolation_report(prefix, env)
            self.assertEqual(report["path_denied_hits"], [])
            self.assertTrue(report["decoy_msedge"])
            self.assertTrue(report["decoy_chrome"])
            self.assertIn("hyperv", report)
            self.assertIn("available", report["hyperv"])

    def test_require_pin_attempts_ignore_decoy_edge_and_chrome(self) -> None:
        from agents.browser_use.playwright_bundle import (
            launch_attempt_options,
            reset_playwright_pin_cache,
        )
        from tools.clean_lab_isolation import (
            clean_lab_env,
            make_clean_lab_prefix,
            write_decoy_chrome,
            write_decoy_msedge,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory(prefix="prom-f13-iso-wire-") as tmp:
            prefix = make_clean_lab_prefix(Path(tmp))
            write_decoy_msedge(prefix.decoy_bin)
            write_decoy_chrome(prefix.decoy_bin)
            pin_dir = prefix.chromium_pin_dir()
            pin_dir.mkdir(parents=True)
            fake = pin_dir / "chrome.exe"
            fake.write_bytes(b"MZ-fake-chromium")
            env = clean_lab_env(prefix)
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                attempts = launch_attempt_options(headless=True, prefer_chromium=True)
                self.assertEqual(len(attempts), 1, attempts)
                self.assertNotIn("channel", attempts[0])
                self.assertEqual(
                    Path(attempts[0]["executable_path"]).resolve(), fake.resolve()
                )
            self.assertFalse((prefix.decoy_bin / "decoy-msedge-invoked.txt").is_file())
            self.assertFalse((prefix.decoy_bin / "decoy-chrome-invoked.txt").is_file())

    def test_hyperv_probe_honest(self) -> None:
        from tools.clean_lab_isolation import hyperv_availability

        probe = hyperv_availability()
        self.assertIn("available", probe)
        self.assertIn("get_vm_cmd", probe)
        # This lab host: Hyper-V Get-VM unavailable — must not claim available VMs.
        if not probe.get("get_vm_cmd"):
            self.assertFalse(probe.get("available"))


@unittest.skipUnless(
    os.environ.get("PROMETHEUS_BROWSER_PIN_SMOKE", "1").strip().lower()
    not in {"0", "false", "no", "off"},
    "Set PROMETHEUS_BROWSER_PIN_SMOKE=0 to skip live clean-lab Chromium smoke",
)
class F13CleanMachineIsolationLiveSmokeTests(unittest.TestCase):
    def test_install_relative_under_deep_isolation(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            self.skipTest("playwright not installed")
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            launch_attempt_options,
            reset_playwright_pin_cache,
        )
        from tools.clean_lab_isolation import (
            clean_lab_env,
            make_clean_lab_prefix,
            stage_install_chromium,
            write_decoy_chrome,
            write_decoy_msedge,
        )

        pw = sync_playwright().start()
        try:
            exe = Path(pw.chromium.executable_path)
            if not exe.is_file():
                self.skipTest("Playwright Chromium missing")
        finally:
            try:
                pw.stop()
            except Exception:
                pass

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory(prefix="prom-f13-iso-live-") as tmp:
            prefix = make_clean_lab_prefix(Path(tmp))
            dest = stage_install_chromium(prefix.install, exe)
            write_decoy_msedge(prefix.decoy_bin)
            write_decoy_chrome(prefix.decoy_bin)
            env = clean_lab_env(prefix)
            recorded: list[dict] = []
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                found = find_bundled_browser_executable()
                self.assertIsNotNone(found)
                self.assertEqual(Path(found).resolve(), dest.resolve())
                attempts = launch_attempt_options(headless=True, prefer_chromium=True)
                self.assertEqual(len(attempts), 1)
                with sync_playwright() as p:
                    real = p.chromium.launch

                    def _rec(**kwargs):
                        recorded.append(dict(kwargs))
                        return real(**kwargs)

                    browser = _rec(**attempts[0])
                    try:
                        page = browser.new_page()
                        page.set_content(
                            "<html><body><p id='ok'>wave47-clean-lab</p></body></html>"
                        )
                        self.assertEqual(
                            page.locator("#ok").inner_text(), "wave47-clean-lab"
                        )
                    finally:
                        browser.close()
            self.assertEqual(len(recorded), 1)
            self.assertNotIn("channel", recorded[0])
            self.assertFalse((prefix.decoy_bin / "decoy-msedge-invoked.txt").is_file())
            self.assertFalse((prefix.decoy_bin / "decoy-chrome-invoked.txt").is_file())


class F13CleanMachineEvidenceHookTests(unittest.TestCase):
    def test_wave47_evidence_paths_documented_when_present(self) -> None:
        # Evidence files are written later in the wave; if present, keep honesty.
        if EVIDENCE_MD.is_file():
            text = EVIDENCE_MD.read_text(encoding="utf-8")
            self.assertIn("Wave47", text)
            self.assertIn("Partial", text)
            self.assertIn("Not Go", text)
        if EVIDENCE_JSON.is_file():
            payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
            self.assertEqual(int(payload.get("wave") or 0), 47)


if __name__ == "__main__":
    unittest.main()
