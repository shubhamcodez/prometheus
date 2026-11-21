"""Signed/versioned local model manifests and format integrity (F19).

Downloads land in a staging path, are checksummed and format-sniffed, then
atomically activated. A safetensors (or other wrong-format) artifact is
rejected when the catalog expects GGUF — before load.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional

# GGUF little-endian magic. Safetensors files are JSON-headered and never start
# with these four bytes.
GGUF_MAGIC = b"GGUF"
SAFETENSORS_HINT = b'{"'

MANIFEST_VERSION = 1


@dataclass
class ModelManifest:
    model_id: str
    revision: str = ""
    weight_format: str = "gguf"  # gguf | safetensors | qairt | onnx
    quantization: str = ""
    context_window: int = 0
    expected_ram_gb: float = 0.0
    expected_vram_gb: float = 0.0
    backend: str = "llama_server"
    binary_version: str = ""
    binary_sha256: str = ""
    sha256: str = ""
    size_bytes: int = 0
    license: str = ""
    locale: str = ""
    known_risks: list[str] = field(default_factory=list)
    path: str = ""
    activated: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["manifest_version"] = MANIFEST_VERSION
        return data

    @classmethod
    def from_dict(cls, raw: Any) -> "ModelManifest":
        if not isinstance(raw, dict):
            raise ValueError("manifest must be an object")
        known = {item.name for item in fields(cls)}
        payload = {k: raw[k] for k in known if k in raw}
        return cls(**payload)


class FormatMismatchError(ValueError):
    """Weight bytes do not match the declared format."""


class IntegrityError(ValueError):
    """Checksum or size does not match the manifest."""


def sniff_weight_format(path: str | Path, *, peek: int = 16) -> str:
    """Return ``gguf``, ``safetensors``, or ``unknown`` from file bytes."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    with p.open("rb") as handle:
        head = handle.read(max(4, peek))
    if head.startswith(GGUF_MAGIC):
        return "gguf"
    # safetensors: 8-byte little-endian header length, then JSON starting with {
    if len(head) >= 9 and head[8:9] == b"{":
        return "safetensors"
    if head.lstrip().startswith(b"{"):
        # Small/truncated headers still look like JSON.
        name = p.name.lower()
        if name.endswith(".safetensors") or b"dtype" in head or b"__metadata__" in head:
            return "safetensors"
    suffix = p.suffix.lower()
    if suffix == ".gguf":
        return "unknown"  # extension alone is untrusted
    if suffix == ".safetensors":
        return "safetensors"
    return "unknown"


def validate_format(path: str | Path, expected: str) -> str:
    """Sniff ``path`` and raise FormatMismatchError when it disagrees with expected."""
    want = (expected or "gguf").strip().lower()
    got = sniff_weight_format(path)
    if want == "gguf" and got != "gguf":
        raise FormatMismatchError(
            f"Expected GGUF weights but found {got or 'unknown'} at {path}"
        )
    if want == "safetensors" and got not in ("safetensors",):
        raise FormatMismatchError(
            f"Expected safetensors weights but found {got or 'unknown'} at {path}"
        )
    if want not in ("gguf", "safetensors", "qairt", "onnx") and got not in (want, "unknown"):
        raise FormatMismatchError(f"Expected {want} but found {got} at {path}")
    return got


def sha256_file(path: str | Path, *, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def verify_checksum(path: str | Path, expected_sha256: str, *, size_bytes: int | None = None) -> str:
    """Return the file digest; raise IntegrityError on mismatch."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    if size_bytes is not None and p.stat().st_size != int(size_bytes):
        raise IntegrityError(
            f"Size mismatch for {p}: got {p.stat().st_size}, expected {size_bytes}"
        )
    got = sha256_file(p)
    expect = (expected_sha256 or "").strip().lower()
    if expect and got != expect:
        raise IntegrityError(f"Checksum mismatch for {p}")
    return got


def staging_dir(root: str | Path, model_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (model_id or "model"))
    path = Path(root) / "staging" / safe
    path.mkdir(parents=True, exist_ok=True)
    return path


def activate_staged(
    staged_path: str | Path,
    final_path: str | Path,
    *,
    expected_format: str = "gguf",
    expected_sha256: str = "",
) -> ModelManifest:
    """Validate staged bytes, then atomically replace ``final_path``."""
    staged = Path(staged_path)
    final = Path(final_path)
    validate_format(staged, expected_format)
    digest = ""
    if expected_sha256:
        digest = verify_checksum(staged, expected_sha256)
    else:
        digest = sha256_file(staged)
    final.parent.mkdir(parents=True, exist_ok=True)
    # Write to a sibling temp then replace so a crash never leaves a half file
    # at the activation path.
    fd, tmp_name = tempfile.mkstemp(prefix=final.name + ".", dir=str(final.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        shutil.copy2(staged, tmp)
        validate_format(tmp, expected_format)
        if expected_sha256:
            verify_checksum(tmp, expected_sha256)
        os.replace(tmp, final)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return ModelManifest(
        model_id=final.stem,
        weight_format=expected_format,
        sha256=digest,
        size_bytes=final.stat().st_size,
        path=str(final),
        activated=True,
    )


def write_manifest(path: str | Path, manifest: ModelManifest) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest.to_dict(), indent=2, sort_keys=True)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return target


def read_manifest(path: str | Path) -> Optional[ModelManifest]:
    target = Path(path)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return ModelManifest.from_dict(data)
    except (TypeError, ValueError):
        return None


def reject_wrong_format_for_catalog(entry: dict[str, Any], path: str | Path) -> None:
    """Catalog GGUF rows must not activate safetensors (or unknown) weights."""
    if entry.get("engine") == "geniex":
        return
    expected = "gguf"
    if not entry.get("repo_id") and entry.get("transformers_id"):
        expected = "safetensors"
    validate_format(path, expected)
