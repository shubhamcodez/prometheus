"""F13 Authenticode signing pipeline helpers (Wave47).

Discovers ``signtool.exe``, resolves a Code Signing cert / PFX, and either
dry-runs or fail-closes when the only residual is a missing cert/token.

Does **not** invent a signed installer. Live sign requires
``PROMETHEUS_AUTHENTICODE_THUMBPRINT`` or ``PROMETHEUS_AUTHENTICODE_PFX``
(or a store cert with EKU 1.3.6.1.5.5.7.3.3 + private key).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_CODE_SIGNING_EKU = "1.3.6.1.5.5.7.3.3"
_ENV_THUMB = "PROMETHEUS_AUTHENTICODE_THUMBPRINT"
_ENV_PFX = "PROMETHEUS_AUTHENTICODE_PFX"
_ENV_PFX_PASSWORD = "PROMETHEUS_AUTHENTICODE_PFX_PASSWORD"


@dataclass
class AuthenticodeStatus:
    ok: bool
    dry_run: bool = False
    signtool: str = ""
    target: str = ""
    certs: list[str] = field(default_factory=list)
    thumbprint_env: bool = False
    pfx_env: bool = False
    signed: bool = False
    verified: bool = False
    residual: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def find_signtool() -> Path | None:
    if sys.platform != "win32":
        return None
    kits = [
        Path(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)")
        / "Windows Kits"
        / "10"
        / "bin",
        Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        / "Windows Kits"
        / "10"
        / "bin",
    ]
    arch_prefs = ("arm64", "x64", "x86", "arm")
    for kit in kits:
        if not kit.is_dir():
            continue
        versions = sorted(
            [p for p in kit.iterdir() if p.is_dir()],
            key=lambda p: p.name,
            reverse=True,
        )
        for ver in versions:
            for arch in arch_prefs:
                candidate = ver / arch / "signtool.exe"
                if candidate.is_file():
                    return candidate
    which = _which("signtool.exe")
    return Path(which) if which else None


def _which(name: str) -> str | None:
    from shutil import which

    return which(name)


def list_code_signing_thumbprints() -> list[str]:
    """Return thumbprints of CurrentUser/LocalMachine My certs with Code Signing EKU."""
    if sys.platform != "win32":
        return []
    ps = r"""
$eku = '1.3.6.1.5.5.7.3.3'
$out = @()
foreach ($store in @('Cert:\CurrentUser\My','Cert:\LocalMachine\My')) {
  Get-ChildItem $store -ErrorAction SilentlyContinue | ForEach-Object {
    $ids = @($_.EnhancedKeyUsageList | ForEach-Object { $_.ObjectId })
    if (($ids -contains $eku) -and $_.HasPrivateKey) { $out += $_.Thumbprint }
  }
}
$out -join "`n"
"""
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                ps,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except Exception:
        return []
    text = (completed.stdout or "").strip()
    if not text:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def default_sign_target(root: Path | None = None) -> Path | None:
    base = root or repo_root()
    nsis = base / "src-tauri" / "target" / "release" / "bundle" / "nsis"
    if nsis.is_dir():
        arms = sorted(
            nsis.glob("Prometheus_*_arm64-setup.exe"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if arms:
            return arms[0]
    sidecar = base / "src-tauri" / "target" / "release" / "prometheus-backend.exe"
    if sidecar.is_file():
        return sidecar
    return None


def missing_cert_residual(*, certs: list[str], thumb_env: bool, pfx_env: bool) -> str:
    if certs or thumb_env or pfx_env:
        return ""
    return (
        "no Code Signing EKU cert (1.3.6.1.5.5.7.3.3) with private key; "
        f"no {_ENV_THUMB} / {_ENV_PFX}"
    )


def assess_authenticode(
    *,
    target: str | Path | None = None,
    dry_run: bool = True,
) -> AuthenticodeStatus:
    """Assess / dry-run Authenticode readiness. Never invents a signature."""
    tool = find_signtool()
    certs = list_code_signing_thumbprints()
    thumb_env = bool((os.environ.get(_ENV_THUMB) or "").strip())
    pfx_env = bool((os.environ.get(_ENV_PFX) or "").strip())
    path = Path(target) if target else default_sign_target()
    status = AuthenticodeStatus(
        ok=False,
        dry_run=dry_run,
        signtool=str(tool) if tool else "",
        target=str(path) if path else "",
        certs=list(certs),
        thumbprint_env=thumb_env,
        pfx_env=pfx_env,
    )
    if not tool:
        status.residual = "signtool.exe missing (Windows SDK)"
        status.detail = "fail-closed: no signtool"
        return status
    residual = missing_cert_residual(certs=certs, thumb_env=thumb_env, pfx_env=pfx_env)
    if residual:
        status.residual = residual
        status.detail = "fail-closed: Authenticode cert/token missing — pipeline + dry-run only"
        # Dry-run with honest residual is still a successful assessment.
        status.ok = bool(dry_run)
        return status
    if not path or not path.is_file():
        status.residual = "no target PE/NSIS to sign"
        status.detail = "fail-closed: missing target"
        status.ok = bool(dry_run)
        return status
    if dry_run:
        status.ok = True
        status.detail = (
            f"dry-run ok: signtool={tool.name} target={path.name} "
            f"certs={len(certs)} thumb_env={thumb_env} pfx_env={pfx_env}"
        )
        return status
    # Live sign is delegated to the PowerShell pipeline for timestamp / store UX.
    script = repo_root() / "scripts" / "sign-authenticode.ps1"
    if not script.is_file():
        status.residual = "scripts/sign-authenticode.ps1 missing"
        status.detail = "fail-closed: sign script missing"
        return status
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-Path",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    status.signed = completed.returncode == 0
    status.verified = completed.returncode == 0
    status.ok = completed.returncode == 0
    status.detail = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()[:500]
    if not status.ok:
        status.residual = status.residual or "sign failed"
    return status


def write_status_json(status: AuthenticodeStatus, dest: Path | None = None) -> Path:
    out = dest or (repo_root() / "docs" / "release" / "wave48-f13-authenticode-assess.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "wave": 48,
        "finding": "F13",
        "kind": "authenticode_pipeline",
        **status.to_dict(),
    }
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out
