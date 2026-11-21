"""Wave34: local NSIS isolated install/upgrade smoke evidence (not G6 Go).

Validates documentation that Wave33 ARM64 setup.exe was smoke-tested with
silent ``/S /NS /D=<isolated>``, registry salvage around a live 0.1.6 install,
``/health`` packaged adjacency, second-boot token survival, and a second NSIS
reinstall — while recording that authenticated ``/ready`` returned 404 from the
bundled sidecar freeze.

Does **not** run the installer in CI, does **not** claim Authenticode /
clean-lab / G6 Go, and must not describe upgrade E2E as Go.
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_MD = ROOT / "docs" / "release" / "WAVE34-NSIS-ISOLATED-INSTALL.md"
EVIDENCE_JSON = ROOT / "docs" / "release" / "wave34-nsis-isolated-install.json"
CHECKLIST = (
    ROOT
    / "Prometheus_V5_Final_Engineering_Handoff"
    / "Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md"
)
NSIS = ROOT / "src-tauri" / "windows" / "installer.nsi"
BUILT_NSIS = ROOT / "src-tauri" / "target" / "release" / "nsis" / "arm64" / "installer.nsi"
RELEASES = ROOT / "releases"


class Wave34NsisIsolatedInstallSmokeTests(unittest.TestCase):
    def test_evidence_md_documents_isolated_smoke_and_ready_gap(self):
        self.assertTrue(EVIDENCE_MD.is_file(), EVIDENCE_MD)
        text = EVIDENCE_MD.read_text(encoding="utf-8")
        self.assertIn("Wave34", text)
        self.assertIn("/S", text)
        self.assertIn("/D=", text)
        self.assertIn("0.2.0", text)
        self.assertIn("/health", text)
        self.assertIn("/ready", text)
        self.assertIn("404", text)
        self.assertIn("registry", text.lower())
        self.assertIn("Not Go", text)
        self.assertIn("leap", text.lower())
        self.assertIn("#1", text)
        # Must not claim clean-machine / Authenticode / upgrade E2E Go.
        lowered = re.sub(r"\*+", "", text.lower())
        self.assertNotRegex(lowered, r"upgrade e2e\s+(is\s+)?go\b")
        self.assertNotRegex(lowered, r"clean[- ]lab(?:/signed)?(?:\s+install)?\s+e2e\s+(is\s+)?go\b")
        self.assertNotIn("g6 installer e2e is go", lowered)
        self.assertRegex(lowered, r"do\s+not\s+claim[^\n]{0,80}clean[- ]lab")

    def test_evidence_json_records_proofs_and_not_go_gates(self):
        self.assertTrue(EVIDENCE_JSON.is_file(), EVIDENCE_JSON)
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(int(payload.get("wave") or 0), 34)
        self.assertEqual(str(payload.get("version") or ""), "0.2.0")
        self.assertEqual(str(payload.get("install_result") or "").lower(), "ok")
        flags = str(payload.get("install_flags") or "")
        self.assertIn("/S", flags)
        self.assertIn("/D=", flags)
        proofs = payload.get("proofs") or {}
        self.assertIn("first_silent_install_exit", proofs)
        self.assertEqual(int(proofs["first_silent_install_exit"]), 0)
        self.assertEqual(str(proofs.get("isolated_prometheus_pe") or ""), "0.2.0")
        self.assertEqual(int(proofs["health_status"]), 200)
        self.assertEqual(int(proofs["ready_unauth_status"]), 401)
        self.assertEqual(int(proofs["ready_auth_status"]), 404)
        self.assertTrue(proofs.get("second_boot_token_survived"))
        self.assertEqual(int(proofs["nsis_reinstall_exit"]), 0)
        self.assertTrue(proofs.get("post_reinstall_token_survived"))
        gap = payload.get("ready_gap") or {}
        self.assertIn("404", str(gap.get("summary") or ""))
        gates = payload.get("gates") or {}
        self.assertIn("Not Go", str(gates.get("G6") or gates.get("g6") or "Not Go"))
        self.assertIn("Not Go", str(gates.get("F28_installer_E2E") or "Not Go"))
        self.assertIn("#1", str(gates.get("leap") or ""))

    def test_nsis_template_honors_d_override_branch(self):
        """``/D=`` is usable because placeholder branch is skipped when INSTDIR set.

        Prefer the source template: the last Wave33 admin build may overwrite
        ``target/.../nsis/arm64/installer.nsi`` with ``perMachine``.
        """
        path = NSIS if NSIS.is_file() else BUILT_NSIS
        self.assertTrue(path.is_file(), path)
        text = path.read_text(encoding="utf-8", errors="replace")
        self.assertIn("PLACEHOLDER_INSTALL_DIR", text)
        self.assertIn("$LOCALAPPDATA", text)
        # Default INSTDIR assignment is gated on still being the placeholder.
        self.assertIn('$INSTDIR == "${PLACEHOLDER_INSTALL_DIR}"', text)
        self.assertIn('${GetOptions} $CMDLINE "/NS"', text)
        self.assertIn('${GetOptions} $CMDLINE "/R"', text)

    def test_checklist_mentions_wave34_and_keeps_gates_not_go(self):
        self.assertTrue(CHECKLIST.is_file(), CHECKLIST)
        text = CHECKLIST.read_text(encoding="utf-8")
        self.assertIn("Wave34", text)
        self.assertIn("stale", text.lower())
        lowered = text.lower()
        # Gate rows must still deny installer E2E Go.
        self.assertIn("not go", lowered)
        self.assertIn("leap still #1", lowered.replace("**", ""))

    def test_setup_artifact_present_when_local(self):
        setup = RELEASES / "Prometheus_0.2.0_arm64-setup.exe"
        if not setup.is_file():
            self.skipTest("gitignored NSIS setup.exe not on this machine")
        self.assertGreater(setup.stat().st_size, 1_000_000)
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        self.assertIn("Prometheus_0.2.0_arm64-setup.exe", str(payload.get("artifact") or ""))


if __name__ == "__main__":
    unittest.main()
