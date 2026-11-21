"""F13 Wave38: clean-lab-without-Edge synthetic (PATH/env isolation).

Proves ``REQUIRE_PIN=1`` + install-relative ``<install>/browsers/chromium`` launches
when system Edge / Playwright cache are unavailable or refused:

- PATH scrubbed of Edge / msedge / chrome Program Files entries
- ``PLAYWRIGHT_BROWSERS_PATH`` pointed at an empty jail (no cache salvage)
- Decoy ``msedge.exe`` early on PATH must **never** be invoked
- Attempt list is pin ``executable_path`` only (no ``channel=msedge``)
- Missing pin under the same isolation fail-closes (empty attempts)

Does **not** claim: true clean-machine VM with Edge uninstalled, Authenticode,
windows-x64 ship E2E, or S3 Go. Leap remains #1.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
EVIDENCE_MD = ROOT / "docs" / "release" / "WAVE38-F13-CLEAN-LAB-WITHOUT-EDGE.md"
EVIDENCE_JSON = ROOT / "docs" / "release" / "wave38-f13-clean-lab-without-edge.json"
CHECKLIST = (
    ROOT
    / "Prometheus_V5_Final_Engineering_Handoff"
    / "Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md"
)
OVERLAY_MD = (
    ROOT
    / "Prometheus_V5_Final_Engineering_Handoff"
    / "Prometheus_V5_0.2.0_Canonical_Registry_Progress_Overlay.md"
)
BUNDLE = BACKEND / "agents" / "browser_use" / "playwright_bundle.py"


_EDGE_PATH_MARKERS = (
    "microsoft\\edge",
    "microsoft edge",
    "\\msedge",
    "/msedge",
    "\\edge\\application",
    "/edge/application",
)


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


def _scrub_path(raw: str) -> str:
    kept: list[str] = []
    for part in raw.split(os.pathsep):
        text = part.strip()
        if not text:
            continue
        low = text.replace("/", "\\").lower()
        if any(marker in low for marker in _EDGE_PATH_MARKERS):
            continue
        if low.rstrip("\\").endswith("\\edge") or low.rstrip("\\").endswith("\\msedge"):
            continue
        kept.append(text)
    return os.pathsep.join(kept)


def _write_decoy_msedge(bin_dir: Path) -> Path:
    """Stub msedge that records invocations; must never run under REQUIRE_PIN."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    marker = bin_dir / "decoy-msedge-invoked.txt"
    if sys.platform == "win32":
        decoy = bin_dir / "msedge.exe"
        # .cmd is what PATHEXT will run for CreateProcess("msedge"); record + fail.
        decoy_cmd = bin_dir / "msedge.cmd"
        decoy_cmd.write_text(
            "@echo off\r\n"
            f'echo invoked>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        # Non-runnable MZ stub so file probes also see msedge.exe on PATH.
        decoy.write_bytes(b"MZ-decoy-not-a-browser")
        return decoy
    decoy = bin_dir / "msedge"
    decoy.write_text(
        "#!/bin/sh\n"
        f'echo invoked > "{marker}"\n'
        "exit 99\n",
        encoding="utf-8",
    )
    decoy.chmod(0o755)
    return decoy


def _clean_lab_env(
    *,
    data: Path,
    install: Path,
    jail: Path,
    decoy_dir: Path,
    require_pin: bool = True,
) -> dict[str, str]:
    """PATH/env isolation: no Edge dirs, no PW cache, optional REQUIRE_PIN."""
    pw_jail = jail / "pw-browsers"
    pw_jail.mkdir(parents=True, exist_ok=True)
    # Empty Program Files stand-ins so naive probes miss host Edge.
    pf = jail / "ProgramFiles"
    pf86 = jail / "ProgramFilesX86"
    local = jail / "LocalAppData"
    for folder in (pf, pf86, local):
        folder.mkdir(parents=True, exist_ok=True)

    host_path = _scrub_path(os.environ.get("PATH", ""))
    # Keep enough host PATH for Python/Playwright DLLs; decoy first.
    path = os.pathsep.join(
        p for p in (str(decoy_dir), host_path) if p
    )

    env: dict[str, str] = {
        "PATH": path,
        "PATHEXT": os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD"),
        "PROMETHEUS_DATA_DIR": str(data),
        "PROMETHEUS_INSTALL_DIR": str(install),
        "PROMETHEUS_PACKAGED": "1",
        "PLAYWRIGHT_BROWSERS_PATH": str(pw_jail),
        "PROGRAMFILES": str(pf),
        "PROGRAMFILES(X86)": str(pf86),
        "LOCALAPPDATA": str(local),
        "PROMETHEUS_BROWSER_REQUIRE_PIN": "1" if require_pin else "0",
    }
    # Explicit refuse: never inherit a host executable override.
    env["PROMETHEUS_BROWSER_EXECUTABLE"] = ""
    return env


def _stage_install_chromium(install: Path, exe: Path) -> Path:
    pin_dir = install / "browsers" / "chromium"
    if pin_dir.exists():
        shutil.rmtree(pin_dir)
    pin_dir.parent.mkdir(parents=True, exist_ok=True)
    src = exe.parent
    try:
        os.symlink(src, pin_dir, target_is_directory=True)
    except OSError:
        shutil.copytree(src, pin_dir)
    dest = pin_dir / exe.name
    if not dest.is_file():
        dest = next(pin_dir.rglob(exe.name))
    return dest


class F13CleanLabWithoutEdgeWireTests(unittest.TestCase):
    def test_bundle_exposes_edge_fallback_gate(self):
        text = BUNDLE.read_text(encoding="utf-8")
        self.assertIn("browser_edge_fallback_allowed", text)
        self.assertIn("PROMETHEUS_BROWSER_REQUIRE_PIN", text)

        from agents.browser_use.playwright_bundle import (
            browser_edge_fallback_allowed,
            browser_require_pin,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with patch.dict(os.environ, {"PROMETHEUS_BROWSER_REQUIRE_PIN": "1"}, clear=False):
            self.assertTrue(browser_require_pin())
            self.assertFalse(browser_edge_fallback_allowed())
        with patch.dict(os.environ, {"PROMETHEUS_BROWSER_REQUIRE_PIN": "0"}, clear=False):
            self.assertTrue(browser_edge_fallback_allowed())

    def test_require_pin_attempts_exclude_edge_under_path_isolation(self):
        from agents.browser_use.playwright_bundle import (
            launch_attempt_options,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory(prefix="prom-f13-lab-wire-") as tmp:
            base = Path(tmp)
            data = base / "data"
            install = base / "install"
            jail = base / "jail"
            decoy_dir = base / "decoy-bin"
            data.mkdir()
            install.mkdir()
            chrome_dir = install / "browsers" / "chromium"
            chrome_dir.mkdir(parents=True)
            fake = chrome_dir / "chrome.exe"
            fake.write_bytes(b"MZ-fake-chromium")
            _write_decoy_msedge(decoy_dir)
            env = _clean_lab_env(
                data=data, install=install, jail=jail, decoy_dir=decoy_dir
            )
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                attempts = launch_attempt_options(headless=True, prefer_chromium=True)
                self.assertEqual(len(attempts), 1, attempts)
                self.assertNotIn("channel", attempts[0])
                self.assertEqual(
                    Path(attempts[0]["executable_path"]).resolve(), fake.resolve()
                )
                marker = decoy_dir / "decoy-msedge-invoked.txt"
                self.assertFalse(marker.is_file(), "decoy must not run during resolve")

    def test_require_pin_fail_closed_when_pin_missing_even_with_decoy_edge(self):
        from agents.browser_use.playwright_bundle import (
            launch_attempt_options,
            require_packaged_browser_ready,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory(prefix="prom-f13-lab-miss-") as tmp:
            base = Path(tmp)
            data = base / "data"
            install = base / "install"
            jail = base / "jail"
            decoy_dir = base / "decoy-bin"
            data.mkdir()
            install.mkdir()
            _write_decoy_msedge(decoy_dir)
            env = _clean_lab_env(
                data=data, install=install, jail=jail, decoy_dir=decoy_dir
            )
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                self.assertEqual(launch_attempt_options(headless=True), [])
                err = require_packaged_browser_ready()
                self.assertIsNotNone(err)
                self.assertIn("REQUIRE_PIN", err)
                self.assertIn("Edge", err)
                marker = decoy_dir / "decoy-msedge-invoked.txt"
                self.assertFalse(marker.is_file())

    def test_without_require_pin_edge_channel_still_listed(self):
        """Honesty: PATH isolation alone does not remove Edge from default attempts."""
        if sys.platform != "win32":
            self.skipTest("msedge channel is Windows-only")
        from agents.browser_use.playwright_bundle import (
            launch_attempt_options,
            reset_playwright_pin_cache,
        )

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory(prefix="prom-f13-lab-edge-") as tmp:
            base = Path(tmp)
            data = base / "data"
            install = base / "install"
            jail = base / "jail"
            decoy_dir = base / "decoy-bin"
            data.mkdir()
            install.mkdir()
            _write_decoy_msedge(decoy_dir)
            env = _clean_lab_env(
                data=data,
                install=install,
                jail=jail,
                decoy_dir=decoy_dir,
                require_pin=False,
            )
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                attempts = launch_attempt_options(headless=True, prefer_chromium=False)
                channels = [a.get("channel") for a in attempts if "channel" in a]
                self.assertIn("msedge", channels, attempts)


@unittest.skipUnless(
    os.environ.get("PROMETHEUS_BROWSER_PIN_SMOKE", "1").strip().lower()
    not in {"0", "false", "no", "off"},
    "Set PROMETHEUS_BROWSER_PIN_SMOKE=0 to skip live clean-lab Chromium smoke",
)
class F13CleanLabWithoutEdgeLiveSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._exe = _playwright_chromium_exe()
        if cls._exe is None:
            raise unittest.SkipTest(
                "Playwright Chromium missing; run: poetry run playwright install chromium"
            )

    def test_install_relative_require_pin_under_edge_path_isolation(self):
        from agents.browser_use.playwright_bundle import (
            find_bundled_browser_executable,
            launch_attempt_options,
            reset_playwright_pin_cache,
        )
        from playwright.sync_api import sync_playwright

        reset_playwright_pin_cache()
        with tempfile.TemporaryDirectory(prefix="prom-f13-lab-live-") as tmp:
            base = Path(tmp)
            data = base / "data"
            install = base / "install"
            jail = base / "jail"
            decoy_dir = base / "decoy-bin"
            data.mkdir()
            dest = _stage_install_chromium(install, self._exe)
            _write_decoy_msedge(decoy_dir)
            env = _clean_lab_env(
                data=data, install=install, jail=jail, decoy_dir=decoy_dir
            )
            recorded: list[dict] = []

            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_EXECUTABLE", None)
                found = find_bundled_browser_executable()
                self.assertIsNotNone(found)
                self.assertEqual(Path(found).resolve(), dest.resolve())
                attempts = launch_attempt_options(headless=True, prefer_chromium=True)
                self.assertEqual(len(attempts), 1)
                self.assertNotIn("channel", attempts[0])

                with sync_playwright() as pw:
                    real_launch = pw.chromium.launch

                    def _recording_launch(**kwargs):
                        recorded.append(dict(kwargs))
                        return real_launch(**kwargs)

                    browser = _recording_launch(**attempts[0])
                    try:
                        page = browser.new_page()
                        page.set_content(
                            "<html><body><p id='ok'>wave38-clean-lab</p></body></html>"
                        )
                        self.assertEqual(
                            page.locator("#ok").inner_text(), "wave38-clean-lab"
                        )
                    finally:
                        browser.close()

            self.assertEqual(len(recorded), 1)
            self.assertNotIn("channel", recorded[0])
            self.assertEqual(
                Path(recorded[0]["executable_path"]).resolve(), dest.resolve()
            )
            marker = decoy_dir / "decoy-msedge-invoked.txt"
            self.assertFalse(
                marker.is_file(),
                "decoy msedge on PATH must not be invoked under REQUIRE_PIN",
            )
            # PW cache jail stays empty of chrome binaries (no salvage).
            pw_jail = Path(env["PLAYWRIGHT_BROWSERS_PATH"])
            chrome_hits = list(pw_jail.rglob("chrome.exe")) + list(
                pw_jail.rglob("chrome")
            )
            self.assertEqual(chrome_hits, [])


class F13CleanLabWithoutEdgeEvidenceTests(unittest.TestCase):
    def test_evidence_documents_synthetic_and_keeps_partial(self):
        self.assertTrue(EVIDENCE_MD.is_file(), EVIDENCE_MD)
        text = EVIDENCE_MD.read_text(encoding="utf-8")
        self.assertIn("Wave38", text)
        self.assertIn("clean-lab", text.lower())
        self.assertIn("REQUIRE_PIN", text)
        self.assertIn("PATH", text)
        self.assertIn("Partial", text)
        self.assertIn("#1", text)
        self.assertIn("Not Go", text)
        self.assertRegex(text, r"S3[^\n]*Not Go")
        self.assertNotRegex(text.lower(), r"(?<!not\s)(?<!claim\s)s3\s+is\s+go\b")

    def test_evidence_json_records_wave38(self):
        self.assertTrue(EVIDENCE_JSON.is_file(), EVIDENCE_JSON)
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(int(payload.get("wave") or 0), 38)
        self.assertEqual(str(payload.get("finding") or ""), "F13")
        self.assertEqual(str(payload.get("status") or "").lower(), "partial")
        self.assertTrue(payload.get("clean_lab_without_edge_synthetic"))
        residual = str(payload.get("residual") or "").lower()
        self.assertTrue(
            "authenticode" in residual or "clean-machine" in residual or "vm" in residual,
            residual,
        )
        gates = payload.get("gates") or {}
        self.assertIn("#1", str(gates.get("leap") or ""))

    def test_checklist_and_overlay_mention_wave38(self):
        checklist = CHECKLIST.read_text(encoding="utf-8")
        overlay = OVERLAY_MD.read_text(encoding="utf-8")
        self.assertIn("Wave38", checklist)
        self.assertIn("Wave38", overlay)
        self.assertIn("F13", checklist)


if __name__ == "__main__":
    unittest.main()
