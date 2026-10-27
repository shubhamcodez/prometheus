"""Catalog variety plus cancel and delete for local models."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class LocalModelManageTests(unittest.TestCase):
    def test_catalog_spans_small_and_large(self):
        from agents.local_models import CATALOG, _catalog_tier, _public_entry

        self.assertGreaterEqual(len(CATALOG), 10)
        tiers = {_catalog_tier(e) for e in CATALOG}
        self.assertEqual(tiers, {"small", "medium", "large"})
        ids = {e["id"] for e in CATALOG}
        self.assertIn("smollm2-360m-q8", ids)
        self.assertIn("llama32-1b-q4", ids)
        self.assertIn("gemma2-2b-q4", ids)
        self.assertIn("llama31-8b-q4", ids)
        self.assertIn("qwen25-72b-q3", ids)
        row = _public_entry(CATALOG[0], usable_gb=8.0)
        self.assertIn(row["tier"], ("small", "medium", "large"))

    def test_cancel_when_idle_is_a_no_op(self):
        from agents import local_models as lm

        with lm._LOCK:
            lm._JOB.update(
                {
                    "status": "idle",
                    "progress": 0,
                    "message": "",
                    "model_id": "",
                    "error": "",
                    "cancel_requested": False,
                }
            )
        out = lm.cancel_download()
        self.assertFalse(out.get("ok"))
        self.assertIn("Nothing to cancel", out.get("error") or "")

    def test_cancel_flags_an_active_download(self):
        from agents import local_models as lm

        with lm._LOCK:
            lm._JOB.update(
                {
                    "status": "downloading",
                    "progress": 12,
                    "message": "Downloading…",
                    "model_id": "qwen25-7b-q4",
                    "error": "",
                    "cancel_requested": False,
                }
            )
        out = lm.cancel_download()
        self.assertTrue(out.get("ok"))
        self.assertTrue(lm._cancel_requested())
        self.assertIn("Cancel", out.get("message") or "")

    def test_hub_progress_raises_when_cancel_requested(self):
        from agents import local_models as lm

        with lm._LOCK:
            lm._JOB.update(
                {
                    "status": "downloading",
                    "progress": 0,
                    "message": "",
                    "model_id": "x",
                    "error": "",
                    "cancel_requested": False,
                }
            )
        bar = lm._HubProgress(total=100, desc="x.gguf")
        with lm._LOCK:
            lm._JOB["cancel_requested"] = True
        with self.assertRaises(lm.DownloadCancelled):
            bar.update(1)

    def test_hub_progress_exposes_tqdm_lock_api(self):
        from agents import local_models as lm

        lock = lm._HubProgress.get_lock()
        self.assertIsNotNone(lock)
        other = object()
        lm._HubProgress.set_lock(other)
        self.assertIs(lm._HubProgress.get_lock(), other)
        lm._HubProgress.set_lock(lock)

    def test_hub_progress_is_iterable(self):
        from agents import local_models as lm

        self.assertEqual(list(lm._HubProgress([1, 2, 3], desc="nums")), [1, 2, 3])

    def test_delete_removes_index_and_file(self):
        from agents import local_models as lm

        root = Path(tempfile.mkdtemp(prefix="prometheus-models-"))
        model = root / "models" / "demo.gguf"
        model.parent.mkdir(parents=True, exist_ok=True)
        model.write_bytes(b"gguf")
        with patch.object(lm, "data_root", return_value=root):
            with lm._LOCK:
                lm._RUNTIME.update(
                    {"llm": None, "backend": None, "model_id": None, "chat_model": "local"}
                )
                lm._JOB.update(
                    {
                        "status": "idle",
                        "progress": 0,
                        "message": "",
                        "model_id": "",
                        "error": "",
                        "cancel_requested": False,
                    }
                )
            idx = {"installed": {"smollm2-360m-q8": {"id": "smollm2-360m-q8", "path": str(model), "kind": "gguf"}}}
            lm._write_index(idx)
            self.assertTrue(lm.is_installed("smollm2-360m-q8"))
            out = lm.delete_model("smollm2-360m-q8")
            self.assertTrue(out.get("ok"))
            self.assertFalse(lm.is_installed("smollm2-360m-q8"))
            self.assertFalse(model.exists())

    def test_delete_blocked_while_that_model_downloads(self):
        from agents import local_models as lm

        root = Path(tempfile.mkdtemp(prefix="prometheus-models-"))
        model = root / "models" / "demo.gguf"
        model.parent.mkdir(parents=True, exist_ok=True)
        model.write_bytes(b"gguf")
        with patch.object(lm, "data_root", return_value=root):
            lm._write_index(
                {
                    "installed": {
                        "smollm2-360m-q8": {"id": "smollm2-360m-q8", "path": str(model), "kind": "gguf"}
                    }
                }
            )
            with lm._LOCK:
                lm._JOB.update(
                    {
                        "status": "downloading",
                        "progress": 5,
                        "message": "…",
                        "model_id": "smollm2-360m-q8",
                        "error": "",
                        "cancel_requested": False,
                    }
                )
            with self.assertRaises(RuntimeError):
                lm.delete_model("smollm2-360m-q8")


if __name__ == "__main__":
    unittest.main()
