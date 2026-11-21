"""G6 / S5 Wave32: synthetic packaged install drills (not Tauri/NSIS E2E Go).

Closes the strongest automated slice of Master Spec §23 G6 that can run without
a signed installer on a clean machine:

1. Fresh packaged data-dir install → seed defaults, mint token, ``/health`` + ``/ready``.
2. First-run / no-model / offline → no LLM keys; packaged runtime still healthy.
3. Corrupt settings → last-good restore under packaged data-dir.
4. Backup → wipe live → restore preserves token + identity + health.
5. Uninstall retains user data; explicit purge deletes it (mirrors NSIS checkbox).
6. Existing-user upgrade stamp survives a second packaged boot (G0 adjacency).

Does **not** claim: signed update, SBOM production review, true NSIS/Tauri
install+upgrade on %APPDATA%, or G6 / S5 Go. Claim evidence id
``g6_install_upgrade_uninstall`` stays unattested.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs" / "release" / "WAVE32-G6-SYNTHETIC-INSTALL.md"
G0_EVIDENCE = ROOT / "docs" / "release" / "g0-evidence.md"
CLAIM_YAML = ROOT / "docs" / "architecture" / "learning-claim-eligibility.yaml"
NSIS = ROOT / "src-tauri" / "windows" / "installer.nsi"


def _clear_cloud_key_env(env: dict) -> dict:
    """Ensure first-run offline drill is not poisoned by host cloud keys."""
    out = dict(env)
    for name in (
        "OPENAI_API_KEY",
        "XAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "DEEPSEEK_API_KEY",
        "ZAI_API_KEY",
        "MOONSHOT_API_KEY",
        "PROMETHEUS_API_TOKEN",
    ):
        out[name] = ""
    return out


def _packaged_env(data_dir: Path, *, nonce: str = "g6-wave32-nonce") -> dict:
    token_path = data_dir / "secrets" / "prometheus-api-token"
    return _clear_cloud_key_env(
        {
            "PROMETHEUS_DATA_DIR": str(data_dir),
            "PROMETHEUS_PACKAGED": "1",
            "PROMETHEUS_API_TOKEN_PATH": str(token_path),
            "PROMETHEUS_BUILD_VERSION": "0.2.0",
            "PROMETHEUS_LAUNCH_NONCE": nonce,
        }
    )


def _reset_cfg(cfg) -> None:
    cfg._DATA_ROOT_RESOLVED = None
    cfg._CHECKOUT_MIGRATED = False
    if hasattr(cfg, "_invalidate_config_cache"):
        cfg._invalidate_config_cache()
    if hasattr(cfg, "_clear_settings_repair"):
        cfg._clear_settings_repair()


class G6SyntheticInstallDrillTests(unittest.TestCase):
    def test_fresh_packaged_install_seeds_defaults_and_ready(self):
        """G6 fresh install (synthetic data-dir) — not NSIS E2E."""
        import auth.local_token as lt
        import config as cfg
        from auth.sidecar_handshake import reset_handshake_state_for_tests, verify_handshake
        from fastapi.testclient import TestClient
        from main import app

        with tempfile.TemporaryDirectory(prefix="prom-g6-fresh-") as td:
            data_dir = Path(td) / "AppData" / "Prometheus"
            data_dir.mkdir(parents=True, exist_ok=True)
            live_yaml = data_dir / "prometheus-config.yaml"
            self.assertFalse(live_yaml.exists())
            self.assertFalse((data_dir / "secrets").exists())

            env = _packaged_env(data_dir)
            _reset_cfg(cfg)
            lt._TOKEN = None
            reset_handshake_state_for_tests()

            try:
                with (
                    patch.dict(os.environ, env, clear=False),
                    patch.object(cfg, "CONFIG_YAML", live_yaml),
                    patch.object(cfg, "_config_yaml_path", return_value=live_yaml),
                    patch.object(cfg, "data_root", return_value=data_dir),
                ):
                    _reset_cfg(cfg)
                    self.assertTrue(cfg.is_packaged())
                    # Fresh packaged install seeds defaults into the empty data-dir.
                    cfg._seed_packaged_config()
                    self.assertTrue(live_yaml.is_file())
                    last_good = data_dir / "prometheus-config.last-good.yaml"
                    self.assertTrue(last_good.is_file())
                    raw = yaml.safe_load(live_yaml.read_text(encoding="utf-8"))
                    self.assertEqual(raw.get("run_mode"), cfg._DEFAULTS["run_mode"])
                    self.assertIn("schema_version", raw)

                    token = lt.get_or_create_token()
                    self.assertTrue(lt.is_strong_token(token))
                    self.assertTrue((data_dir / "secrets" / "prometheus-api-token").is_file())

                    client = TestClient(app)
                    health = client.get("/health")
                    self.assertEqual(health.status_code, 200, health.text)
                    self.assertTrue(health.json().get("packaged"))

                    denied = client.get("/ready")
                    self.assertEqual(denied.status_code, 401)
                    ready = client.get("/ready", headers={"X-Prometheus-Token": token})
                    self.assertEqual(ready.status_code, 200, ready.text)
                    body = ready.json()
                    ok, reason = verify_handshake(
                        body,
                        expected_data_root=data_dir,
                        expected_launch_nonce="g6-wave32-nonce",
                    )
                    self.assertTrue(ok, reason)
            finally:
                lt._TOKEN = None
                reset_handshake_state_for_tests()
                _reset_cfg(cfg)

    def test_first_run_no_model_offline_keys_absent_but_health_ok(self):
        """G6 first-run / no-model / offline posture under packaged data-dir."""
        import auth.local_token as lt
        import config as cfg
        from auth.sidecar_handshake import reset_handshake_state_for_tests
        from fastapi.testclient import TestClient
        from main import app

        with tempfile.TemporaryDirectory(prefix="prom-g6-firstrun-") as td:
            data_dir = Path(td) / "AppData" / "Prometheus"
            data_dir.mkdir(parents=True, exist_ok=True)
            live_yaml = data_dir / "prometheus-config.yaml"
            # Explicitly no llm-keys.json and no local GGUF pointer.
            self.assertFalse((data_dir / "secrets" / "llm-keys.json").exists())

            env = _packaged_env(data_dir, nonce="g6-firstrun")
            env["PROMETHEUS_OFFLINE"] = "1"
            _reset_cfg(cfg)
            lt._TOKEN = None
            reset_handshake_state_for_tests()

            try:
                with (
                    patch.dict(os.environ, env, clear=False),
                    patch.object(cfg, "CONFIG_YAML", live_yaml),
                    patch.object(cfg, "_config_yaml_path", return_value=live_yaml),
                    patch.object(cfg, "data_root", return_value=data_dir),
                ):
                    _reset_cfg(cfg)
                    cfg._seed_packaged_config()
                    token = lt.get_or_create_token()
                    keys = cfg.api_keys_status()
                    self.assertTrue(isinstance(keys, dict) and keys)
                    self.assertFalse(any(bool(v) for v in keys.values()), keys)
                    self.assertFalse((cfg.get_local_model_id() or "").strip())

                    client = TestClient(app)
                    health = client.get("/health")
                    self.assertEqual(health.status_code, 200)
                    runtime = client.get(
                        "/settings/runtime",
                        headers={"X-Prometheus-Token": token},
                    )
                    self.assertEqual(runtime.status_code, 200, runtime.text)
                    body = runtime.json()
                    self.assertTrue(body.get("packaged"))
                    rt_keys = body.get("keys") or {}
                    self.assertFalse(any(bool(v) for v in rt_keys.values()), rt_keys)
            finally:
                lt._TOKEN = None
                reset_handshake_state_for_tests()
                _reset_cfg(cfg)

    def test_corrupt_settings_recovers_last_good_under_packaged_data_dir(self):
        """G6 corrupt-settings drill on a packaged synthetic data-dir."""
        import config as cfg

        with tempfile.TemporaryDirectory(prefix="prom-g6-corrupt-") as td:
            data_dir = Path(td) / "AppData" / "Prometheus"
            data_dir.mkdir(parents=True, exist_ok=True)
            live_yaml = data_dir / "prometheus-config.yaml"
            good = {
                "schema_version": 1,
                "llm_provider": "xai",
                "run_mode": "ask",
                "autonomy": "confirm",
                "dreaming": {"enabled": False, "cloud_consent": False},
            }
            env = _packaged_env(data_dir, nonce="g6-corrupt")
            _reset_cfg(cfg)

            with (
                patch.dict(os.environ, env, clear=False),
                patch.object(cfg, "CONFIG_YAML", live_yaml),
                patch.object(cfg, "_config_yaml_path", return_value=live_yaml),
                patch.object(cfg, "data_root", return_value=data_dir),
            ):
                _reset_cfg(cfg)
                cfg._atomic_write_text(
                    data_dir / "prometheus-config.last-good.yaml",
                    yaml.safe_dump(good, default_flow_style=False),
                )
                live_yaml.write_text("{ not: valid: yaml [[[\n", encoding="utf-8")
                merged = cfg._merged_config()
                repair = cfg.get_settings_repair()
                self.assertIsNotNone(repair)
                self.assertEqual(repair.get("recovered_from"), "last_good")
                self.assertEqual(merged.get("llm_provider"), "xai")
                self.assertEqual(merged.get("run_mode"), "ask")
                self.assertTrue((data_dir / "prometheus-config.yaml.corrupt").is_file())
                self.assertTrue(live_yaml.is_file())
                _reset_cfg(cfg)

    def test_backup_restore_preserves_token_and_identity(self):
        """G6 backup/restore drill — filesystem copy, not installer snapshot."""
        import auth.local_token as lt
        import config as cfg
        from auth.sidecar_handshake import reset_handshake_state_for_tests
        from fastapi.testclient import TestClient
        from main import app

        with tempfile.TemporaryDirectory(prefix="prom-g6-backup-") as td:
            root = Path(td)
            data_dir = root / "AppData" / "Prometheus"
            backup_dir = root / "backup" / "Prometheus"
            data_dir.mkdir(parents=True, exist_ok=True)
            live_yaml = data_dir / "prometheus-config.yaml"

            env = _packaged_env(data_dir, nonce="g6-backup")
            _reset_cfg(cfg)
            lt._TOKEN = None
            reset_handshake_state_for_tests()

            try:
                with (
                    patch.dict(os.environ, env, clear=False),
                    patch.object(cfg, "CONFIG_YAML", live_yaml),
                    patch.object(cfg, "_config_yaml_path", return_value=live_yaml),
                    patch.object(cfg, "data_root", return_value=data_dir),
                ):
                    _reset_cfg(cfg)
                    cfg._seed_packaged_config()
                    token = lt.get_or_create_token()
                    identity = data_dir / "identity"
                    identity.mkdir(parents=True, exist_ok=True)
                    (identity / "USER.md").write_text(
                        "# USER\n\nG6 backup fixture.\n", encoding="utf-8"
                    )

                    # Backup while "installed".
                    if backup_dir.exists():
                        shutil.rmtree(backup_dir)
                    shutil.copytree(data_dir, backup_dir)
                    self.assertTrue((backup_dir / "secrets" / "prometheus-api-token").is_file())

                    # Simulate catastrophic live wipe (not uninstall).
                    for child in list(data_dir.iterdir()):
                        if child.is_dir():
                            shutil.rmtree(child)
                        else:
                            child.unlink()
                    self.assertFalse((data_dir / "secrets").exists())

                    # Restore.
                    for child in backup_dir.iterdir():
                        dest = data_dir / child.name
                        if child.is_dir():
                            shutil.copytree(child, dest)
                        else:
                            shutil.copy2(child, dest)

                    lt._TOKEN = None
                    _reset_cfg(cfg)
                    restored = lt.get_or_create_token()
                    self.assertEqual(restored, token)
                    self.assertIn(
                        "G6 backup fixture",
                        (data_dir / "identity" / "USER.md").read_text(encoding="utf-8"),
                    )

                    client = TestClient(app)
                    health = client.get("/health")
                    self.assertEqual(health.status_code, 200)
                    ready = client.get("/ready", headers={"X-Prometheus-Token": restored})
                    self.assertEqual(ready.status_code, 200, ready.text)
            finally:
                lt._TOKEN = None
                reset_handshake_state_for_tests()
                _reset_cfg(cfg)

    def test_uninstall_retains_user_data_until_explicit_purge(self):
        """G6 uninstall/data-retention — mirrors NSIS DeleteAppData checkbox semantics."""
        with tempfile.TemporaryDirectory(prefix="prom-g6-uninstall-") as td:
            root = Path(td)
            install_dir = root / "ProgramFiles" / "Prometheus"
            data_dir = root / "AppData" / "Prometheus"
            install_dir.mkdir(parents=True)
            data_dir.mkdir(parents=True)

            (install_dir / "Prometheus.exe").write_bytes(b"MZ-synthetic")
            (install_dir / "uninstall.exe").write_bytes(b"MZ-uninstaller")
            secrets = data_dir / "secrets"
            secrets.mkdir(parents=True)
            token = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
            (secrets / "prometheus-api-token").write_text(token, encoding="utf-8")
            (data_dir / "identity").mkdir()
            (data_dir / "identity" / "USER.md").write_text("# USER\nretain-me\n", encoding="utf-8")

            # Uninstall without DeleteAppData: remove install root only.
            shutil.rmtree(install_dir)
            self.assertFalse(install_dir.exists())
            self.assertTrue((data_dir / "secrets" / "prometheus-api-token").is_file())
            self.assertIn(
                "retain-me",
                (data_dir / "identity" / "USER.md").read_text(encoding="utf-8"),
            )

            # Explicit purge (checkbox = 1): remove AppData tree.
            shutil.rmtree(data_dir)
            self.assertFalse(data_dir.exists())

            # Honesty: NSIS template still documents the checkbox path.
            if NSIS.is_file():
                nsis = NSIS.read_text(encoding="utf-8", errors="replace")
                self.assertIn("DeleteAppDataCheckbox", nsis)
                self.assertIn("Delete app data if the checkbox is selected", nsis)

    def test_existing_user_upgrade_stamp_survives_second_boot(self):
        """G6 existing-user upgrade adjacency: schema stamp + token survive reboot."""
        import auth.local_token as lt
        import config as cfg
        from config_schema import CONFIG_SCHEMA_VERSION, validate_config_dict
        from auth.sidecar_handshake import reset_handshake_state_for_tests
        from fastapi.testclient import TestClient
        from main import app

        with tempfile.TemporaryDirectory(prefix="prom-g6-upgrade-") as td:
            data_dir = Path(td) / "AppData" / "Prometheus"
            data_dir.mkdir(parents=True)
            # Legacy layout (Wave24 seed shape).
            secrets = data_dir / ".secrets"
            secrets.mkdir()
            token = "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210"
            (secrets / "prometheus-api-token").write_text(token, encoding="utf-8")
            (data_dir / "prometheus-config.yaml").write_text(
                "llm_provider: claude\nrun_mode: ask\nautonomy: confirm\n",
                encoding="utf-8",
            )

            cfg._rename_hidden_data_dirs(data_dir)
            live_yaml = data_dir / "prometheus-config.yaml"
            raw = yaml.safe_load(live_yaml.read_text(encoding="utf-8"))
            overlay, _issues = validate_config_dict(raw, defaults=cfg._DEFAULTS)
            stamped = dict(raw or {})
            stamped["schema_version"] = CONFIG_SCHEMA_VERSION
            stamped["llm_provider"] = overlay["llm_provider"]
            live_yaml.write_text(
                yaml.safe_dump(stamped, default_flow_style=False, sort_keys=False),
                encoding="utf-8",
            )

            env = _packaged_env(data_dir, nonce="g6-upgrade")
            _reset_cfg(cfg)
            lt._TOKEN = None
            reset_handshake_state_for_tests()

            try:
                with (
                    patch.dict(os.environ, env, clear=False),
                    patch.object(cfg, "CONFIG_YAML", live_yaml),
                    patch.object(cfg, "_config_yaml_path", return_value=live_yaml),
                    patch.object(cfg, "data_root", return_value=data_dir),
                ):
                    _reset_cfg(cfg)
                    # First boot after upgrade.
                    t1 = lt.get_or_create_token()
                    self.assertEqual(t1, token)
                    client = TestClient(app)
                    self.assertEqual(client.get("/health").status_code, 200)

                    # Second boot: drop in-process caches (process restart).
                    lt._TOKEN = None
                    _reset_cfg(cfg)
                    t2 = lt.get_or_create_token()
                    self.assertEqual(t2, token)
                    merged = cfg._merged_config()
                    self.assertEqual(merged.get("schema_version"), CONFIG_SCHEMA_VERSION)
                    self.assertEqual(merged.get("llm_provider"), "anthropic")
                    self.assertEqual(client.get("/health").status_code, 200)
            finally:
                lt._TOKEN = None
                reset_handshake_state_for_tests()
                _reset_cfg(cfg)


class G6HonestyDocumentationTests(unittest.TestCase):
    def test_wave32_evidence_documents_residual_not_go(self):
        if not EVIDENCE.is_file():
            self.skipTest("WAVE32 evidence missing")
        text = EVIDENCE.read_text(encoding="utf-8")
        self.assertIn("Not Go", text)
        self.assertTrue(
            "installer" in text.lower() or "NSIS" in text or "Tauri" in text,
            "must name true installer residual",
        )
        self.assertIn("synthetic", text.lower())

    def test_g0_evidence_still_names_installer_residual(self):
        if not G0_EVIDENCE.is_file():
            self.skipTest("g0-evidence missing")
        text = G0_EVIDENCE.read_text(encoding="utf-8")
        self.assertIn("Not Go", text)
        self.assertTrue("installer" in text.lower() or "Tauri" in text)

    def test_claim_eligibility_g6_remains_unattested(self):
        if not CLAIM_YAML.is_file():
            self.skipTest("claim eligibility yaml missing")
        text = CLAIM_YAML.read_text(encoding="utf-8")
        self.assertIn("g6_install_upgrade_uninstall", text)
        # Fail closed: the evidence id must stay attested: false.
        block = text.split("g6_install_upgrade_uninstall", 1)[1][:200]
        self.assertIn("attested: false", block)


if __name__ == "__main__":
    unittest.main()
