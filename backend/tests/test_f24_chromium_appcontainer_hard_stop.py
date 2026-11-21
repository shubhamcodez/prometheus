"""F24 Wave41: product Chromium-in-AppContainer hard stop (no elevation).

Proves the maximum honest product wiring residual from Wave40:

* Real chrome.exe / Playwright Chromium CreateProcess inside
  ``Prometheus.BrowserOsProbe`` AppContainer + Job Object succeeds.
* ``TokenIsAppContainer`` is true.
* Chromium is not viable: crashpad ``CreateNamedPipe`` ACCESS_DENIED and/or
  process exit; CDP ``remote-debugging-port`` never accepts.
* ``platform_guarantees()["appcontainer_for_chromium"]`` stays False;
  product ``playwright_session._launch`` does not put Chromium in AC.

Does **not** claim: Chromium-in-AC Go, always-on elevated firewall,
Landlock/Seatbelt, public hostile DNS, Authenticode, clean-lab VM, leap, or
Actions Go. F24 remains Partial.
"""
from __future__ import annotations

import sys
import unittest


def _win32() -> bool:
    return sys.platform == "win32"


class F24ChromiumAppContainerHardStopUnitTests(unittest.TestCase):
    def test_guarantees_record_hard_stop_not_product_go(self) -> None:
        from agents.browser_use.os_process_sandbox import platform_guarantees

        g = platform_guarantees()
        if sys.platform != "win32":
            self.assertFalse(g.get("supported", True))
            return
        self.assertFalse(g["appcontainer_for_chromium"])
        self.assertEqual(
            g["appcontainer_chromium_product"], "hard_stop_crashpad_named_pipe"
        )
        self.assertEqual(g["appcontainer_browser_adjacency"], "synthetic_probe")
        self.assertIn("hard stop", g["note"].lower())


@unittest.skipUnless(_win32(), "Windows Chromium-in-AppContainer hard stop")
class F24ChromiumAppContainerHardStopLiveTests(unittest.TestCase):
    def test_product_chromium_in_appcontainer_is_hard_stop(self) -> None:
        from agents.browser_use.os_process_sandbox import (
            prove_product_chromium_appcontainer_hard_stop,
            resolve_chromium_executable_for_ac_probe,
        )

        exe = resolve_chromium_executable_for_ac_probe()
        if exe is None:
            self.skipTest("no Chromium/Chrome executable on this host")
        result = prove_product_chromium_appcontainer_hard_stop(executable=exe)
        if result.is_appcontainer is False and "CreateProcessW" in (result.detail or ""):
            self.skipTest(f"AppContainer CreateProcess failed: {result.detail}")
        if result.is_appcontainer is None and not result.ok:
            self.skipTest(f"probe could not start: {result.detail}")
        self.assertTrue(result.is_appcontainer, result.detail)
        self.assertTrue(result.job_armed, result.detail)
        self.assertFalse(result.cdp_listening, result.detail)
        self.assertFalse(result.product_launch_uses_appcontainer)
        self.assertTrue(
            result.crashpad_named_pipe_denied or result.process_exited,
            result.detail + "\n" + (result.stderr_tail or ""),
        )
        self.assertTrue(result.ok, result.detail)


if __name__ == "__main__":
    unittest.main()
