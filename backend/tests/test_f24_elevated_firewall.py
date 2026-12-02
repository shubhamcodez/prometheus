"""F24 Wave47: always-on elevated firewall path + REQUIRE fail-closed.

Proves:

* ``platform_guarantees`` maps Landlock/Seatbelt → Windows primitives and
  does **not** claim Linux/macOS Done.
* ``network_jail_required`` is true when elevated / REQUIRE / ALWAYS_ON.
* Non-elevated + REQUIRE/ALWAYS_ON fail-closes with arm-script hint.
* Elevated path: live arm+prove when elevation is available; otherwise
  honest fail-closed / dry-run evidence.

Does **not** claim Landlock/Seatbelt Done, leap, or S0–S5 Go.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
ARM_SCRIPT = ROOT / "scripts" / "arm-f24-elevated-firewall.ps1"


def _win32() -> bool:
    return sys.platform == "win32"


class F24ElevatedFirewallUnitTests(unittest.TestCase):
    def test_platform_guarantees_map_landlock_seatbelt_windows_only(self) -> None:
        from agents.browser_use.os_process_sandbox import platform_guarantees

        from agents.browser_use.os_process_sandbox import _landlock_linux_proved

        g = platform_guarantees()
        self.assertIn("landlock_linux_done", g)
        self.assertIn("seatbelt_macos_done", g)
        # Wave106: Landlock may be proved via WSL evidence/marker; do not hard-false.
        self.assertEqual(bool(g["landlock_linux_done"]), bool(_landlock_linux_proved()))
        self.assertFalse(g["seatbelt_macos_done"])
        if _win32():
            self.assertTrue(g["supported"])
            self.assertTrue(g["always_on_elevated_firewall"])
            self.assertEqual(
                g["landlock_equivalent"],
                "job_object_kill_on_close_plus_descendant_assign",
            )
            self.assertIn("firewall", g["seatbelt_equivalent"])
            self.assertIn("job_object", g["seatbelt_equivalent"])
            self.assertIn("appcontainer", g["seatbelt_equivalent"])
            self.assertIn("arm-f24-elevated-firewall.ps1", g["arm_script"])
            self.assertIn("windows_primitives", g)
            note = str(g.get("note") or "").lower()
            self.assertIn("not linux landlock", note)
            self.assertIn("not macos seatbelt", note)
        else:
            self.assertFalse(g["supported"])

    def test_network_jail_required_flags(self) -> None:
        from agents.browser_use import os_process_sandbox as ops

        with patch.object(ops, "is_process_elevated", return_value=False):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
                os.environ.pop("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON", None)
                self.assertFalse(ops.network_jail_required(elevated=False))
            with patch.dict(
                os.environ, {"PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK": "1"}, clear=False
            ):
                self.assertTrue(ops.network_jail_required(elevated=False))
            with patch.dict(
                os.environ,
                {"PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON": "1"},
                clear=False,
            ):
                self.assertTrue(ops.network_jail_required(elevated=False))
            self.assertTrue(ops.network_jail_required(elevated=True))

    def test_fail_closed_message_points_at_arm_script(self) -> None:
        from agents.browser_use.os_process_sandbox import (
            elevated_firewall_fail_closed_message,
        )

        msg = elevated_firewall_fail_closed_message(
            detail="access is denied", needs_elevation=True
        )
        self.assertIn("arm-f24-elevated-firewall.ps1", msg)
        self.assertIn("elevation required", msg.lower())

    def test_require_always_on_fail_closed_when_firewall_unarmed(self) -> None:
        from agents.browser_use import os_process_sandbox as ops

        previous_req = os.environ.get("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK")
        previous_always = os.environ.get("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON")
        os.environ["PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON"] = "1"
        os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
        try:
            with patch.object(ops, "is_process_elevated", return_value=False):
                with patch.object(
                    ops,
                    "attach_job_to_pids",
                    return_value=ops.JobJail(handle=0, pids=[], detail="skip"),
                ):
                    with patch.object(
                        ops,
                        "arm_firewall_loopback_only",
                        return_value=ops.FirewallJail(
                            rule_name="t",
                            exe_path=str(sys.executable),
                            armed=False,
                            detail="access is denied",
                            needs_elevation=True,
                        ),
                    ):
                        with self.assertRaises(RuntimeError) as ctx:
                            ops.arm_browser_os_sandbox(
                                executable=sys.executable,
                                extra_pids=[],
                                before_pids=set(),
                            )
            text = str(ctx.exception)
            self.assertIn("arm-f24-elevated-firewall.ps1", text)
            self.assertIn("elevation", text.lower())
        finally:
            if previous_req is None:
                os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
            else:
                os.environ["PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK"] = previous_req
            if previous_always is None:
                os.environ.pop("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON", None)
            else:
                os.environ["PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON"] = previous_always

    def test_elevated_path_requires_firewall_even_without_flags(self) -> None:
        from agents.browser_use import os_process_sandbox as ops

        previous_req = os.environ.get("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK")
        previous_always = os.environ.get("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON")
        os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
        os.environ.pop("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON", None)
        try:
            with patch.object(ops, "is_process_elevated", return_value=True):
                with patch.object(
                    ops,
                    "attach_job_to_pids",
                    return_value=ops.JobJail(handle=1, pids=[1], detail="armed"),
                ):
                    with patch.object(
                        ops,
                        "arm_firewall_loopback_only",
                        return_value=ops.FirewallJail(
                            rule_name="t",
                            exe_path=str(sys.executable),
                            armed=False,
                            detail="unexpected",
                            needs_elevation=False,
                        ),
                    ):
                        with patch.object(ops, "release_browser_os_sandbox"):
                            with self.assertRaises(RuntimeError) as ctx:
                                ops.arm_browser_os_sandbox(
                                    executable=sys.executable,
                                    extra_pids=[],
                                    before_pids=set(),
                                )
            self.assertIn("elevated firewall required", str(ctx.exception).lower())
        finally:
            if previous_req is None:
                os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
            else:
                os.environ["PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK"] = previous_req
            if previous_always is None:
                os.environ.pop("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON", None)
            else:
                os.environ["PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON"] = previous_always

    def test_elevated_path_succeeds_when_firewall_armed(self) -> None:
        from agents.browser_use import os_process_sandbox as ops

        previous_req = os.environ.get("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK")
        previous_always = os.environ.get("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON")
        os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
        os.environ.pop("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON", None)
        try:
            with patch.object(ops, "is_process_elevated", return_value=True):
                with patch.object(
                    ops,
                    "attach_job_to_pids",
                    return_value=ops.JobJail(handle=1, pids=[42], detail="armed"),
                ):
                    with patch.object(
                        ops,
                        "arm_firewall_loopback_only",
                        return_value=ops.FirewallJail(
                            rule_name="PrometheusF24BrowserEgress-test",
                            exe_path=str(sys.executable),
                            armed=True,
                            detail="armed loopback-only",
                        ),
                    ):
                        state = ops.arm_browser_os_sandbox(
                            executable=sys.executable,
                            extra_pids=[],
                            before_pids=set(),
                        )
            self.assertTrue(state.network_armed)
            self.assertIn("elevated=yes", state.detail)
            self.assertIn("network_required=yes", state.detail)
        finally:
            if previous_req is None:
                os.environ.pop("PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK", None)
            else:
                os.environ["PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK"] = previous_req
            if previous_always is None:
                os.environ.pop("PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON", None)
            else:
                os.environ["PROMETHEUS_BROWSER_OS_NETWORK_ALWAYS_ON"] = previous_always

    def test_arm_script_exists(self) -> None:
        self.assertTrue(ARM_SCRIPT.is_file(), ARM_SCRIPT)
        text = ARM_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("advfirewall", text)
        self.assertIn("RunAs", text)
        self.assertIn("DevAdmin", text)
        self.assertIn("Prove", text)
        self.assertIn("1.1.1.1", text)


@unittest.skipUnless(_win32(), "Windows elevation / firewall")
class F24ElevatedFirewallLiveHonestyTests(unittest.TestCase):
    def test_live_elevation_or_fail_closed_dry_run_script(self) -> None:
        from agents.browser_use.os_process_sandbox import is_process_elevated

        elevated = is_process_elevated()
        # Dry-run never prompts UAC; exit 0 when elevated, 3 when not.
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ARM_SCRIPT),
                "-DryRun",
                "-ExePath",
                sys.executable,
                "-EvidenceName",
                "wave48-f24-elevated-firewall-dryrun.json",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if elevated:
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            # Live arm+prove when elevated (agent environment).
            armed = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ARM_SCRIPT),
                    "-NoElevate",
                    "-ExePath",
                    sys.executable,
                    "-RulePrefix",
                    "PrometheusF24BrowserEgress-Wave47Test",
                ],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            try:
                self.assertEqual(armed.returncode, 0, armed.stdout + armed.stderr)
            finally:
                subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(ARM_SCRIPT),
                        "-NoElevate",
                        "-Disarm",
                        "-RulePrefix",
                        "PrometheusF24BrowserEgress-Wave47Test",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
        else:
            self.assertEqual(
                completed.returncode,
                3,
                "non-elevated dry-run must fail-closed with exit 3",
            )
            self.assertIn("elevated=False", completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
