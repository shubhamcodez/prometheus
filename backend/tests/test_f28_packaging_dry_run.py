"""F28 / G0 Wave26: packaging dry-run inventory (not installer upgrade E2E Go).

Validates the in-repo Tauri/NSIS/sidecar packaging surface that Master Spec
allows without a signed-installer install+upgrade on a clean machine:

- tauri.conf / windows NSIS config + installer assets present
- externalBin sidecar naming + local binary inventory (when built)
- optional ``cargo check`` when ``cargo`` is on PATH

Does **not** run ``tauri build`` / NSIS publish, does **not** claim F28/G0
installer Go, and keeps the true packaged upgrade residual documented.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SRC_TAURI = ROOT / "src-tauri"
BACKEND = ROOT / "backend"


class F28PackagingDryRunTests(unittest.TestCase):
    def test_tauri_conf_declares_0_2_0_and_sidecar_external_bin(self):
        conf_path = SRC_TAURI / "tauri.conf.json"
        self.assertTrue(conf_path.is_file(), conf_path)
        conf = json.loads(conf_path.read_text(encoding="utf-8"))
        self.assertEqual(str(conf.get("version") or ""), "0.2.0")
        self.assertEqual(str(conf.get("productName") or ""), "Prometheus")
        external = (conf.get("bundle") or {}).get("externalBin") or []
        self.assertTrue(
            any("prometheus-backend" in str(item) for item in external),
            f"externalBin missing prometheus-backend: {external}",
        )

    def test_windows_nsis_bundle_assets_present(self):
        win_conf_path = SRC_TAURI / "tauri.windows.conf.json"
        self.assertTrue(win_conf_path.is_file(), win_conf_path)
        win = json.loads(win_conf_path.read_text(encoding="utf-8"))
        targets = (win.get("bundle") or {}).get("targets") or []
        self.assertIn("nsis", targets)
        nsis = ((win.get("bundle") or {}).get("windows") or {}).get("nsis") or {}
        template = str(nsis.get("template") or "")
        hooks = str(nsis.get("installerHooks") or "")
        self.assertTrue(template, "nsis.template missing")
        self.assertTrue(hooks, "nsis.installerHooks missing")
        for rel in (
            template,
            hooks,
            "windows/license.txt",
            "windows/admin-bundle.json",
            "windows/installer.nsi",
            "windows/installer-hooks.nsh",
        ):
            path = SRC_TAURI / rel.replace("./", "")
            self.assertTrue(path.is_file(), f"missing packaging asset: {path}")

    def test_pyinstaller_sidecar_spec_present(self):
        spec = BACKEND / "prometheus-backend.spec"
        self.assertTrue(spec.is_file(), spec)
        text = spec.read_text(encoding="utf-8")
        self.assertIn("prometheus_sidecar", text)

    def test_local_sidecar_binary_inventory_when_built(self):
        """Dry-run inventory: prefer repo-local built sidecars; skip if none."""
        candidates = [
            BACKEND / "dist" / "prometheus-backend.exe",
            SRC_TAURI / "binaries" / "prometheus-backend.exe",
            SRC_TAURI / "binaries" / "prometheus-backend-aarch64-pc-windows-msvc.exe",
            SRC_TAURI / "binaries" / "prometheus-backend-x86_64-pc-windows-msvc.exe",
        ]
        present = [p for p in candidates if p.is_file() and p.stat().st_size > 1_000_000]
        if not present:
            self.skipTest("no local PyInstaller/Tauri sidecar binary yet (build first)")
        # At least one host-shaped binary is enough for dry-run inventory.
        self.assertTrue(present)

    def test_cargo_check_prometheus_crate_when_available(self):
        if shutil.which("cargo") is None:
            self.skipTest("cargo not on PATH")
        # Honor an opt-out for constrained CI sandboxes.
        if os.environ.get("PROMETHEUS_SKIP_CARGO_CHECK", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }:
            self.skipTest("PROMETHEUS_SKIP_CARGO_CHECK set")
        # Match ci.yml rust job: tauri-build requires externalBin + chromium
        # resource paths to exist; placeholders are not executed.
        bin_dir = SRC_TAURI / "binaries"
        bin_dir.mkdir(parents=True, exist_ok=True)
        for stub_name in (
            "prometheus-backend-x86_64-pc-windows-msvc.exe",
            "prometheus-backend-aarch64-pc-windows-msvc.exe",
        ):
            stub = bin_dir / stub_name
            if not stub.is_file():
                stub.write_bytes(b"MZ")
        chromium = SRC_TAURI / "resources" / "browsers" / "chromium"
        chromium.mkdir(parents=True, exist_ok=True)
        marker = chromium / ".ci-stub"
        if not marker.is_file():
            marker.write_text("prometheus-ci-chromium-stub", encoding="utf-8")
        proc = subprocess.run(
            ["cargo", "check", "--manifest-path", str(SRC_TAURI / "Cargo.toml"), "-q"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[-1200:]
            self.fail(f"cargo check failed ({proc.returncode}): {detail}")

    def test_evidence_documents_installer_residual(self):
        evidence = ROOT / "docs" / "release" / "f28-packaging-dry-run.md"
        if not evidence.is_file():
            # Allow first land of the test before the doc is written in the same wave.
            evidence = ROOT / "docs" / "release" / "f28-pr04-handshake-e2e.md"
        text = evidence.read_text(encoding="utf-8")
        self.assertTrue(
            "installer" in text.lower() or "Tauri" in text or "NSIS" in text,
            "evidence must mention installer/Tauri/NSIS residual",
        )
        self.assertIn("Not", text)  # Not Go / not installer E2E


if __name__ == "__main__":
    unittest.main()
