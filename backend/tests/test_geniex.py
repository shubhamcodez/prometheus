"""GenieX is the Snapdragon engine. Other machines never select it."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agents.geniex_bin import (
    asset_url_ok,
    hexagon_present,
    model_request,
    pick_cli_asset,
    wants_geniex,
)


def _asset(**extra):
    row = {
        "name": "geniex-cli-setup-windows-arm64-v0.10.0.exe",
        "url": "https://qaihub-public-assets.s3.us-west-2.amazonaws.com/qai-hub-geniex/geniex-cli-setup-windows-arm64-v0.10.0.exe",
        "size": 1000,
        "sha256": "a" * 64,
        "kind": "cli-installer",
        "platform": "windows",
        "arch": "arm64",
    }
    row.update(extra)
    return row


class NpuContextTests(unittest.TestCase):
    def test_long_prompt_keeps_room_for_a_tool_call(self):
        from agents.npu_runtime import CONTEXT_LIMIT, fit_token_ids, generation_budget

        kept, new = generation_budget(3500, 1800)
        self.assertEqual(kept, 3500)
        self.assertLessEqual(kept + new - 1, CONTEXT_LIMIT)
        self.assertGreaterEqual(new, 1)

        kept, new = generation_budget(5000, 1800)
        self.assertLess(kept, 5000)
        self.assertLessEqual(kept + new - 1, CONTEXT_LIMIT)
        fitted = fit_token_ids(list(range(5000)), kept)
        self.assertEqual(len(fitted), kept)
        self.assertEqual(fitted[0], 0)
        self.assertEqual(fitted[-1], 4999)

    def test_short_prompt_is_not_cut(self):
        from agents.npu_runtime import fit_token_ids, generation_budget

        self.assertEqual(generation_budget(2146, 256), (2146, 256))
        self.assertEqual(fit_token_ids([1, 2, 3], 8), [1, 2, 3])


class GeniexGateTests(unittest.TestCase):
    def test_hexagon_is_qualcomm_npu_only(self):
        self.assertTrue(
            hexagon_present(
                [{"kind": "npu", "vendor": "qualcomm", "name": "Hexagon NPU"}]
            )
        )
        self.assertTrue(
            hexagon_present([{"kind": "npu", "vendor": "unknown", "name": "Snapdragon X NPU"}])
        )
        self.assertFalse(
            hexagon_present([{"kind": "npu", "vendor": "intel", "name": "Intel(R) AI Boost"}])
        )
        self.assertFalse(
            hexagon_present([{"kind": "npu", "vendor": "amd", "name": "AMD Ryzen AI"}])
        )
        self.assertFalse(
            hexagon_present([{"kind": "gpu", "vendor": "qualcomm", "name": "Adreno"}])
        )

    def test_other_platforms_do_not_download_geniex(self):
        devices = [{"kind": "npu", "vendor": "qualcomm", "name": "Hexagon"}]
        with (
            patch("agents.geniex_bin.sys.platform", "win32"),
            patch("agents.geniex_bin._is_arm64", return_value=False),
        ):
            self.assertFalse(wants_geniex(devices))
        with (
            patch("agents.geniex_bin.sys.platform", "darwin"),
            patch("agents.geniex_bin._is_arm64", return_value=True),
        ):
            self.assertFalse(wants_geniex(devices))

    def test_ensure_binary_refuses_without_hexagon(self):
        from agents.geniex_bin import ensure_binary

        with (
            patch("agents.geniex_bin.binary_path", return_value=None),
            patch("agents.geniex_bin.wants_geniex", return_value=False),
        ):
            with self.assertRaises(RuntimeError):
                ensure_binary()

    def test_asset_host_and_pick(self):
        self.assertEqual(asset_url_ok("http://example.com/geniex.exe"), "")
        self.assertEqual(
            asset_url_ok("https://github.com/qualcomm/GenieX/releases/download/v0/geniex.exe"),
            "",
        )
        manifest = {
            "assets": [
                _asset(),
                _asset(
                    kind="cli-archive",
                    platform="linux",
                    name="geniex-cli-linux-arm64-v0.10.0.tar.gz",
                    url="https://qaihub-public-assets.s3.us-west-2.amazonaws.com/qai-hub-geniex/geniex-cli-linux-arm64-v0.10.0.tar.gz",
                ),
                _asset(url="https://evil.example/geniex.exe"),
                _asset(sha256="short"),
                _asset(size=300_000_000),
            ]
        }
        windows = pick_cli_asset(manifest, platform_name="windows")
        linux = pick_cli_asset(manifest, platform_name="linux")
        self.assertEqual(windows["kind"], "cli-installer")
        self.assertEqual(linux["kind"], "cli-archive")

    def test_gguf_asks_for_catalog_quant_and_hub_bundle_stays_qairt(self):
        gguf = {
            "id": "qwen25-3b-q4",
            "repo_id": "bartowski/Qwen2.5-3B-Instruct-GGUF",
            "quant": "Q4_K_M",
        }
        spec = model_request(gguf, None)
        # QA-29: bartowski repos have no plain Q4_0; ask for the quant the catalog downloaded.
        self.assertEqual(spec["name"], "bartowski/Qwen2.5-3B-Instruct-GGUF:Q4_K_M")
        self.assertEqual(spec["hub"], "hf")
        self.assertEqual(spec["runtime"], "llama_cpp")

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "model-Q4_0.gguf"
            path.write_bytes(b"gguf")
            local = model_request(gguf, str(path))
        self.assertEqual(local["hub"], "localfs")
        self.assertEqual(local["runtime"], "llama_cpp")
        self.assertTrue(str(local["name"]).startswith("local/"))

        qairt = model_request(
            {
                "id": "qwen3-4b-qairt",
                "repo_id": "ai-hub-models/Qwen3-4B-Instruct-2507",
                "quant": "qairt",
                "runtime": "qairt",
            },
            None,
        )
        self.assertEqual(qairt["hub"], "aihub")
        self.assertEqual(qairt["runtime"], "qairt")
        self.assertNotIn(":Q4_0", qairt["name"])

    def test_catalog_hides_npu_bundle_without_hexagon(self):
        from agents.local_models import _best_for_gb, _visible_catalog

        hidden = _visible_catalog({"devices": [{"kind": "gpu", "vendor": "nvidia", "name": "RTX"}]})
        self.assertNotIn("qwen3-4b-qairt", {row["id"] for row in hidden})
        shown = _visible_catalog(
            {"devices": [{"kind": "npu", "vendor": "qualcomm", "name": "Hexagon"}]}
        )
        self.assertIn("qwen3-4b-qairt", {row["id"] for row in shown})
        self.assertNotEqual(_best_for_gb(8.0)["id"], "qwen3-4b-qairt")

    def test_npu_client_uses_geniex_when_it_is_healthy(self):
        from agents.models.npu_client import _Completions

        with (
            patch("agents.geniex_bin.completion_or_none", return_value='{"ok":true}'),
            patch("agents.npu_runtime.generate") as onnx,
        ):
            out = _Completions().create(messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(out.choices[0].message.content, '{"ok":true}')
        onnx.assert_not_called()

    def test_npu_client_keeps_the_onnx_loop_until_geniex_is_ready(self):
        from agents.models.npu_client import _Completions

        with (
            patch("agents.geniex_bin.completion_or_none", return_value=None),
            patch("agents.npu_runtime.generate", return_value="onnx") as onnx,
        ):
            out = _Completions().create(messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(out.choices[0].message.content, "onnx")
        onnx.assert_called_once()


if __name__ == "__main__":
    unittest.main()
