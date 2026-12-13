"""F19: GGUF preference, format validation, manifest integrity, binary pin."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _write_gguf(path: Path, extra: bytes = b"\x00" * 32) -> None:
    # Minimal header: magic + padding (not a real GGUF, enough for sniff).
    path.write_bytes(b"GGUF" + extra)


def _write_safetensors_like(path: Path) -> None:
    # 8-byte header length + JSON object — matches safetensors layout sniff.
    meta = b'{"__metadata__":{"format":"pt"}}'
    path.write_bytes(len(meta).to_bytes(8, "little") + meta)


class ChooseDownloadKindTests(unittest.TestCase):
    def test_catalog_gguf_preferred_without_llama_cpp_python(self):
        from agents.local_models import CATALOG, _choose_download_kind

        small = next(e for e in CATALOG if e.get("transformers_id") and e["id"] == "smollm2-360m-q8")
        with (
            patch("agents.local_models.llama_cpp_available", return_value=False),
            patch("agents.local_models.llama_server_available", return_value=False),
            patch("agents.local_models.transformers_available", return_value=True),
        ):
            self.assertEqual(_choose_download_kind(small), "gguf")

    def test_without_repo_id_may_use_transformers_when_available(self):
        from agents.local_models import _choose_download_kind

        entry = {
            "id": "custom-tf",
            "transformers_id": "org/model",
            "min_vram_gb": 2.0,
            "repo_id": None,
        }
        with (
            patch("agents.local_models.llama_cpp_available", return_value=False),
            patch("agents.local_models.llama_server_available", return_value=False),
            patch("agents.local_models.transformers_available", return_value=True),
        ):
            self.assertEqual(_choose_download_kind(entry), "transformers")

    def test_catalog_snapshot_resolves_to_the_gguf(self):
        from agents.local_models import CATALOG, _resolve_load_files

        entry = next(e for e in CATALOG if e["id"] == "phi35-mini-q4")
        rec = {
            "path": r"C:\models\transformers\phi35-mini-q4",
            "kind": "transformers",
        }
        with patch("agents.local_models._download_gguf", return_value=r"C:\models\phi.gguf") as download, patch(
            "agents.local_models._store_installed_gguf"
        ) as store:
            path, kind = _resolve_load_files(entry, rec)
        download.assert_called_once_with(entry)
        store.assert_called_once_with(entry, r"C:\models\phi.gguf")
        self.assertEqual(path, r"C:\models\phi.gguf")
        self.assertEqual(kind, "gguf")


class FormatValidatorTests(unittest.TestCase):
    def test_gguf_accepted_safetensors_rejected(self):
        from agents.model_manifest import FormatMismatchError, sniff_weight_format, validate_format

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gguf = root / "model.gguf"
            bad = root / "model.safetensors"
            _write_gguf(gguf)
            _write_safetensors_like(bad)
            self.assertEqual(sniff_weight_format(gguf), "gguf")
            self.assertEqual(sniff_weight_format(bad), "safetensors")
            self.assertEqual(validate_format(gguf, "gguf"), "gguf")
            with self.assertRaises(FormatMismatchError):
                validate_format(bad, "gguf")

    def test_activate_staged_rejects_wrong_format(self):
        from agents.model_manifest import FormatMismatchError, activate_staged

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            staged = root / "staged.bin"
            final = root / "active" / "model.gguf"
            _write_safetensors_like(staged)
            with self.assertRaises(FormatMismatchError):
                activate_staged(staged, final, expected_format="gguf")
            self.assertFalse(final.exists())

    def test_activate_staged_checksum_and_atomic(self):
        from agents.model_manifest import IntegrityError, activate_staged, sha256_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            staged = root / "staged.gguf"
            final = root / "models" / "model.gguf"
            _write_gguf(staged, b"payload-bytes")
            digest = sha256_file(staged)
            man = activate_staged(staged, final, expected_format="gguf", expected_sha256=digest)
            self.assertTrue(final.is_file())
            self.assertTrue(man.activated)
            self.assertEqual(man.sha256, digest)
            with self.assertRaises(IntegrityError):
                activate_staged(staged, final, expected_format="gguf", expected_sha256="0" * 64)

    def test_load_model_rejects_safetensors_for_gguf_catalog(self):
        from agents import local_models as lm

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = root / "weights.safetensors"
            _write_safetensors_like(bad)
            entry = next(e for e in lm.CATALOG if e["id"] == "smollm2-360m-q8")
            with (
                patch.object(lm, "catalog_entry", return_value=entry),
                patch.object(
                    lm,
                    "installed_record",
                    return_value={"id": entry["id"], "path": str(bad), "kind": "gguf"},
                ),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    lm.load_model(entry["id"])
            self.assertIn("GGUF", str(ctx.exception))


class BinaryPinTests(unittest.TestCase):
    def test_verify_binary_archive_enforces_pin(self):
        from agents.llama_cpp_bin import verify_binary_archive

        with tempfile.TemporaryDirectory() as td:
            archive = Path(td) / "llama.zip"
            archive.write_bytes(b"archive-bytes")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            self.assertEqual(verify_binary_archive(archive, {"sha256": digest, "size_bytes": len(b"archive-bytes")}), digest)
            with self.assertRaises(RuntimeError):
                verify_binary_archive(archive, {"sha256": "ab" * 32})
            # Failed pin deletes the corrupt archive.
            self.assertFalse(archive.exists())

    def test_pin_file_loads(self):
        from agents.llama_cpp_bin import load_binary_pin

        pin = load_binary_pin()
        self.assertIsInstance(pin, dict)
        self.assertIn("manifest_version", pin)


class OfflineColdStartTests(unittest.TestCase):
    def test_format_check_works_offline(self):
        """No network required to reject a mismatched local weight file."""
        from agents.model_manifest import FormatMismatchError, reject_wrong_format_for_catalog

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "offline.safetensors"
            _write_safetensors_like(path)
            entry = {"id": "x", "repo_id": "org/Model-GGUF", "engine": None}
            with self.assertRaises(FormatMismatchError):
                reject_wrong_format_for_catalog(entry, path)

    def test_manifest_roundtrip(self):
        from agents.model_manifest import ModelManifest, read_manifest, write_manifest

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "m.json"
            man = ModelManifest(
                model_id="demo",
                weight_format="gguf",
                sha256="abc",
                binary_version="b7000",
                binary_sha256="def",
            )
            write_manifest(path, man)
            loaded = read_manifest(path)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.model_id, "demo")
            self.assertEqual(loaded.binary_version, "b7000")
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["manifest_version"], 1)


if __name__ == "__main__":
    unittest.main()
