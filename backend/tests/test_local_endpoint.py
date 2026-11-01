"""Normalize and probe OpenAI-compatible localhost inference endpoints."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch
from urllib.error import URLError


class NormalizeEndpointTests(unittest.TestCase):
    def test_port_only(self):
        from agents.local_endpoint import normalize_endpoint

        self.assertEqual(normalize_endpoint("11434"), "http://127.0.0.1:11434/v1")
        self.assertEqual(normalize_endpoint("1234"), "http://127.0.0.1:1234/v1")

    def test_host_port(self):
        from agents.local_endpoint import normalize_endpoint

        self.assertEqual(normalize_endpoint("localhost:11434"), "http://localhost:11434/v1")
        self.assertEqual(normalize_endpoint("127.0.0.1:1234"), "http://127.0.0.1:1234/v1")

    def test_full_url_appends_v1(self):
        from agents.local_endpoint import normalize_endpoint

        self.assertEqual(
            normalize_endpoint("http://127.0.0.1:11434"),
            "http://127.0.0.1:11434/v1",
        )
        self.assertEqual(
            normalize_endpoint("http://localhost:1234/v1"),
            "http://localhost:1234/v1",
        )

    def test_rejects_non_loopback(self):
        from agents.local_endpoint import normalize_endpoint

        with self.assertRaises(ValueError):
            normalize_endpoint("http://example.com:11434/v1")
        with self.assertRaises(ValueError):
            normalize_endpoint("10.0.0.1:11434")

    def test_rejects_empty_and_bad_port(self):
        from agents.local_endpoint import normalize_endpoint

        with self.assertRaises(ValueError):
            normalize_endpoint("")
        with self.assertRaises(ValueError):
            normalize_endpoint("99999")


class ProbeEndpointTests(unittest.TestCase):
    def test_probe_lists_models(self):
        from agents.local_endpoint import probe_endpoint

        payload = json.dumps({"data": [{"id": "llama3.2"}, {"id": "qwen2.5"}]}).encode()

        class _Resp:
            def read(self, _n=None):
                return payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("agents.local_endpoint.urllib.request.urlopen", return_value=_Resp()):
            out = probe_endpoint("11434")
        self.assertTrue(out["ok"])
        self.assertEqual(out["base_url"], "http://127.0.0.1:11434/v1")
        self.assertEqual(out["model"], "llama3.2")
        self.assertEqual(out["models"], ["llama3.2", "qwen2.5"])

    def test_probe_unreachable(self):
        from agents.local_endpoint import probe_endpoint

        with patch(
            "agents.local_endpoint.urllib.request.urlopen",
            side_effect=URLError("down"),
        ):
            with self.assertRaises(RuntimeError):
                probe_endpoint("http://127.0.0.1:9/v1")


class ConnectEndpointTests(unittest.TestCase):
    def tearDown(self):
        from agents import local_models as lm

        with lm._LOCK:
            lm._RUNTIME.update(
                {
                    "llm": None,
                    "backend": None,
                    "model_id": None,
                    "chat_model": "local",
                    "remote_model": "",
                }
            )

    def test_connect_sets_runtime(self):
        from agents import local_models as lm
        from agents.local_endpoint import EXTERNAL_MODEL_ID

        probed = {
            "ok": True,
            "raw": "11434",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "llama3.2",
            "models": ["llama3.2"],
            "ready": True,
        }
        with (
            patch("agents.local_models.probe_endpoint", return_value=probed),
            patch("config.set_local_endpoint") as set_ep,
            patch("config.set_local_model_id") as set_mid,
            patch("config.set_llm_provider") as set_prov,
            patch("agents.models.local_client.refresh_chat_model_label"),
        ):
            out = lm.connect_endpoint("11434", model="llama3.2")
        set_ep.assert_called()
        set_mid.assert_called_with(EXTERNAL_MODEL_ID)
        set_prov.assert_called_with("local")
        self.assertTrue(out["ok"])
        self.assertEqual(lm.loaded_model_id(), EXTERNAL_MODEL_ID)
        self.assertEqual(lm._RUNTIME.get("backend"), "openai_compat")
        self.assertEqual(lm._RUNTIME.get("remote_model"), "llama3.2")
        self.assertEqual(lm._RUNTIME["llm"]["base_url"], "http://127.0.0.1:11434/v1")
        self.assertTrue(lm._RUNTIME["llm"].get("external"))


if __name__ == "__main__":
    unittest.main()
