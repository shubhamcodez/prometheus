"""G0 clean-clone + packaged data-dir upgrade fixtures (Prometheus 0.2.0).

Proves the strongest automated slice of Master Spec §23 G0 that can run without
a signed installer:

1. Fresh temp checkout of registries + surfaces validates with **0** silent
   UNKNOWN gaps and **0** launch-critical holes.
2. Synthetic packaged data-dir upgrade (legacy ``.secrets`` / ``.voice-logs`` +
   pre-schema YAML + custom-agent stub) renames layout, normalizes settings via
   ``config_schema``, and boots ``GET /health`` under ``PROMETHEUS_PACKAGED=1``.
3. Wave24 deepen: idempotent layout rename; upgraded data-dir ``GET /ready``
   handshake (G0∩F28) with the migrated token — still **not** a Tauri installer.

True Tauri installer / %APPDATA% upgrade E2E remains a documented residual.
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
SURFACE_YAML = ROOT / "docs" / "release" / "callable-surface-registry.yaml"
TRIGGER_YAML = ROOT / "docs" / "release" / "trigger-registry.yaml"
SURFACES_PKG = BACKEND / "surfaces"
SCHEMA_MOD = BACKEND / "config_schema.py"

# Keep in sync with test_g0_surface_registry floors.
MIN_SURFACE_COUNT = 200
MIN_SURFACE_ATTESTED = 40
# Two honest dynamic-only residuals (MCP runtime tools + workspace file slash).
MAX_EXPLICIT_UNKNOWN = 2


def _require_g0_artifacts() -> None:
    missing = [
        p.name
        for p in (SURFACE_YAML, TRIGGER_YAML, SURFACES_PKG / "registry.py", SCHEMA_MOD)
        if not p.exists()
    ]
    if missing:
        raise unittest.SkipTest(f"G0 fixture deps missing: {missing}")


def _seed_clean_clone(dest: Path) -> Path:
    """Materialize a minimal clean checkout that still carries G0 registries."""
    (dest / "backend" / "surfaces").mkdir(parents=True, exist_ok=True)
    (dest / "docs" / "release").mkdir(parents=True, exist_ok=True)
    for name in ("__init__.py", "attestation.py", "registry.py", "introspection.py"):
        src = SURFACES_PKG / name
        if src.is_file():
            shutil.copy2(src, dest / "backend" / "surfaces" / name)
    shutil.copy2(SURFACE_YAML, dest / "docs" / "release" / "callable-surface-registry.yaml")
    shutil.copy2(TRIGGER_YAML, dest / "docs" / "release" / "trigger-registry.yaml")
    shutil.copy2(SCHEMA_MOD, dest / "backend" / "config_schema.py")
    # Marker so the fixture can assert this is not the dirty main tree.
    (dest / "G0_CLEAN_CLONE_MARKER").write_text("prometheus-g0-clean-clone\n", encoding="utf-8")
    return dest


def _seed_legacy_packaged_data(data_dir: Path) -> dict:
    """Synthetic pre-0.2.0 packaged user data (redacted / no real secrets)."""
    secrets = data_dir / ".secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    # Strong hex (≥8 unique chars) so upgrade preserves the token instead of reminting.
    token = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    (secrets / "prometheus-api-token").write_text(token, encoding="utf-8")
    # Legacy hidden voice logs (layout rename peer of .secrets).
    voice = data_dir / ".voice-logs"
    voice.mkdir(parents=True, exist_ok=True)
    (voice / "session-g0.ndjson").write_text(
        '{"session":"g0-synthetic","events":0}\n',
        encoding="utf-8",
    )
    # Legacy settings: no schema_version, provider alias, confirm autonomy.
    legacy_yaml = (
        "llm_provider: claude\n"
        "run_mode: ask\n"
        "autonomy: confirm\n"
        "desktop_armed: false\n"
        "shell_enabled: false\n"
        "dreaming:\n"
        "  enabled: false\n"
        "  cloud_consent: false\n"
    )
    (data_dir / "prometheus-config.yaml").write_text(legacy_yaml, encoding="utf-8")
    identity = data_dir / "identity"
    identity.mkdir(parents=True, exist_ok=True)
    (identity / "USER.md").write_text("# USER\n\nSynthetic G0 upgrade fixture.\n", encoding="utf-8")
    # Legacy memory facts file (pre-items.jsonl) — redacted synthetic.
    memory = data_dir / "memory"
    memory.mkdir(parents=True, exist_ok=True)
    (memory / "facts.json").write_text(
        json.dumps({"facts": [{"key": "name", "value": "G0FixtureUser"}]}, indent=2),
        encoding="utf-8",
    )
    # Legacy custom-agent profile stub (durable profile, not a running process).
    agent_dir = data_dir / "custom_agents" / "g0-fixture-agent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / "agent.json").write_text(
        json.dumps(
            {
                "id": "g0-fixture-agent",
                "name": "G0 Fixture",
                "scope_ready": False,
                "tools": [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return {"token": token, "legacy_provider": "claude"}


class G0CleanCloneFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _require_g0_artifacts()

    def test_fresh_temp_checkout_registries_validate_without_unknown_gaps(self):
        from surfaces.attestation import LAUNCH_CRITICAL_SURFACE_IDS
        from surfaces.registry import coverage_report, validate_registry

        with tempfile.TemporaryDirectory(prefix="prom-g0-clone-") as td:
            clone = _seed_clean_clone(Path(td) / "checkout")
            self.assertTrue((clone / "G0_CLEAN_CLONE_MARKER").is_file())
            surface_yaml = clone / "docs" / "release" / "callable-surface-registry.yaml"
            trigger_yaml = clone / "docs" / "release" / "trigger-registry.yaml"
            self.assertTrue(surface_yaml.is_file())
            self.assertTrue(trigger_yaml.is_file())

            # Import surfaces from the clone tree so the fixture is not tied to
            # dirty-main module state beyond PYTHONPATH for this process.
            clone_backend = str(clone / "backend")
            sys.path.insert(0, clone_backend)
            try:
                # Drop cached surfaces modules so registry paths resolve via the
                # cloned package when callers import by name.
                for key in list(sys.modules):
                    if key == "surfaces" or key.startswith("surfaces."):
                        del sys.modules[key]
                import surfaces.registry as clone_registry  # noqa: WPS433

                result = clone_registry.validate_registry(surface_yaml)
            finally:
                if sys.path and sys.path[0] == clone_backend:
                    sys.path.pop(0)
                for key in list(sys.modules):
                    if key == "surfaces" or key.startswith("surfaces."):
                        del sys.modules[key]
                # Restore host-tree surfaces for sibling tests.
                if str(BACKEND) not in sys.path:
                    sys.path.insert(0, str(BACKEND))
                importlib.invalidate_caches()

            self.assertTrue(result["ok"], result.get("errors"))
            self.assertGreaterEqual(result["surface_count"], MIN_SURFACE_COUNT)
            report = result["report"]
            self.assertEqual(report.get("launch_critical_gaps"), [])
            self.assertLessEqual(
                report.get("by_attestation", {}).get("explicit_unknown", 0),
                MAX_EXPLICIT_UNKNOWN,
            )
            self.assertGreaterEqual(
                report.get("by_attestation", {}).get("surface_attested", 0),
                MIN_SURFACE_ATTESTED,
            )
            # Host validate_registry also checks the host trigger YAML; assert
            # the clone carries a filled trigger registry.
            ttext = trigger_yaml.read_text(encoding="utf-8")
            self.assertNotIn("misfire_policy: DEFINE", ttext)
            self.assertIn("policy_attested", ttext)

            # Re-check launch-critical against host list (same attestation module).
            host_report = coverage_report(SURFACE_YAML)
            self.assertEqual(host_report["launch_critical_gaps"], [])
            self.assertEqual(len(LAUNCH_CRITICAL_SURFACE_IDS), host_report["launch_critical_count"])


class G0PackagedDataDirUpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _require_g0_artifacts()

    def test_legacy_packaged_data_dir_upgrades_and_boots_health(self):
        from config_schema import CONFIG_SCHEMA_VERSION, validate_config_dict
        from surfaces.registry import validate_registry

        # Registry must still be clean when the upgrade path runs (G0 coupling).
        reg = validate_registry(SURFACE_YAML)
        self.assertTrue(reg["ok"], reg.get("errors"))

        with tempfile.TemporaryDirectory(prefix="prom-g0-upgrade-") as td:
            data_dir = Path(td) / "AppData" / "Prometheus"
            data_dir.mkdir(parents=True, exist_ok=True)
            seeded = _seed_legacy_packaged_data(data_dir)

            import config as cfg

            # Layout upgrade: .secrets → secrets (packaged data-root prep).
            cfg._rename_hidden_data_dirs(data_dir)
            self.assertTrue((data_dir / "secrets" / "prometheus-api-token").is_file())
            self.assertFalse((data_dir / ".secrets").exists())
            token_on_disk = (data_dir / "secrets" / "prometheus-api-token").read_text(encoding="utf-8").strip()
            self.assertEqual(token_on_disk, seeded["token"])

            # Settings upgrade: legacy overlay normalizes without inventing UNKNOWN.
            raw_text = (data_dir / "prometheus-config.yaml").read_text(encoding="utf-8")
            import yaml

            raw = yaml.safe_load(raw_text)
            self.assertNotIn("schema_version", raw or {})
            overlay, issues = validate_config_dict(raw, defaults=cfg._DEFAULTS)
            self.assertEqual(overlay.get("schema_version"), CONFIG_SCHEMA_VERSION)
            self.assertEqual(overlay.get("llm_provider"), "anthropic")  # claude → anthropic
            self.assertEqual(overlay.get("run_mode"), "ask")
            self.assertEqual(overlay.get("autonomy"), "confirm")
            # Alias rewrite is an issue note, not a hard failure.
            self.assertTrue(any("llm_provider" in i for i in issues) or overlay["llm_provider"] == "anthropic")

            # Persist stamped schema so a subsequent load looks like a post-upgrade install.
            stamped = dict(raw)
            stamped["schema_version"] = CONFIG_SCHEMA_VERSION
            stamped["llm_provider"] = overlay["llm_provider"]
            (data_dir / "prometheus-config.yaml").write_text(
                yaml.safe_dump(stamped, default_flow_style=False, sort_keys=False),
                encoding="utf-8",
            )

            env = {
                "PROMETHEUS_DATA_DIR": str(data_dir),
                "PROMETHEUS_PACKAGED": "1",
                "PROMETHEUS_API_TOKEN": "",
                "PROMETHEUS_API_TOKEN_PATH": str(data_dir / "secrets" / "prometheus-api-token"),
                "PROMETHEUS_BUILD_VERSION": "0.2.0",
            }
            live_yaml = data_dir / "prometheus-config.yaml"
            # Reset cached data-root resolution for this process.
            cfg._DATA_ROOT_RESOLVED = None
            cfg._CHECKOUT_MIGRATED = False
            if hasattr(cfg, "_invalidate_config_cache"):
                cfg._invalidate_config_cache()

            # e0ef7f3 freezes CONFIG_YAML at import; pin it to the synthetic
            # packaged data-dir the same way F25 tests retarget settings.
            with (
                patch.dict(os.environ, env, clear=False),
                patch.object(cfg, "CONFIG_YAML", live_yaml),
                patch.object(cfg, "_config_yaml_path", return_value=live_yaml),
                patch.object(cfg, "data_root", return_value=data_dir),
            ):
                if hasattr(cfg, "_invalidate_config_cache"):
                    cfg._invalidate_config_cache()
                self.assertTrue(cfg.is_packaged())
                provider = cfg.get_llm_provider()
                self.assertEqual(provider, "anthropic")
                # Suite conftest seeds Agent on get_run_mode for write tests.
                # Read the upgraded yaml merge so packaged Ask stays honest.
                merged = cfg._merged_config()
                run_mode = str(merged.get("run_mode") or "ask").strip().lower()
                self.assertEqual(run_mode, "ask")
                self.assertEqual(merged.get("llm_provider"), "anthropic")
                # No silent UNKNOWN-style holes in the settings layer we care about.
                self.assertNotEqual(str(merged.get("llm_provider") or "").upper(), "UNKNOWN")
                self.assertNotEqual(str(merged.get("run_mode") or "").upper(), "UNKNOWN")

                from fastapi.testclient import TestClient
                from main import app

                client = TestClient(app)
                health = client.get("/health")
                self.assertEqual(health.status_code, 200, health.text)
                body = health.json()
                self.assertEqual(body.get("status"), "ok")
                self.assertTrue(body.get("packaged"))

            # Cleanup module caches so other tests see a normal checkout root.
            cfg._DATA_ROOT_RESOLVED = None
            if hasattr(cfg, "_invalidate_config_cache"):
                cfg._invalidate_config_cache()

    def test_checkout_user_data_migration_fixture(self):
        """Dev clean-checkout path: repo-root runtime files move into user_data/."""
        import config as cfg

        with tempfile.TemporaryDirectory(prefix="prom-g0-migrate-") as td:
            repo = Path(td) / "repo"
            dest = repo / "user_data"
            (repo / "memory").mkdir(parents=True)
            (repo / "memory" / "facts.json").write_text("{}", encoding="utf-8")
            (repo / "identity").mkdir()
            (repo / "identity" / "USER.md").write_text("# USER\n", encoding="utf-8")
            (repo / "backend").mkdir()
            (repo / "backend" / "prometheus-config.yaml").write_text(
                "llm_provider: xai\nrun_mode: ask\n",
                encoding="utf-8",
            )
            dest.mkdir(parents=True)
            cfg._migrate_checkout_user_data(repo, dest)
            self.assertTrue((dest / "memory" / "facts.json").is_file())
            self.assertTrue((dest / "identity" / "USER.md").is_file())
            self.assertTrue((dest / "prometheus-config.yaml").is_file())
            self.assertFalse((repo / "memory").exists())
            self.assertFalse((repo / "backend" / "prometheus-config.yaml").exists())
            text = (dest / "prometheus-config.yaml").read_text(encoding="utf-8")
            self.assertIn("xai", text)

    def test_layout_upgrade_idempotent_and_preserves_voice_logs(self):
        """Wave24: second rename is a no-op; .voice-logs moves with .secrets."""
        import config as cfg

        with tempfile.TemporaryDirectory(prefix="prom-g0-idempotent-") as td:
            data_dir = Path(td) / "AppData" / "Prometheus"
            data_dir.mkdir(parents=True, exist_ok=True)
            seeded = _seed_legacy_packaged_data(data_dir)
            self.assertTrue((data_dir / ".secrets" / "prometheus-api-token").is_file())
            self.assertTrue((data_dir / ".voice-logs" / "session-g0.ndjson").is_file())

            cfg._rename_hidden_data_dirs(data_dir)
            self.assertTrue((data_dir / "secrets" / "prometheus-api-token").is_file())
            self.assertTrue((data_dir / "voice-logs" / "session-g0.ndjson").is_file())
            self.assertFalse((data_dir / ".secrets").exists())
            self.assertFalse((data_dir / ".voice-logs").exists())
            token1 = (data_dir / "secrets" / "prometheus-api-token").read_text(encoding="utf-8").strip()
            self.assertEqual(token1, seeded["token"])

            # Idempotent: re-run must not clobber or recreate hidden dirs.
            cfg._rename_hidden_data_dirs(data_dir)
            self.assertTrue((data_dir / "secrets" / "prometheus-api-token").is_file())
            self.assertTrue((data_dir / "voice-logs" / "session-g0.ndjson").is_file())
            self.assertFalse((data_dir / ".secrets").exists())
            self.assertFalse((data_dir / ".voice-logs").exists())
            token2 = (data_dir / "secrets" / "prometheus-api-token").read_text(encoding="utf-8").strip()
            self.assertEqual(token2, seeded["token"])
            voice = (data_dir / "voice-logs" / "session-g0.ndjson").read_text(encoding="utf-8")
            self.assertIn("g0-synthetic", voice)
            self.assertTrue((data_dir / "custom_agents" / "g0-fixture-agent" / "agent.json").is_file())

    def test_upgraded_packaged_data_dir_ready_handshake(self):
        """Wave24 G0∩F28: after synthetic layout upgrade, /ready verifies with token.

        Strongest automated packaged-upgrade + sidecar-identity slice without a
        signed Tauri installer. Does **not** claim installer E2E Go.
        """
        from config_schema import CONFIG_SCHEMA_VERSION, validate_config_dict
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        import config as cfg
        import yaml
        from auth.sidecar_handshake import reset_handshake_state_for_tests, verify_handshake
        from main import app

        with tempfile.TemporaryDirectory(prefix="prom-g0-ready-") as td:
            data_dir = Path(td) / "AppData" / "Prometheus"
            data_dir.mkdir(parents=True, exist_ok=True)
            seeded = _seed_legacy_packaged_data(data_dir)

            cfg._rename_hidden_data_dirs(data_dir)
            token_path = data_dir / "secrets" / "prometheus-api-token"
            self.assertTrue(token_path.is_file())
            self.assertEqual(token_path.read_text(encoding="utf-8").strip(), seeded["token"])

            raw = yaml.safe_load((data_dir / "prometheus-config.yaml").read_text(encoding="utf-8"))
            overlay, _issues = validate_config_dict(raw, defaults=cfg._DEFAULTS)
            stamped = dict(raw or {})
            stamped["schema_version"] = CONFIG_SCHEMA_VERSION
            stamped["llm_provider"] = overlay["llm_provider"]
            (data_dir / "prometheus-config.yaml").write_text(
                yaml.safe_dump(stamped, default_flow_style=False, sort_keys=False),
                encoding="utf-8",
            )

            nonce = "g0-wave24-upgrade-nonce"
            live_yaml = data_dir / "prometheus-config.yaml"
            env = {
                "PROMETHEUS_DATA_DIR": str(data_dir),
                "PROMETHEUS_PACKAGED": "1",
                "PROMETHEUS_API_TOKEN": "",
                "PROMETHEUS_API_TOKEN_PATH": str(token_path),
                "PROMETHEUS_BUILD_VERSION": "0.2.0",
                "PROMETHEUS_LAUNCH_NONCE": nonce,
            }
            cfg._DATA_ROOT_RESOLVED = None
            cfg._CHECKOUT_MIGRATED = False
            if hasattr(cfg, "_invalidate_config_cache"):
                cfg._invalidate_config_cache()
            lt._TOKEN = None
            reset_handshake_state_for_tests()

            try:
                with (
                    patch.dict(os.environ, env, clear=False),
                    patch.object(cfg, "CONFIG_YAML", live_yaml),
                    patch.object(cfg, "_config_yaml_path", return_value=live_yaml),
                    patch.object(cfg, "data_root", return_value=data_dir),
                ):
                    if hasattr(cfg, "_invalidate_config_cache"):
                        cfg._invalidate_config_cache()
                    self.assertTrue(cfg.is_packaged())
                    # Token must load from the *upgraded* secrets path (not .secrets).
                    token = lt.get_or_create_token()
                    self.assertEqual(token, seeded["token"])

                    client = TestClient(app)
                    health = client.get("/health")
                    self.assertEqual(health.status_code, 200, health.text)
                    self.assertEqual(health.json().get("status"), "ok")
                    self.assertTrue(health.json().get("packaged"))

                    denied = client.get("/ready")
                    self.assertEqual(denied.status_code, 401)

                    ready = client.get("/ready", headers={"X-Prometheus-Token": token})
                    self.assertEqual(ready.status_code, 200, ready.text)
                    body = ready.json()
                    self.assertEqual(body.get("product"), "prometheus")
                    self.assertEqual(body.get("launch_nonce"), nonce)
                    ok, reason = verify_handshake(
                        body,
                        expected_data_root=data_dir,
                        expected_launch_nonce=nonce,
                    )
                    self.assertTrue(ok, reason)
            finally:
                lt._TOKEN = None
                reset_handshake_state_for_tests()
                cfg._DATA_ROOT_RESOLVED = None
                if hasattr(cfg, "_invalidate_config_cache"):
                    cfg._invalidate_config_cache()


class G0UpgradeResidualDocumentationTests(unittest.TestCase):
    """Honesty: installer residual must stay documented until a release job runs it."""

    def test_evidence_documents_packaged_installer_residual(self):
        evidence = ROOT / "docs" / "release" / "g0-evidence.md"
        if not evidence.is_file():
            self.skipTest("g0-evidence.md missing")
        text = evidence.read_text(encoding="utf-8")
        self.assertIn("packaged", text.lower())
        # Must not claim full G0 Go from this fixture alone.
        self.assertIn("Not Go", text)
        self.assertTrue(
            "installer" in text.lower() or "Tauri" in text or "residual" in text.lower(),
            "evidence must call out installer / packaged residual",
        )


if __name__ == "__main__":
    unittest.main()
