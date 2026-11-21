"""F13 Wave47: Authenticode pipeline dry-run / fail-closed.

When a Code Signing cert/token exists, live sign+verify is attempted.
Otherwise the residual is exactly the missing cert — pipeline + tests remain.
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sign-authenticode.ps1"
TOOL = ROOT / "backend" / "tools" / "authenticode_sign.py"


class F13AuthenticodePipelineTests(unittest.TestCase):
    def test_script_and_tool_exist(self) -> None:
        self.assertTrue(SCRIPT.is_file(), SCRIPT)
        self.assertTrue(TOOL.is_file(), TOOL)
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("1.3.6.1.5.5.7.3.3", text)
        self.assertIn("PROMETHEUS_AUTHENTICODE", text)
        self.assertIn("signtool", text.lower())

    def test_assess_fail_closed_without_cert(self) -> None:
        from tools import authenticode_sign as auth

        with patch.object(auth, "find_signtool", return_value=Path("C:/kits/signtool.exe")):
            with patch.object(auth, "list_code_signing_thumbprints", return_value=[]):
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("PROMETHEUS_AUTHENTICODE_THUMBPRINT", None)
                    os.environ.pop("PROMETHEUS_AUTHENTICODE_PFX", None)
                    status = auth.assess_authenticode(dry_run=True)
        self.assertTrue(status.ok)  # dry-run assessment succeeds
        self.assertIn("Code Signing EKU", status.residual)
        self.assertIn("PROMETHEUS_AUTHENTICODE", status.residual)
        self.assertFalse(status.signed)

    def test_assess_fail_closed_live_without_cert(self) -> None:
        from tools import authenticode_sign as auth

        with patch.object(auth, "find_signtool", return_value=Path("C:/kits/signtool.exe")):
            with patch.object(auth, "list_code_signing_thumbprints", return_value=[]):
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("PROMETHEUS_AUTHENTICODE_THUMBPRINT", None)
                    os.environ.pop("PROMETHEUS_AUTHENTICODE_PFX", None)
                    status = auth.assess_authenticode(dry_run=False)
        self.assertFalse(status.ok)
        self.assertIn("Code Signing EKU", status.residual)

    def test_missing_signtool_fail_closed(self) -> None:
        from tools import authenticode_sign as auth

        with patch.object(auth, "find_signtool", return_value=None):
            status = auth.assess_authenticode(dry_run=True)
        self.assertFalse(status.ok)
        self.assertIn("signtool", status.residual.lower())

    def test_dry_run_ok_when_thumbprint_env_set(self) -> None:
        from tools import authenticode_sign as auth

        with tempfile_nsis_stub() as target:
            with patch.object(auth, "find_signtool", return_value=Path("C:/kits/signtool.exe")):
                with patch.object(auth, "list_code_signing_thumbprints", return_value=[]):
                    with patch.object(auth, "default_sign_target", return_value=target):
                        with patch.dict(
                            os.environ,
                            {"PROMETHEUS_AUTHENTICODE_THUMBPRINT": "ABC123"},
                            clear=False,
                        ):
                            status = auth.assess_authenticode(
                                target=target, dry_run=True
                            )
        self.assertTrue(status.ok)
        self.assertEqual(status.residual, "")
        self.assertIn("dry-run ok", status.detail)

    def test_live_host_assessment_records_honest_residual(self) -> None:
        from tools import authenticode_sign as auth

        status = auth.assess_authenticode(dry_run=True)
        out = auth.write_status_json(status)
        self.assertTrue(out.is_file())
        payload = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(int(payload["wave"]), 48)
        self.assertEqual(payload["finding"], "F13")
        # Wave48 may have created a local test Code Signing cert — either
        # fail-closed residual (no cert) or dry-run ok (cert/token present).
        if status.signtool and not status.certs and not status.thumbprint_env and not status.pfx_env:
            self.assertIn("Code Signing EKU", status.residual)
            self.assertTrue(status.ok)
            self.assertIn("Code Signing EKU", payload["residual"])
        elif status.certs or status.thumbprint_env or status.pfx_env:
            self.assertTrue(status.ok)
            self.assertEqual(status.residual, "")

    def test_wave48_test_signed_evidence_when_present(self) -> None:
        evidence = ROOT / "docs" / "release" / "wave48-f13-authenticode.json"
        if not evidence.is_file():
            self.skipTest("wave48 authenticode evidence not written yet")
        payload = json.loads(evidence.read_text(encoding="utf-8"))
        self.assertEqual(int(payload.get("wave")), 48)
        self.assertEqual(payload.get("finding"), "F13")
        if payload.get("verified"):
            self.assertEqual(payload.get("authenticode_status"), "Valid")
            self.assertIn("out-of-band", str(payload.get("production_ev_ov") or "").lower())


class _TempNsis:
    def __enter__(self) -> Path:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="prom-f13-sign-")
        path = Path(self._tmp.name) / "Prometheus_0.2.0_arm64-setup.exe"
        path.write_bytes(b"MZ-fake-nsis")
        return path

    def __exit__(self, *args) -> None:
        self._tmp.cleanup()


def tempfile_nsis_stub() -> _TempNsis:
    return _TempNsis()


if __name__ == "__main__":
    unittest.main()
