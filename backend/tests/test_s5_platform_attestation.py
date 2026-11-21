"""Wave30 — S5 supported-platform capability attestation (fail-closed advertise)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PLATFORM_YAML = ROOT / "docs" / "architecture" / "supported-platform-capabilities.yaml"


class S5PlatformMatrixHonestyTests(unittest.TestCase):
    def test_normative_file_exists(self):
        self.assertTrue(PLATFORM_YAML.is_file(), PLATFORM_YAML)

    def test_no_platform_advertised_or_fully_tested(self):
        doc = yaml.safe_load(PLATFORM_YAML.read_text(encoding="utf-8"))
        platforms = doc.get("platforms") or []
        self.assertGreaterEqual(len(platforms), 3)
        for row in platforms:
            self.assertFalse(
                row.get("advertised_supported"),
                f"{row.get('id')} must not be advertised without G6 packaging proof",
            )
            self.assertNotEqual(
                str(row.get("evidence_status") or "").lower(),
                "tested",
                f"{row.get('id')} must not claim tested without packaging proof",
            )

    def test_windows_arm64_is_automated_partial_only(self):
        doc = yaml.safe_load(PLATFORM_YAML.read_text(encoding="utf-8"))
        row = next(r for r in doc["platforms"] if r["id"] == "windows-arm64")
        self.assertEqual(str(row.get("evidence_status")).lower(), "automated_partial")
        self.assertIs(row.get("advertised_supported"), False)

    def test_windows_x64_remains_untested_without_host_proof(self):
        doc = yaml.safe_load(PLATFORM_YAML.read_text(encoding="utf-8"))
        row = next(r for r in doc["platforms"] if r["id"] == "windows-x64")
        self.assertEqual(str(row.get("evidence_status")).lower(), "untested")
        self.assertIs(row.get("advertised_supported"), False)

    def test_evidence_status_levels_document_automated_partial(self):
        doc = yaml.safe_load(PLATFORM_YAML.read_text(encoding="utf-8"))
        levels = doc.get("evidence_status_levels") or {}
        self.assertIn("automated_partial", levels)
        self.assertIn("tested", levels)


class S5HostPlatformDetectionTests(unittest.TestCase):
    def test_detect_maps_win32_amd64(self):
        from release_gates.platform_capabilities import detect_host_platform_id

        self.assertEqual(
            detect_host_platform_id(sys_platform="win32", machine="AMD64"),
            "windows-x64",
        )

    def test_detect_maps_win32_arm64(self):
        from release_gates.platform_capabilities import detect_host_platform_id

        self.assertEqual(
            detect_host_platform_id(sys_platform="win32", machine="ARM64"),
            "windows-arm64",
        )

    def test_detect_maps_darwin_arm64(self):
        from release_gates.platform_capabilities import detect_host_platform_id

        self.assertEqual(
            detect_host_platform_id(sys_platform="darwin", machine="arm64"),
            "macos-arm64",
        )

    def test_detect_maps_linux_x86_64(self):
        from release_gates.platform_capabilities import detect_host_platform_id

        self.assertEqual(
            detect_host_platform_id(sys_platform="linux", machine="x86_64"),
            "linux-x64",
        )

    def test_live_host_id_is_matrix_member(self):
        from release_gates.platform_capabilities import (
            detect_host_platform_id,
            load_platform_capabilities,
        )

        host_id = detect_host_platform_id()
        doc = load_platform_capabilities()
        ids = {str(r.get("id")) for r in doc.get("platforms") or []}
        self.assertIn(host_id, ids, f"host {host_id} missing from matrix")


class S5AdvertiseStillFailClosedTests(unittest.TestCase):
    def test_windows_arm64_not_advertiseable(self):
        from release_gates.platform_capabilities import advertise_platform

        d = advertise_platform("windows-arm64")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "UNTESTED_PLATFORM")

    def test_windows_x64_not_advertiseable(self):
        from release_gates.platform_capabilities import advertise_platform

        d = advertise_platform("windows-x64")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "UNTESTED_PLATFORM")

    def test_automated_partial_surface_not_support_claim(self):
        from release_gates.platform_capabilities import platform_surface_status

        d = platform_surface_status("windows-arm64", "file_sandbox")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "SURFACE_UNAVAILABLE")

    def test_host_attested_allows_automated_partial(self):
        from release_gates.platform_capabilities import surface_host_attested

        d = surface_host_attested("windows-arm64", "secrets_store")
        self.assertTrue(d.ok)
        self.assertEqual(d.reason_code, "OK")

    def test_partial_desktop_not_host_attested(self):
        from release_gates.platform_capabilities import surface_host_attested

        d = surface_host_attested("windows-arm64", "desktop_control")
        self.assertFalse(d.ok)

    def test_updater_unavailable(self):
        from release_gates.platform_capabilities import (
            platform_surface_status,
            surface_host_attested,
        )

        self.assertFalse(platform_surface_status("windows-arm64", "updater").ok)
        self.assertFalse(surface_host_attested("windows-arm64", "updater").ok)

    def test_x64_surfaces_unavailable_without_host_proof(self):
        from release_gates.platform_capabilities import (
            platform_surface_status,
            surface_host_attested,
        )

        self.assertFalse(platform_surface_status("windows-x64", "file_sandbox").ok)
        self.assertFalse(surface_host_attested("windows-x64", "secrets_store").ok)


class S5ArchDivergenceTests(unittest.TestCase):
    def test_windows_x64_vs_arm64_divergence_detected(self):
        from release_gates.platform_capabilities import matrix_arch_divergence

        report = matrix_arch_divergence()
        self.assertTrue(report["has_divergence"])
        os_names = {d["os"] for d in report["divergences"]}
        self.assertIn("windows", os_names)
        win = next(d for d in report["divergences"] if d["os"] == "windows")
        by_id = {r["id"]: r["evidence_status"] for r in win["rows"]}
        self.assertEqual(by_id.get("windows-arm64"), "automated_partial")
        self.assertEqual(by_id.get("windows-x64"), "untested")


class S5PlatformReportTests(unittest.TestCase):
    def test_report_never_sets_s5_os_go(self):
        from release_gates.platform_capabilities import platform_capabilities_report

        report = platform_capabilities_report(run_probes=False)
        self.assertIs(report["s5_os_go"], False)
        self.assertFalse(report["any_platform_advertised"])
        self.assertFalse(report["host_advertise_ok"])
        self.assertIn("windows-arm64", report["automated_partial_ids"])
        self.assertNotIn("windows-x64", report["automated_partial_ids"])
        self.assertEqual(report["tested_ids"], [])
        self.assertEqual(report["support_claim_surface_ids"], [])

    def test_synthetic_tested_still_requires_advertised_flag(self):
        from release_gates.platform_capabilities import (
            advertise_platform,
            platform_capabilities_report,
        )

        doc = yaml.safe_load(PLATFORM_YAML.read_text(encoding="utf-8"))
        for row in doc["platforms"]:
            if row["id"] == "windows-arm64":
                row["evidence_status"] = "tested"
                row["advertised_supported"] = False
                break
        d = advertise_platform("windows-arm64", doc=doc)
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "NOT_ADVERTISED")
        report = platform_capabilities_report(doc=doc, run_probes=False)
        self.assertIs(report["s5_os_go"], False)


@unittest.skipUnless(sys.platform == "win32", "Windows host probes only")
class S5Win32HostProbeTests(unittest.TestCase):
    def test_job_object_probe(self):
        from release_gates.platform_capabilities import probe_job_object_api

        out = probe_job_object_api()
        self.assertTrue(out["ok"], out)

    def test_dpapi_probe(self):
        from release_gates.platform_capabilities import probe_dpapi_seal_open

        out = probe_dpapi_seal_open()
        self.assertTrue(out["ok"], out)
        self.assertFalse(out.get("skipped"))

    def test_data_root_probe(self):
        from release_gates.platform_capabilities import probe_data_root_contract

        out = probe_data_root_contract()
        self.assertTrue(out["ok"], out)

    def test_playwright_pin_probe(self):
        from release_gates.platform_capabilities import probe_playwright_pin_contract

        out = probe_playwright_pin_contract()
        self.assertTrue(out["ok"], out)

    def test_run_host_probes_ok_on_detected_windows(self):
        from release_gates.platform_capabilities import (
            detect_host_platform_id,
            platform_capabilities_report,
            run_host_capability_probes,
        )

        host_id = detect_host_platform_id()
        self.assertTrue(host_id.startswith("windows-"), host_id)
        # CI is windows-2022 x64; local Qualcomm checkouts are arm64. Use the
        # detected host — never hard-code one arch.
        self.assertIn(host_id, {"windows-x64", "windows-arm64"}, host_id)
        result = run_host_capability_probes(platform_id=host_id)
        report = platform_capabilities_report(run_probes=True)
        self.assertIs(report["s5_os_go"], False)
        self.assertEqual(report["host_platform_id"], host_id)
        # windows-x64 has no proof_probes in the matrix yet (untested). arm64
        # runs the host probe set when declared.
        if result.get("reason_code") == "PROBE_FAILED" and "no proof_probes" in str(
            result.get("detail") or ""
        ):
            self.assertEqual(host_id, "windows-x64", result)
            self.assertEqual(result.get("probe_count"), 0, result)
            return
        self.assertTrue(result["ok"], result)
        self.assertGreaterEqual(result["probe_count"], 3)
        self.assertTrue(report["host_probes"]["ok"], report["host_probes"])
        self.assertIn("file_sandbox", report["host_attested_surface_ids"])
        self.assertIn("secrets_store", report["host_attested_surface_ids"])
        self.assertNotIn("desktop_control", report["host_attested_surface_ids"])
        self.assertNotIn("updater", report["host_attested_surface_ids"])

    def test_refuse_non_host_platform_attestation(self):
        from release_gates.platform_capabilities import (
            detect_host_platform_id,
            run_host_capability_probes,
        )

        host_id = detect_host_platform_id()
        sibling = "windows-arm64" if host_id == "windows-x64" else "windows-x64"
        # Refuse attesting macOS or the unproven sibling arch from this host.
        for other in ("macos-arm64", sibling):
            result = run_host_capability_probes(platform_id=other)
            self.assertFalse(result["ok"], other)
            self.assertEqual(result["reason_code"], "HOST_PLATFORM_MISMATCH", other)


class S5ClaimEligibilityStillClosedTests(unittest.TestCase):
    def test_supported_multi_os_and_s5_still_ineligible(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        for claim_id in ("supported_multi_os", "s5_gate_go"):
            d = evaluate_public_claim(claim_id)
            self.assertFalse(d.ok, claim_id)


if __name__ == "__main__":
    unittest.main()
