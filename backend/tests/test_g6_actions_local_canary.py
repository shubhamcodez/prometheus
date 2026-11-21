"""Wave49 — G6/F20 Actions local canary pack + S0 packaging inventory.

Closes the strongest **in-repo** Actions readiness slice without leap-push:

- ``.github/workflows/ci.yml`` declares ``workflow_dispatch.inputs.break_canary``
  and wires ``PROMETHEUS_CI_CANARY_BREAK`` on the backend-unit pytest step
- Wave95: ``s0-local-readiness`` job runs ``s0_local_readiness.py`` + honesty tests
- local red/green canary module remains the F20 oracle
- S0 packaging inventory: tree versions aligned at 0.2.0; local NSIS
  artifacts inventoried; post-leap HEAD product baseline 0.2.0 (Wave97)

Does **not** claim Actions green/red URLs, G6 Go, or S0–S5 Go.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
CANARY = ROOT / "backend" / "tests" / "test_ci_canary.py"
S0_AGG = ROOT / "docs" / "release" / "s0_local_readiness.py"
RELEASES = ROOT / "releases"
VERSION_FILES = (
    ROOT / "package.json",
    ROOT / "frontend" / "package.json",
    ROOT / "backend" / "pyproject.toml",
    ROOT / "src-tauri" / "Cargo.toml",
    ROOT / "src-tauri" / "tauri.conf.json",
)
PRE_LEAP_PIN = "e0ef7f39b3044726a1cd1e79b3c22f968d2ddb93"
REQUIRED_JOBS = (
    "backend-unit",
    "s0-local-readiness",
    "offline-eval",
    "frontend-lint",
    "rust-check",
)


def _load_ci() -> dict:
    raw = CI_YML.read_text(encoding="utf-8")
    doc = yaml.safe_load(raw)
    assert isinstance(doc, dict), "ci.yml must parse to a mapping"
    return doc


def _pkg_version(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return str(json.loads(text).get("version") or "")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else ""


class G6ActionsLocalCanaryTests(unittest.TestCase):
    def test_ci_yml_declares_tiered_jobs(self):
        doc = _load_ci()
        self.assertEqual(doc.get("name"), "CI")
        jobs = doc.get("jobs") or {}
        for job_id in REQUIRED_JOBS:
            self.assertIn(job_id, jobs, f"missing job {job_id}")

    def test_ci_yml_runs_s0_local_readiness_aggregator(self):
        """Wave95 — post-leap Actions must exercise the Wave94 aggregator."""
        self.assertTrue(S0_AGG.is_file(), S0_AGG)
        doc = _load_ci()
        jobs = doc.get("jobs") or {}
        self.assertIn("s0-local-readiness", jobs)
        raw = CI_YML.read_text(encoding="utf-8")
        self.assertIn("s0_local_readiness.py", raw)
        self.assertIn("--skip-unittest", raw)
        self.assertIn("tests.test_s0_local_readiness", raw)
        self.assertIn("s0-local-readiness-last.json", raw)

    def test_workflow_dispatch_break_canary_input(self):
        doc = _load_ci()
        on = doc.get("on") or doc.get(True) or {}
        # PyYAML may parse bare `on:` oddly; also accept top-level true key.
        if not isinstance(on, dict) or "workflow_dispatch" not in on:
            # Fall back to raw text for the boolean input block.
            raw = CI_YML.read_text(encoding="utf-8")
            self.assertIn("workflow_dispatch:", raw)
            self.assertIn("break_canary:", raw)
            self.assertIn("type: boolean", raw)
            return
        wd = on.get("workflow_dispatch") or {}
        inputs = (wd.get("inputs") or {}) if isinstance(wd, dict) else {}
        self.assertIn("break_canary", inputs)
        bc = inputs["break_canary"]
        self.assertEqual(str(bc.get("type") or ""), "boolean")
        self.assertFalse(bool(bc.get("default")))

    def test_pytest_step_wires_canary_env(self):
        raw = CI_YML.read_text(encoding="utf-8")
        self.assertIn("PROMETHEUS_CI_CANARY_BREAK", raw)
        self.assertIn("inputs.break_canary", raw)
        self.assertIn("workflow_dispatch", raw)
        # Guard: default path must not hard-code break=1.
        self.assertNotRegex(
            raw,
            r"(?m)^\s*PROMETHEUS_CI_CANARY_BREAK:\s*['\"]?1['\"]?\s*$",
        )

    def test_canary_module_green_by_default(self):
        self.assertTrue(CANARY.is_file(), CANARY)
        env = os.environ.copy()
        env.pop("PROMETHEUS_CI_CANARY_BREAK", None)
        env["PYTHONPATH"] = str(ROOT / "backend")
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_ci_canary", "-q"],
            cwd=str(ROOT / "backend"),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_canary_module_deliberate_red(self):
        env = os.environ.copy()
        env["PROMETHEUS_CI_CANARY_BREAK"] = "1"
        env["PYTHONPATH"] = str(ROOT / "backend")
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_ci_canary", "-q"],
            cwd=str(ROOT / "backend"),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertNotEqual(proc.returncode, 0, "deliberate red must be nonzero")

    def test_s0_packaging_inventory_versions_aligned_on_tree(self):
        versions = {str(p.relative_to(ROOT)): _pkg_version(p) for p in VERSION_FILES}
        self.assertTrue(all(v == "0.2.0" for v in versions.values()), versions)
        pe = (ROOT / "backend" / "prometheus-backend.version.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn("0.2.0.0", pe)
        self.assertIn("filevers=(0, 2, 0, 0)", pe)

    def test_s0_packaging_inventory_releases_and_post_leap_head(self):
        self.assertTrue(RELEASES.is_dir(), RELEASES)
        names = sorted(p.name for p in RELEASES.iterdir() if p.is_file())
        # Installer .exe blobs are gitignored; tracked .sig rows are the
        # Actions inventory when the binary is not present on the runner.
        def has_setup(prefix: str) -> bool:
            return any(
                n.startswith(prefix)
                and (n.endswith(".exe") or n.endswith(".exe.sig"))
                for n in names
            )

        self.assertTrue(has_setup("Prometheus_0.2.0_arm64-setup"), names)
        self.assertTrue(has_setup("Prometheus_0.1.6_arm64-setup"), names)
        # x64 ship still absent on this ARM64 host inventory.
        self.assertFalse(
            any("_x64-setup" in n for n in names),
            f"unexpected x64 installer in inventory: {names}",
        )
        head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), text=True
        ).strip()
        self.assertNotEqual(head, PRE_LEAP_PIN)
        raw = subprocess.check_output(
            ["git", "show", "HEAD:package.json"], cwd=str(ROOT), text=True
        )
        committed = json.loads(raw).get("version")
        self.assertEqual(committed, "0.2.0")


if __name__ == "__main__":
    unittest.main()
