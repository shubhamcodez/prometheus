"""F01/F02: harness package tracking and prompt-stub quarantine."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


class HarnessPackageTrackingTests(unittest.TestCase):
    def test_gitignore_does_not_hide_backend_harness(self):
        root = _repo_root()
        proc = subprocess.run(
            ["git", "check-ignore", "-v", "backend/harness/store.py"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            1,
            msg=f"backend/harness must not be ignored: {proc.stdout!r} {proc.stderr!r}",
        )

    def test_harness_package_imports(self):
        import harness
        from harness import route_system
        from harness.store import PROMPT_BUNDLE_VERSION, prompt_bundle_hash

        self.assertTrue(callable(route_system))
        self.assertGreaterEqual(PROMPT_BUNDLE_VERSION, 1)
        self.assertEqual(len(prompt_bundle_hash({"chat": "hi"})), 64)
        self.assertTrue(hasattr(harness, "route_system"))


class PromptStubQuarantineTests(unittest.TestCase):
    def test_one_line_stub_is_quarantined_and_code_fallback_wins(self):
        from agents.coding_agent import _CODING_GEN_SYSTEM
        from harness.store import route_system, strip_prompt_meta

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                system = Path(tmp) / "harness" / "system"
                system.mkdir(parents=True)
                stub = system / "coding.md"
                stub.write_text("coding agent\n", encoding="utf-8")
                text = route_system("coding", _CODING_GEN_SYSTEM, include_decisions=False)
                self.assertIn("coding sandbox", text)
                quarantined = list(system.glob("coding.md.quarantined.*"))
                self.assertTrue(quarantined, "stub should be moved aside")
                self.assertEqual(quarantined[0].read_text(encoding="utf-8").strip(), "coding agent")
                self.assertTrue(stub.is_file())
                meta, body = strip_prompt_meta(stub.read_text(encoding="utf-8"))
                self.assertIsNotNone(meta)
                self.assertIn("coding sandbox", body)
                self.assertNotEqual(body.strip(), "coding agent")
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous

    def test_short_stub_fallbacks_are_not_persisted(self):
        from harness.store import route_system

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                text = route_system("desktop", "desktop agent", include_decisions=False)
                path = Path(tmp) / "harness" / "system" / "desktop.md"
                self.assertTrue(text.lstrip().startswith("desktop agent"))
                self.assertFalse(path.exists(), "stub fallbacks must not seed the data dir")
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous

    def test_clean_startup_seeds_versioned_real_prompt(self):
        from agents.coding_agent import _CODING_GEN_SYSTEM
        from harness.store import (
            fallback_sha256,
            prompt_bundle_hash,
            route_system,
            strip_prompt_meta,
        )

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                text = route_system("coding", _CODING_GEN_SYSTEM, include_decisions=False)
                path = Path(tmp) / "harness" / "system" / "coding.md"
                raw = path.read_text(encoding="utf-8")
                meta, body = strip_prompt_meta(raw)
                bundle = prompt_bundle_hash({"coding": body})
                self.assertIsNotNone(meta)
                self.assertEqual(meta["sha256"], fallback_sha256(_CODING_GEN_SYSTEM))
                self.assertIn("coding sandbox", text)
                self.assertIn("coding sandbox", body)
                self.assertEqual(len(bundle), 64)
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous

    def test_substantive_override_still_wins(self):
        from harness.store import route_system

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                system = Path(tmp) / "harness" / "system"
                system.mkdir(parents=True)
                (system / "prometheus.md").write_text(
                    "CUSTOM_ORCHESTRATOR_SENTINEL\n" + ("Keep planning carefully.\n" * 8),
                    encoding="utf-8",
                )
                text = route_system("prometheus", "FALLBACK CONSTANT " + ("x" * 200), include_decisions=False)
                self.assertIn("CUSTOM_ORCHESTRATOR_SENTINEL", text)
                self.assertNotIn("FALLBACK CONSTANT", text)
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous

    def test_validate_tree_flags_stub_system_prompts(self):
        from harness.validate import validate_tree

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "system").mkdir(parents=True)
            (root / "system" / "finance.md").write_text("finance agent\n", encoding="utf-8")
            (root / "guardrails.md").write_text("ok\n", encoding="utf-8")
            out = validate_tree(root)
        self.assertFalse(out["ok"])
        self.assertTrue(any("stub" in err for err in out["errors"]))


if __name__ == "__main__":
    unittest.main()
