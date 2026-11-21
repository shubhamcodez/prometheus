"""Wave33: local NSIS packaging smoke (not installer upgrade E2E Go).

Validates evidence that a local Tauri/NSIS build produced 0.2.0 ARM64
setup artifacts on this workstation. Does **not** run the installer, does
**not** claim G6/F28 upgrade E2E Go, and skips binary checks when the
gitignored ``releases/*.exe`` files are absent (e.g. other machines/CI).
"""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_MD = ROOT / "docs" / "release" / "WAVE33-NSIS-LOCAL-BUILD.md"
EVIDENCE_JSON = ROOT / "docs" / "release" / "wave33-nsis-local-build.json"
RELEASES = ROOT / "releases"
TAURI_CONF = ROOT / "src-tauri" / "tauri.conf.json"
PE_PATH = ROOT / "src-tauri" / "target" / "release" / "Prometheus.exe"


def _pe_product_version(path: Path) -> str | None:
    """Best-effort ProductVersion from a Windows PE resource (UTF-16LE scan)."""
    data = path.read_bytes()
    # VS_VERSION_INFO often stores ProductVersion as UTF-16LE "0.2.0\0".
    if "0.2.0".encode("utf-16-le") in data:
        return "0.2.0"
    return None


class Wave33NsisLocalBuildSmokeTests(unittest.TestCase):
    def test_evidence_md_documents_build_and_residual(self):
        self.assertTrue(EVIDENCE_MD.is_file(), EVIDENCE_MD)
        text = EVIDENCE_MD.read_text(encoding="utf-8")
        self.assertIn("0.2.0", text)
        self.assertIn("Prometheus_0.2.0_arm64-setup.exe", text)
        self.assertIn("Not Go", text)
        self.assertIn("leap", text.lower())
        # Must not claim clean-machine upgrade Go.
        self.assertNotRegex(
            text.lower(),
            r"upgrade e2e\s+(is\s+)?go\b",
        )

    def test_evidence_json_lists_hashes_and_not_go_gates(self):
        self.assertTrue(EVIDENCE_JSON.is_file(), EVIDENCE_JSON)
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(str(payload.get("version") or ""), "0.2.0")
        self.assertEqual(str(payload.get("build_result") or "").lower(), "ok")
        arts = payload.get("artifacts") or []
        names = {str(a.get("path") or "") for a in arts}
        self.assertTrue(any("arm64-setup.exe" in n and "admin" not in n for n in names))
        self.assertTrue(any("arm64-setup-admin.exe" in n for n in names))
        for art in arts:
            if str(art.get("path") or "").endswith(".exe"):
                self.assertGreater(int(art.get("bytes") or 0), 1_000_000)
                sha = str(art.get("sha256") or "")
                self.assertEqual(len(sha), 64, art)
        gates = payload.get("gates") or {}
        self.assertIn("Not Go", str(gates.get("G6") or gates.get("g6") or "Not Go"))
        leap = str(gates.get("leap") or "")
        self.assertIn("#1", leap)

    def test_tauri_conf_still_0_2_0(self):
        conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
        self.assertEqual(str(conf.get("version") or ""), "0.2.0")

    def test_local_release_artifacts_when_present(self):
        user = RELEASES / "Prometheus_0.2.0_arm64-setup.exe"
        admin = RELEASES / "Prometheus_0.2.0_arm64-setup-admin.exe"
        if not user.is_file() or not admin.is_file():
            self.skipTest("gitignored NSIS artifacts not on this machine")
        self.assertGreater(user.stat().st_size, 1_000_000)
        self.assertGreater(admin.stat().st_size, 1_000_000)
        self.assertNotEqual(
            user.stat().st_size,
            admin.stat().st_size,
            "user and admin installer sizes should differ",
        )
        payload = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8"))
        by_name = {
            Path(str(a.get("path") or "")).name: a
            for a in (payload.get("artifacts") or [])
        }
        for path in (user, admin):
            meta = by_name.get(path.name)
            self.assertIsNotNone(meta, path.name)
            h = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            digest = h.hexdigest().upper()
            self.assertEqual(digest, str(meta.get("sha256") or "").upper())

    def test_prometheus_pe_version_stamp_when_present(self):
        if not PE_PATH.is_file():
            self.skipTest("Prometheus.exe release binary not built here")
        ver = _pe_product_version(PE_PATH)
        self.assertEqual(ver, "0.2.0")
        pe = json.loads(EVIDENCE_JSON.read_text(encoding="utf-8")).get("pe") or {}
        self.assertEqual(str(pe.get("product_version") or ""), "0.2.0")


if __name__ == "__main__":
    unittest.main()
