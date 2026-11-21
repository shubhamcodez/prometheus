"""F25: settings YAML schema validation, atomic save, last-good, repair signal."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml


class SettingsYamlF25(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="prom-f25-")
        self.root = Path(self._td.name)
        self.live = self.root / "prometheus-config.yaml"
        self.patches = [
            patch("config.data_root", return_value=self.root),
            patch("config._config_yaml_path", return_value=self.live),
            patch("config.CONFIG_YAML", self.live),
        ]
        for p in self.patches:
            p.start()
        import config as cfg

        cfg._clear_settings_repair()
        cfg._invalidate_config_cache()
        self.cfg = cfg

    def tearDown(self):
        self.cfg._clear_settings_repair()
        self.cfg._invalidate_config_cache()
        for p in reversed(self.patches):
            p.stop()
        self._td.cleanup()

    def test_corrupt_yaml_loads_defaults_and_sets_repair(self):
        self.live.write_text("llm_provider: [unterminated\n", encoding="utf-8")
        merged = self.cfg._merged_config()
        repair = self.cfg.get_settings_repair()
        self.assertIsNotNone(repair)
        self.assertTrue(repair["needed"])
        self.assertEqual(repair["reason"], "corrupt_yaml")
        self.assertEqual(repair.get("recovered_from"), "defaults")
        self.assertEqual(merged.get("llm_provider"), self.cfg._DEFAULTS["llm_provider"])
        self.assertEqual(merged.get("run_mode"), self.cfg._DEFAULTS["run_mode"])
        self.assertTrue(self.live.is_file())
        self.assertTrue((self.root / "prometheus-config.yaml.corrupt").is_file())
        # Dreaming cloud_consent stays in defaults for F17 merge safety.
        self.assertIn("cloud_consent", merged.get("dreaming") or {})

    def test_corrupt_yaml_restores_last_good(self):
        good = {
            "schema_version": 1,
            "llm_provider": "xai",
            "run_mode": "agent",
            "autonomy": "confirm",
            "dreaming": {"enabled": False, "cloud_consent": True},
        }
        self.cfg._atomic_write_text(
            self.root / "prometheus-config.last-good.yaml",
            yaml.safe_dump(good, default_flow_style=False),
        )
        self.live.write_text("{ not: valid: yaml [[[\n", encoding="utf-8")
        merged = self.cfg._merged_config()
        repair = self.cfg.get_settings_repair()
        self.assertIsNotNone(repair)
        self.assertEqual(repair.get("recovered_from"), "last_good")
        self.assertEqual(merged.get("llm_provider"), "xai")
        self.assertEqual(merged.get("run_mode"), "agent")
        self.assertEqual((merged.get("dreaming") or {}).get("cloud_consent"), True)

    def test_roundtrip_valid_config(self):
        self.cfg._write_merged_yaml(
            {
                "llm_provider": "anthropic",
                "run_mode": "plan",
                "autonomy": "assist",
                "dreaming": {"enabled": True, "cloud_consent": True, "hour_local": 4},
            }
        )
        self.cfg._invalidate_config_cache()
        self.cfg._clear_settings_repair()
        text = self.live.read_text(encoding="utf-8")
        raw = yaml.safe_load(text)
        self.assertEqual(raw.get("schema_version"), 1)
        self.assertEqual(raw.get("llm_provider"), "anthropic")
        self.assertEqual(raw.get("run_mode"), "plan")
        self.assertEqual(raw.get("autonomy"), "assist")
        self.assertTrue((raw.get("dreaming") or {}).get("cloud_consent"))
        merged = self.cfg._merged_config()
        self.assertEqual(merged.get("llm_provider"), "anthropic")
        self.assertIsNone(self.cfg.get_settings_repair())
        last_good = yaml.safe_load((self.root / "prometheus-config.last-good.yaml").read_text(encoding="utf-8"))
        self.assertEqual(last_good.get("llm_provider"), "anthropic")

    def test_atomic_replace_does_not_truncate_on_failed_replace(self):
        original = "llm_provider: openai\nrun_mode: ask\nschema_version: 1\n"
        self.live.write_text(original, encoding="utf-8")
        real_replace = os.replace

        def boom(src, dst):
            raise OSError("simulated crash before replace")

        with patch("config.os.replace", side_effect=boom):
            with self.assertRaises(OSError):
                self.cfg._write_merged_yaml({"llm_provider": "xai", "run_mode": "agent"})
        # Live file must still be the original bytes (atomic replace never landed).
        self.assertEqual(self.live.read_text(encoding="utf-8"), original)
        # Temp file may remain; that is fine. Replace must not have emptied live.
        self.assertGreater(self.live.stat().st_size, 0)
        self.assertTrue(callable(real_replace))

    def test_acknowledge_clears_repair_flag(self):
        self.live.write_text("llm_provider: [broken\n", encoding="utf-8")
        self.cfg._merged_config()
        self.assertTrue(self.cfg.get_settings_repair())
        out = self.cfg.acknowledge_settings_repair()
        self.assertTrue(out.get("ok"))
        self.assertIsNone(self.cfg.get_settings_repair())


if __name__ == "__main__":
    unittest.main()
