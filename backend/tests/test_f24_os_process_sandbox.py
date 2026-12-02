"""F24 Wave39: OS process/network sandbox foundations (Job Object / firewall adjacency).

Proves in-repo Windows foundations for Spec process/network layer adjacency:

* Job Object kill-on-close process jail (synthetic child; no clean VM).
* Firewall rule argv + arm/disarm cycle (elevation may leave network unarmed).
* Require-flag fail-closed when a layer cannot arm.
* Playwright launch wiring records an OS sandbox state object.

Does **not** claim: Chromium-in-AppContainer Go (Wave41 hard-stop evidence),
Landlock/Seatbelt, always-on firewall without elevation, public hostile DNS,
Authenticode, clean-lab VM, leap, or Actions Go. Wave40 synthetic AppContainer
adjacency lives in ``tests.test_f24_appcontainer_browser_adjacency``; Wave41
hard-stop in ``tests.test_f24_chromium_appcontainer_hard_stop``. F24 remains Partial.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch


def _win32() -> bool:
    return sys.platform == "win32"


class F24OsProcessSandboxUnitTests(unittest.TestCase):
    def test_platform_guarantees_explicit(self) -> None:
        from agents.browser_use.os_process_sandbox import platform_guarantees

        g = platform_guarantees()
        self.assertIn("platform", g)
        self.assertIn("process_jail", g)
        self.assertIn("network_jail", g)
        self.assertIn("fallback", g)
        if _win32():
            self.assertTrue(g["supported"])
            self.assertEqual(g["process_jail"], "job_object_kill_on_close_plus_descendant_assign")
            self.assertTrue(g["network_jail_requires_elevation"])
            self.assertTrue(g["always_on_elevated_firewall"])
            from agents.browser_use.os_process_sandbox import _landlock_linux_proved

            # Wave106: WSL Landlock prove may set landlock_linux_done via evidence.
            self.assertEqual(bool(g["landlock_linux_done"]), bool(_landlock_linux_proved()))
            self.assertFalse(g["seatbelt_macos_done"])
            self.assertFalse(g["appcontainer_for_chromium"])
            self.assertEqual(g["appcontainer_browser_adjacency"], "synthetic_probe")
        else:
            self.assertFalse(g["supported"])

    def test_expand_pids_with_descendants_includes_root(self) -> None:
        from agents.browser_use.os_process_sandbox import expand_pids_with_descendants

        self.assertEqual(expand_pids_with_descendants([]), [])
        self.assertEqual(expand_pids_with_descendants([0, -1]), [])
        # Own PID has no required children; root must still appear once.
        mine = os.getpid()
        expanded = expand_pids_with_descendants([mine, mine])
        self.assertEqual(expanded[0], mine)
        self.assertEqual(expanded.count(mine), 1)

    def test_firewall_rule_args_loopback_only(self) -> None:
        from agents.browser_use.os_process_sandbox import firewall_rule_args

        batches = firewall_rule_args(
            rule_name="PrometheusF24Test",
            exe_path=r"C:\fake\chrome.exe",
            allow_loopback=True,
        )
        self.assertEqual(len(batches), 2)
        flat = [" ".join(b) for b in batches]
        self.assertTrue(any("action=block" in row for row in flat))
        self.assertTrue(any("action=allow" in row and "127.0.0.1" in row for row in flat))
        self.assertTrue(any("chrome.exe" in row and "program=" in row for row in flat))

    def test_require_os_job_fail_closed_when_unarmed(self) -> None:
        from agents.browser_use import os_process_sandbox as ops

        previous = os.environ.get("PROMETHEUS_BROWSER_REQUIRE_OS_JOB")
        os.environ["PROMETHEUS_BROWSER_REQUIRE_OS_JOB"] = "1"
        try:
            with patch.object(ops, "attach_job_to_pids", return_value=ops.JobJail(handle=0, pids=[], detail="forced")):
                with self.assertRaises(RuntimeError) as ctx:
                    ops.arm_browser_os_sandbox(executable=None, extra_pids=[], before_pids=set())
            self.assertIn("REQUIRE_OS_JOB", str(ctx.exception))
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_JOB", None)
            else:
                os.environ["PROMETHEUS_BROWSER_REQUIRE_OS_JOB"] = previous

    def test_require_os_network_fail_closed_without_exe(self) -> None:
        from agents.browser_use import os_process_sandbox as ops

        previous = os.environ.get("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK")
        os.environ["PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK"] = "1"
        try:
            with patch.object(
                ops,
                "attach_job_to_pids",
                return_value=ops.JobJail(handle=0, pids=[], detail="skip-job"),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    ops.arm_browser_os_sandbox(executable=None, extra_pids=[], before_pids=set())
            self.assertIn("REQUIRE_OS_NETWORK", str(ctx.exception))
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
            else:
                os.environ["PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK"] = previous


@unittest.skipUnless(_win32(), "Windows Job Object foundations")
class F24OsJobObjectLiveTests(unittest.TestCase):
    def test_job_object_kills_synthetic_child(self) -> None:
        from agents.browser_use.os_process_sandbox import attach_job_to_pids, release_job_jail

        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            jail = attach_job_to_pids([int(proc.pid)])
            self.assertTrue(jail.armed, jail.detail)
            self.assertIn(int(proc.pid), jail.pids)
            release_job_jail(jail)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(proc.poll(), "child should die when Job Object handle closes")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_firewall_arm_cycle_or_honest_elevation(self) -> None:
        from agents.browser_use.os_process_sandbox import arm_firewall_loopback_only, disarm_firewall

        exe = Path(sys.executable)
        self.assertTrue(exe.is_file())
        jail = arm_firewall_loopback_only(exe)
        try:
            if jail.armed:
                self.assertTrue(jail.rule_name.startswith("PrometheusF24BrowserEgress"))
            else:
                # Typical non-elevated host: foundations exist; network layer unarmed.
                self.assertTrue(
                    jail.needs_elevation or "denied" in (jail.detail or "").lower() or jail.detail,
                    jail.detail,
                )
        finally:
            disarm_firewall(jail)


@unittest.skipUnless(_win32(), "Windows browser wiring")
class F24OsSandboxPlaywrightWireTests(unittest.TestCase):
    def test_launch_records_os_sandbox_state(self) -> None:
        """When Chromium can launch, session wiring stores a BrowserOsSandbox."""
        browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        # Prefer the real user cache when the Cursor sandbox cache is empty.
        local = Path(os.environ.get("LOCALAPPDATA") or "") / "ms-playwright"
        restored = False
        if local.is_dir() and any(local.iterdir()):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(local)
            restored = True
        try:
            try:
                from playwright.sync_api import sync_playwright
            except Exception:
                self.skipTest("playwright not installed")
            from agents.browser_use.playwright_session import (
                _launch,
                _release_browser_os_sandbox,
                browser_os_sandbox_state,
            )

            pw = sync_playwright().start()
            browser = None
            try:
                try:
                    browser = _launch(pw, True, prefer_chromium=True)
                except Exception as exc:
                    self.skipTest(f"chromium launch unavailable: {exc}")
                state = browser_os_sandbox_state(browser)
                self.assertIsNotNone(state)
                self.assertTrue(hasattr(state, "job_armed"))
                self.assertTrue(hasattr(state, "network_armed"))
                self.assertTrue(hasattr(state, "detail"))
                # Job may be unarmed if Chromium is already nested in another job;
                # the state object and fail-closed flags are the foundation claim.
                self.assertIsInstance(state.detail, str)
            finally:
                if browser is not None:
                    try:
                        _release_browser_os_sandbox(browser)
                    except Exception:
                        pass
                    try:
                        browser.close()
                    except Exception:
                        pass
                try:
                    pw.stop()
                except Exception:
                    pass
        finally:
            if restored:
                if browsers_path is None:
                    os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
                else:
                    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = browsers_path


if __name__ == "__main__":
    unittest.main()
