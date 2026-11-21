"""Wave35: stale sidecar freeze fix evidence (bundled /ready 200 locally).

Validates documentation that Wave35 rebuilt PyInstaller sidecar to PE 0.2.0,
hardened ``-Fast`` against stamp/PE drift, republished ARM64 NSIS, and proved
authenticated ``GET /ready`` → 200 from the bundled sidecar under isolated
``/S /NS /D=`` install (registry salvage around live 0.1.6).

Does **not** claim Authenticode / clean-lab / G6 Go, and must not describe
installer E2E as Go.
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_MD = ROOT / "docs" / "release" / "WAVE35-SIDECAR-FREEZE.md"
EVIDENCE_JSON = ROOT / "docs" / "release" / "wave35-sidecar-freeze.json"
CHECKLIST = (
    ROOT
    / "Prometheus_V5_Final_Engineering_Handoff"
    / "Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md"
)
VERSION_TXT = ROOT / "backend" / "prometheus-backend.version.txt"
BUILD_PS1 = ROOT / "scripts" / "build-windows.ps1"
HANDSHAKE = ROOT / "backend" / "auth" / "sidecar_handshake.py"
DESKTOP = ROOT / "DESKTOP.md"
RELEASES = ROOT / "releases"
SIDECAR_BIN = (
    ROOT / "src-tauri" / "binaries" / "prometheus-backend-aarch64-pc-windows-msvc.exe"
)


class Wave35SidecarFreezeSmokeTests(unittest.TestCase):
    def test_evidence_md_documents_root_cause_fix_and_ready_200(self):
        self.assertTrue(EVIDENCE_MD.is_file(), EVIDENCE_MD)
        text = EVIDENCE_MD.read_text(encoding="utf-8")
        self.assertIn("Wave35", text)
        self.assertIn("-Fast", text)
        self.assertIn("0.1.3", text)
        self.assertIn("/ready", text)
        self.assertIn("200", text)
        self.assertIn("0.2.0", text)
        self.assertIn("Not Go", text)
        self.assertIn("leap", text.lower())
        self.assertIn("#1", text)
        lowered = re.sub(r"\*+", "", text.lower())
        self.assertNotRegex(lowered, r"g6\s+(is\s+)?go\b")
        self.assertNotRegex(lowered, r"clean[- ]lab(?:/signed)?(?:\s+install)?\s+e2e\s+(is\s+)?go\b")
        self.assertRegex(lowered, r"do\s+not\s+flip\s+go|remain not go|still \*\*#1\*\*|still #1")

    def test_evidence_json_records_ready_200_and_not_go_gates(self):
        self.assertTrue(EVIDENCE_JSON.is_file(), EVIDENCE_JSON)
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(int(payload.get("wave") or 0), 35)
        self.assertEqual(str(payload.get("version") or ""), "0.2.0")
        self.assertEqual(str(payload.get("build_result") or "").lower(), "ok")
        proofs = payload.get("proofs") or {}
        self.assertEqual(str(proofs.get("sidecar_pe_file_version") or ""), "0.2.0.0")
        self.assertEqual(int(proofs["ready_auth_status"]), 200)
        self.assertEqual(int(proofs["ready_unauth_status"]), 401)
        self.assertEqual(int(proofs["health_status"]), 200)
        self.assertEqual(str(proofs.get("ready_build_version") or ""), "0.2.0")
        self.assertTrue(proofs.get("ready_ok"))
        self.assertTrue(proofs.get("second_boot_token_survived"))
        self.assertEqual(int(proofs["nsis_reinstall_exit"]), 0)
        gates = payload.get("gates") or {}
        self.assertIn("Not Go", str(gates.get("G6") or gates.get("g6") or "Not Go"))
        self.assertIn("Not Go", str(gates.get("F28_installer_E2E") or "Not Go"))
        self.assertIn("#1", str(gates.get("leap") or ""))
        arts = payload.get("artifacts") or []
        self.assertTrue(any("arm64-setup.exe" in str(a.get("path") or "") for a in arts))
        for art in arts:
            if str(art.get("path") or "").endswith(".exe"):
                sha = str(art.get("sha256") or "")
                self.assertEqual(len(sha), 64, art)

    def test_version_txt_and_handshake_default_are_0_2_0(self):
        ver = VERSION_TXT.read_text(encoding="utf-8")
        self.assertIn("FileVersion', '0.2.0.0'", ver.replace('"', "'"))
        self.assertIn("filevers=(0, 2, 0, 0)", ver)
        hs = HANDSHAKE.read_text(encoding="utf-8")
        self.assertIn('DEFAULT_BUILD_VERSION = "0.2.0"', hs)

    def test_build_script_refuses_stale_fast_and_checks_pe(self):
        text = BUILD_PS1.read_text(encoding="utf-8")
        self.assertIn("-Fast refuses a stale sidecar", text)
        self.assertIn("Sidecar PE version mismatch", text)
        self.assertIn("Test-SavedStamp $sidecarStampPath $sidecarStamp", text)
        desk = DESKTOP.read_text(encoding="utf-8")
        self.assertIn("sidecar.stamp", desk)
        self.assertIn("FileVersion", desk)

    def test_checklist_mentions_wave35_and_keeps_gates_not_go(self):
        self.assertTrue(CHECKLIST.is_file(), CHECKLIST)
        text = CHECKLIST.read_text(encoding="utf-8")
        self.assertIn("Wave35", text)
        lowered = text.lower()
        self.assertIn("not go", lowered)
        self.assertIn("leap still #1", lowered.replace("**", ""))

    def test_local_artifacts_when_present(self):
        setup = RELEASES / "Prometheus_0.2.0_arm64-setup.exe"
        if not setup.is_file():
            self.skipTest("gitignored NSIS setup.exe not on this machine")
        self.assertGreater(setup.stat().st_size, 1_000_000)
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        by_name = {
            Path(str(a.get("path") or "")).name: a
            for a in (payload.get("artifacts") or [])
        }
        meta = by_name.get(setup.name)
        self.assertIsNotNone(meta)
        import hashlib

        h = hashlib.sha256()
        with setup.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        self.assertEqual(h.hexdigest().upper(), str(meta.get("sha256") or "").upper())
        if SIDECAR_BIN.is_file():
            pe = SIDECAR_BIN.read_bytes()
            self.assertIn("0.2.0.0".encode("utf-16-le"), pe)


if __name__ == "__main__":
    unittest.main()
