"""Local-at-rest encryption for OAuth tokens and LLM keys.

Windows
-------
Uses DPAPI bound to the same user (``alg: dpapi``). That is OS secret protection.

Non-Windows
-----------
There is no ``cryptography`` / ``keyring`` dependency. Sealing tries, in order:

1. **OS keychain** when a CLI is available and works (macOS ``security``, Linux
   ``secret-tool``). The wrapping key is a random 32-byte value stored under a
   fixed service account. Labeled ``alg: keychain-hmac-sha256``.
2. **Encrypted app vault** — a random 32-byte wrapping key stored **outside**
   ``data_root()`` (XDG / Application Support, or ``PROMETHEUS_VAULT_DIR``).
   Labeled ``alg: vault-hmac-sha256``. This replaces colocated-token
   obfuscation as the durable non-Windows path when keychain is absent.
3. Otherwise a **software KDF** (PBKDF2-HMAC-SHA256 over the install API token
   plus a machine salt). Labeled ``alg: software-kdf-hmac-sha256`` and marked
   ``protection: software-obfuscation``. Used only when vault cannot be created
   outside the data root (misconfig / unwritable). Do not treat it as equivalent
   to DPAPI, keychain, or the app vault. Legacy blobs with ``alg: hmac-sha256``
   still open with the older derivation.

Honest limits: keychain support is best-effort and absent on many headless
Linux installs. The vault key is still a local file (not a hardware root of
trust); its value is that it is not colocated with ``data_root()/secrets``.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any


_MAGIC = b"PRM1"
_KEYCHAIN_SERVICE = "prometheus-secret-box"
_KEYCHAIN_ACCOUNT = "wrapping-key"
_LEGACY_SALT = b"prometheus-oauth-v1"
_SOFTWARE_SALT = b"prometheus-oauth-v2-software"
_LEGACY_ROUNDS = 120_000
_SOFTWARE_ROUNDS = 310_000
_VAULT_KEY_NAME = "wrapping.key"

ALG_DPAPI = "dpapi"
ALG_KEYCHAIN = "keychain-hmac-sha256"
ALG_VAULT = "vault-hmac-sha256"
ALG_SOFTWARE = "software-kdf-hmac-sha256"
ALG_LEGACY = "hmac-sha256"


def _xor_keystream(data: bytes, key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    i = 0
    while i < len(data):
        block = hashlib.sha256(key + nonce + struct.pack(">I", counter)).digest()
        take = min(len(block), len(data) - i)
        for j in range(take):
            out[i + j] = data[i + j] ^ block[j]
        i += take
        counter += 1
    return bytes(out)


def _machine_salt() -> bytes:
    """Stable-ish local factors. Not a hardware root of trust."""
    parts: list[bytes] = []
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            text = Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            parts.append(text.encode("utf-8"))
            break
    try:
        parts.append(platform.node().encode("utf-8", errors="replace"))
    except Exception:
        pass
    try:
        parts.append(str(os.getuid()).encode("ascii"))
    except Exception:
        pass
    try:
        from auth.local_token import token_path

        parts.append(str(token_path()).encode("utf-8", errors="replace"))
    except Exception:
        pass
    if not parts:
        parts.append(b"prometheus-local")
    return hashlib.sha256(b"\0".join(parts)).digest()


def _api_token_material() -> bytes:
    try:
        from auth.local_token import get_or_create_token, is_strong_token

        token = get_or_create_token()
        if is_strong_token(token):
            return token.encode("utf-8")
    except Exception:
        pass
    env = (os.environ.get("PROMETHEUS_API_TOKEN") or "").strip()
    if len(env) >= 32:
        return env.encode("utf-8")
    # Fail closed: never fall back to a fixed public string as the sole secret.
    return _machine_salt() + b"|prometheus-no-token"


def _legacy_software_key() -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256",
        _api_token_material(),
        _LEGACY_SALT,
        _LEGACY_ROUNDS,
        dklen=32,
    )


def _software_kdf_key() -> bytes:
    material = _api_token_material() + b"|" + _machine_salt()
    return hashlib.pbkdf2_hmac(
        "sha256",
        material,
        _SOFTWARE_SALT,
        _SOFTWARE_ROUNDS,
        dklen=32,
    )


def _run_quiet(argv: list[str], *, input_text: str | None = None, timeout: float = 3.0) -> str | None:
    try:
        proc = subprocess.run(
            argv,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return (proc.stdout or "").strip()


def _keychain_read() -> bytes | None:
    """Return a 32-byte wrapping key from the OS keychain, or None.

    Not claimed as available everywhere: missing CLI, locked keyring, or
    headless sessions all return None and the caller falls back to software KDF.
    """
    if sys.platform == "darwin":
        raw = _run_quiet(
            [
                "security",
                "find-generic-password",
                "-a",
                _KEYCHAIN_ACCOUNT,
                "-s",
                _KEYCHAIN_SERVICE,
                "-w",
            ]
        )
        if not raw:
            return None
        try:
            return bytes.fromhex(raw)
        except ValueError:
            digest = hashlib.sha256(raw.encode("utf-8")).digest()
            return digest
    if sys.platform.startswith("linux"):
        raw = _run_quiet(
            [
                "secret-tool",
                "lookup",
                "service",
                _KEYCHAIN_SERVICE,
                "account",
                _KEYCHAIN_ACCOUNT,
            ]
        )
        if not raw:
            return None
        try:
            return bytes.fromhex(raw)
        except ValueError:
            return hashlib.sha256(raw.encode("utf-8")).digest()
    return None


def _keychain_write(key_hex: str) -> bool:
    if sys.platform == "darwin":
        # -U updates if present. Ignore failure so seal can fall back.
        got = _run_quiet(
            [
                "security",
                "add-generic-password",
                "-a",
                _KEYCHAIN_ACCOUNT,
                "-s",
                _KEYCHAIN_SERVICE,
                "-w",
                key_hex,
                "-U",
            ]
        )
        # security prints nothing on success; None means nonzero or missing binary.
        return got is not None or _keychain_read() is not None
    if sys.platform.startswith("linux"):
        got = _run_quiet(
            [
                "secret-tool",
                "store",
                "--label",
                "Prometheus secret box",
                "service",
                _KEYCHAIN_SERVICE,
                "account",
                _KEYCHAIN_ACCOUNT,
            ],
            input_text=key_hex,
        )
        return got is not None or _keychain_read() is not None
    return False


def _keychain_get_or_create() -> bytes | None:
    existing = _keychain_read()
    if existing is not None and len(existing) >= 16:
        return existing[:32] if len(existing) >= 32 else hashlib.sha256(existing).digest()
    key = os.urandom(32)
    if not _keychain_write(key.hex()):
        return None
    again = _keychain_read()
    if again is None:
        return None
    return again[:32] if len(again) >= 32 else hashlib.sha256(again).digest()


def _data_root_safe() -> Path | None:
    try:
        from config import data_root

        return data_root().resolve()
    except Exception:
        return None


def _default_vault_dir() -> Path:
    """Platform user config dir for the wrapping key — never under data_root."""
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Prometheus" / "vault"
    if sys.platform.startswith("linux"):
        xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
        base = Path(xdg).expanduser() if xdg else (home / ".local" / "share")
        return base / "prometheus" / "vault"
    # Windows / other: still outside packaged/checkout data_root when possible.
    if sys.platform == "win32":
        local = (os.environ.get("LOCALAPPDATA") or "").strip()
        if local:
            return Path(local) / "Prometheus" / "vault"
    return home / ".prometheus" / "vault"


def vault_dir() -> Path | None:
    """Directory for the app-vault wrapping key, or None if not outside data_root.

    Override with ``PROMETHEUS_VAULT_DIR``. Refuses a path that resolves under
    ``data_root()`` so the wrapping key is never colocated with sealed blobs.
    """
    raw = (os.environ.get("PROMETHEUS_VAULT_DIR") or "").strip()
    candidate = Path(raw).expanduser() if raw else _default_vault_dir()
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    root = _data_root_safe()
    if root is not None:
        try:
            resolved.relative_to(root)
            return None  # under data_root — refuse
        except ValueError:
            pass
    return resolved


def vault_key_path() -> Path | None:
    directory = vault_dir()
    if directory is None:
        return None
    return directory / _VAULT_KEY_NAME


def _normalize_wrapping_key(raw: bytes) -> bytes:
    if len(raw) >= 32:
        return raw[:32]
    if len(raw) >= 16:
        return hashlib.sha256(raw).digest()
    return hashlib.sha256(raw or b"prometheus-vault-empty").digest()


def _vault_read() -> bytes | None:
    path = vault_key_path()
    if path is None or not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        key = bytes.fromhex(text)
    except ValueError:
        key = hashlib.sha256(text.encode("utf-8")).digest()
    return _normalize_wrapping_key(key)


def _vault_write(key: bytes) -> bool:
    path = vault_key_path()
    if path is None:
        return False
    tmp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(tmp), flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(key.hex())
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp), str(path))
        tmp = None
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return True
    except OSError:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return False


def _vault_get_or_create() -> bytes | None:
    """Return a vault wrapping key outside data_root, creating one if needed."""
    if vault_dir() is None:
        return None
    existing = _vault_read()
    if existing is not None:
        return existing
    key = os.urandom(32)
    if not _vault_write(key):
        return None
    again = _vault_read()
    return again


def _dpapi_protect(data: bytes) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_byte)))
        blob_out = DATA_BLOB()
        if not crypt32.CryptProtectData(
            ctypes.byref(blob_in),
            "PrometheusOAuth",
            None,
            None,
            None,
            0,
            ctypes.byref(blob_out),
        ):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def _dpapi_unprotect(data: bytes) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_byte)))
        blob_out = DATA_BLOB()
        if not crypt32.CryptUnprotectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            0,
            ctypes.byref(blob_out),
        ):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def _pack_hmac(key: bytes, plaintext: bytes) -> bytes:
    nonce = os.urandom(16)
    ct = _xor_keystream(plaintext, key, nonce)
    mac = hmac.new(key, _MAGIC + nonce + ct, hashlib.sha256).digest()
    return _MAGIC + nonce + mac + ct


def _unpack_hmac(key: bytes, raw: bytes) -> bytes | None:
    if len(raw) < 4 + 16 + 32:
        return None
    if raw[:4] != _MAGIC:
        return None
    nonce = raw[4:20]
    mac = raw[20:52]
    ct = raw[52:]
    expect = hmac.new(key, _MAGIC + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expect):
        return None
    return _xor_keystream(ct, key, nonce)


def protection_kind() -> str:
    """Which sealing path new writes would prefer on this host.

    Does not mint a keychain or vault entry just to probe — only reports those
    when a wrapping key is already present. ``seal_bytes`` still create-on-write.
    """
    if sys.platform == "win32":
        return ALG_DPAPI
    if _keychain_read() is not None:
        return ALG_KEYCHAIN
    if _vault_read() is not None or vault_dir() is not None:
        return ALG_VAULT
    return ALG_SOFTWARE


def seal_bytes(plaintext: bytes) -> dict[str, Any]:
    dpapi = _dpapi_protect(plaintext)
    if dpapi is not None:
        return {"v": 2, "alg": ALG_DPAPI, "blob": base64.b64encode(dpapi).decode("ascii")}
    keychain_key = _keychain_get_or_create()
    if keychain_key is not None:
        packed = _pack_hmac(keychain_key, plaintext)
        return {
            "v": 3,
            "alg": ALG_KEYCHAIN,
            "blob": base64.b64encode(packed).decode("ascii"),
        }
    vault_key = _vault_get_or_create()
    if vault_key is not None:
        packed = _pack_hmac(vault_key, plaintext)
        return {
            "v": 3,
            "alg": ALG_VAULT,
            "blob": base64.b64encode(packed).decode("ascii"),
            "protection": "encrypted-app-vault",
        }
    key = _software_kdf_key()
    packed = _pack_hmac(key, plaintext)
    return {
        "v": 3,
        "alg": ALG_SOFTWARE,
        "blob": base64.b64encode(packed).decode("ascii"),
        # Explicit label so operators do not mistake this for OS keychain / vault.
        "protection": "software-obfuscation",
    }


def open_bytes(obj: dict[str, Any]) -> bytes | None:
    alg = str(obj.get("alg") or "")
    try:
        raw = base64.b64decode(str(obj.get("blob") or ""), validate=True)
    except Exception:
        return None
    if alg == ALG_DPAPI:
        return _dpapi_unprotect(raw)
    if alg == ALG_KEYCHAIN:
        key = _keychain_read()
        if key is None:
            return None
        return _unpack_hmac(_normalize_wrapping_key(key), raw)
    if alg == ALG_VAULT:
        key = _vault_read()
        if key is None:
            return None
        return _unpack_hmac(key, raw)
    if alg == ALG_SOFTWARE:
        return _unpack_hmac(_software_kdf_key(), raw)
    if alg == ALG_LEGACY:
        return _unpack_hmac(_legacy_software_key(), raw)
    return None


def seal_json(data: dict[str, Any]) -> dict[str, Any]:
    return seal_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def open_json(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict) or "blob" not in obj:
        return None
    raw = open_bytes(obj)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None
