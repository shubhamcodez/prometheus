"""I-11 / ADR-17 / §18.1 — fail-closed OS/arch capability matrix."""
from __future__ import annotations

import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

from release_gates._paths import PLATFORM_CAPABILITIES_YAML

REASON_UNSUPPORTED_PLATFORM = "UNSUPPORTED_PLATFORM"
REASON_UNTESTED_PLATFORM = "UNTESTED_PLATFORM"
REASON_NOT_ADVERTISED = "NOT_ADVERTISED"
REASON_SURFACE_UNAVAILABLE = "SURFACE_UNAVAILABLE"
REASON_HOST_MISMATCH = "HOST_PLATFORM_MISMATCH"

# Advertise / public support requires these evidence levels only.
_ADVERTISEABLE_EVIDENCE = frozenset({"tested"})
# Host/checkout attestation may cite these without unlocking advertise.
_HOST_ATTESTED_STATUSES = frozenset({"automated_partial", "available", "supported", "tested"})
_SUPPORT_CLAIM_STATUSES = frozenset({"available", "supported", "tested"})


@dataclass(frozen=True)
class PlatformDecision:
    ok: bool
    reason_code: str
    platform_id: str
    detail: str = ""


def load_platform_capabilities(path: Optional[Path] = None) -> dict[str, Any]:
    yaml_path = path or PLATFORM_CAPABILITIES_YAML
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("supported-platform-capabilities.yaml must be a mapping")
    return raw


def _platform_row(doc: dict[str, Any], platform_id: str) -> Optional[dict[str, Any]]:
    for row in doc.get("platforms") or []:
        if isinstance(row, dict) and str(row.get("id") or "") == platform_id:
            return row
    return None


def normalize_matrix_arch(machine: Optional[str] = None) -> str:
    """Map platform.machine() values onto matrix arch tokens (x64 / arm64)."""
    raw = (machine or platform.machine() or "").strip().lower()
    if raw in ("arm64", "aarch64"):
        return "arm64"
    if raw in ("amd64", "x86_64", "x64"):
        return "x64"
    if raw in ("i386", "i686", "x86"):
        return "x86"
    return raw or "unknown"


def normalize_matrix_os(sys_platform: Optional[str] = None) -> str:
    """Map sys.platform onto matrix OS tokens (windows / macos / linux)."""
    sp = (sys_platform or sys.platform or "").strip().lower()
    if sp.startswith("win"):
        return "windows"
    if sp == "darwin":
        return "macos"
    if sp.startswith("linux"):
        return "linux"
    return sp or "unknown"


def detect_host_platform_id(
    *,
    sys_platform: Optional[str] = None,
    machine: Optional[str] = None,
) -> str:
    """Return matrix platform id for this host (e.g. windows-x64).

    Uses the same OS/arch vocabulary as supported-platform-capabilities.yaml.
    Distinct from agents.accelerators.platform_key (which keeps win32-*).
    """
    return f"{normalize_matrix_os(sys_platform)}-{normalize_matrix_arch(machine)}"


def advertise_platform(
    platform_id: str,
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> PlatformDecision:
    """Return ok only when the matrix marks the platform tested + advertised_supported.

    Missing platform ids fail closed as UNSUPPORTED_PLATFORM (I-11 honesty).
    automated_partial / partial never advertise.
    """
    data = doc if doc is not None else load_platform_capabilities(path)
    row = _platform_row(data, platform_id)
    if row is None:
        return PlatformDecision(
            ok=False,
            reason_code=REASON_UNSUPPORTED_PLATFORM,
            platform_id=platform_id,
            detail="platform_id absent from supported-platform-capabilities.yaml",
        )
    evidence = str(row.get("evidence_status") or "untested").strip().lower()
    advertised = bool(row.get("advertised_supported"))
    if evidence not in _ADVERTISEABLE_EVIDENCE:
        return PlatformDecision(
            ok=False,
            reason_code=REASON_UNTESTED_PLATFORM,
            platform_id=platform_id,
            detail=f"evidence_status={evidence!r}; residual={row.get('residual') or ''}",
        )
    if not advertised:
        return PlatformDecision(
            ok=False,
            reason_code=REASON_NOT_ADVERTISED,
            platform_id=platform_id,
            detail="advertised_supported is false",
        )
    return PlatformDecision(
        ok=True,
        reason_code="OK",
        platform_id=platform_id,
        detail="tested and advertised_supported",
    )


def platform_surface_status(
    platform_id: str,
    surface_id: str,
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> PlatformDecision:
    """Surface availability for a *support claim*. Unknown/missing → unavailable.

    automated_partial and partial are usable in-dev but must not pass this gate.
    """
    data = doc if doc is not None else load_platform_capabilities(path)
    if _platform_row(data, platform_id) is None:
        return PlatformDecision(
            ok=False,
            reason_code=REASON_UNSUPPORTED_PLATFORM,
            platform_id=platform_id,
            detail=f"unknown platform for surface {surface_id}",
        )
    for surface in data.get("surfaces") or []:
        if not isinstance(surface, dict):
            continue
        if str(surface.get("id") or "") != surface_id:
            continue
        by_plat = surface.get("by_platform") or {}
        cell = by_plat.get(platform_id)
        if not isinstance(cell, dict):
            return PlatformDecision(
                ok=False,
                reason_code=REASON_SURFACE_UNAVAILABLE,
                platform_id=platform_id,
                detail=f"surface {surface_id} has no cell for {platform_id}",
            )
        status = str(cell.get("status") or "unavailable").strip().lower()
        if status in _SUPPORT_CLAIM_STATUSES:
            return PlatformDecision(
                ok=True,
                reason_code="OK",
                platform_id=platform_id,
                detail=str(cell.get("notes") or status),
            )
        return PlatformDecision(
            ok=False,
            reason_code=REASON_SURFACE_UNAVAILABLE,
            platform_id=platform_id,
            detail=f"surface {surface_id} status={status!r}; notes={cell.get('notes') or ''}",
        )
    return PlatformDecision(
        ok=False,
        reason_code=REASON_SURFACE_UNAVAILABLE,
        platform_id=platform_id,
        detail=f"surface_id {surface_id!r} absent from matrix",
    )


def surface_host_attested(
    platform_id: str,
    surface_id: str,
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> PlatformDecision:
    """Host/checkout attestation gate — automated_partial counts; advertise still closed."""
    data = doc if doc is not None else load_platform_capabilities(path)
    if _platform_row(data, platform_id) is None:
        return PlatformDecision(
            ok=False,
            reason_code=REASON_UNSUPPORTED_PLATFORM,
            platform_id=platform_id,
            detail=f"unknown platform for surface {surface_id}",
        )
    for surface in data.get("surfaces") or []:
        if not isinstance(surface, dict):
            continue
        if str(surface.get("id") or "") != surface_id:
            continue
        by_plat = surface.get("by_platform") or {}
        cell = by_plat.get(platform_id)
        if not isinstance(cell, dict):
            return PlatformDecision(
                ok=False,
                reason_code=REASON_SURFACE_UNAVAILABLE,
                platform_id=platform_id,
                detail=f"surface {surface_id} has no cell for {platform_id}",
            )
        status = str(cell.get("status") or "unavailable").strip().lower()
        if status in _HOST_ATTESTED_STATUSES:
            return PlatformDecision(
                ok=True,
                reason_code="OK",
                platform_id=platform_id,
                detail=str(cell.get("notes") or status),
            )
        return PlatformDecision(
            ok=False,
            reason_code=REASON_SURFACE_UNAVAILABLE,
            platform_id=platform_id,
            detail=f"surface {surface_id} status={status!r}; notes={cell.get('notes') or ''}",
        )
    return PlatformDecision(
        ok=False,
        reason_code=REASON_SURFACE_UNAVAILABLE,
        platform_id=platform_id,
        detail=f"surface_id {surface_id!r} absent from matrix",
    )


def matrix_arch_divergence(
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """TC-0380 adjacency — detect evidence divergence across sibling OS/arch rows."""
    data = doc if doc is not None else load_platform_capabilities(path)
    by_os: dict[str, list[dict[str, Any]]] = {}
    for row in data.get("platforms") or []:
        if not isinstance(row, dict):
            continue
        os_name = str(row.get("os") or "")
        by_os.setdefault(os_name, []).append(
            {
                "id": str(row.get("id") or ""),
                "arch": str(row.get("arch") or ""),
                "evidence_status": str(row.get("evidence_status") or "untested").lower(),
                "advertised_supported": bool(row.get("advertised_supported")),
            }
        )
    divergences: list[dict[str, Any]] = []
    for os_name, rows in by_os.items():
        if len(rows) < 2:
            continue
        statuses = {r["evidence_status"] for r in rows}
        advertised = {r["advertised_supported"] for r in rows}
        if len(statuses) > 1 or len(advertised) > 1:
            divergences.append({"os": os_name, "rows": rows})
    return {
        "has_divergence": bool(divergences),
        "divergences": divergences,
        "note": "Divergence is expected until every claimed arch is independently tested",
    }


def probe_job_object_api() -> dict[str, Any]:
    """Prove Win32 Job Object create + KILL_ON_JOB_CLOSE flags are settable on this host."""
    if sys.platform != "win32":
        return {"ok": False, "skipped": True, "detail": "not win32"}
    try:
        from tools import code_exec as ce
    except Exception as exc:  # pragma: no cover - import failure is a real miss
        return {"ok": False, "skipped": False, "detail": f"import tools.code_exec failed: {exc}"}
    if ce._kernel32 is None:
        return {"ok": False, "skipped": False, "detail": "kernel32 Job Object bindings unavailable"}
    job = None
    try:
        job = ce._kernel32.CreateJobObjectW(None, None)
        if not job:
            return {"ok": False, "skipped": False, "detail": "CreateJobObjectW returned null"}
        # Reuse the same limit application path spawn_limited uses.
        info = ce._ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = ce._JOB_LIMIT_KILL_ON_JOB_CLOSE
        applied = bool(
            ce._kernel32.SetInformationJobObject(
                job,
                ce._JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                __import__("ctypes").byref(info),
                __import__("ctypes").sizeof(info),
            )
        )
        if not applied:
            return {"ok": False, "skipped": False, "detail": "SetInformationJobObject KILL_ON_JOB_CLOSE failed"}
        return {"ok": True, "skipped": False, "detail": "CreateJobObjectW + KILL_ON_JOB_CLOSE ok"}
    except Exception as exc:
        return {"ok": False, "skipped": False, "detail": str(exc)}
    finally:
        if job and ce._kernel32 is not None:
            try:
                ce._kernel32.CloseHandle(job)
            except Exception:
                pass


def probe_dpapi_seal_open() -> dict[str, Any]:
    """Prove secrets_store uses DPAPI on this Windows host (not software obfuscation)."""
    if sys.platform != "win32":
        return {"ok": False, "skipped": True, "detail": "not win32"}
    try:
        from auth.secret_box import ALG_DPAPI, open_json, seal_json
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "skipped": False, "detail": f"import auth.secret_box failed: {exc}"}
    try:
        boxed = seal_json({"prometheus_platform_probe": True, "n": 1})
        alg = str(boxed.get("alg") or "")
        if alg != ALG_DPAPI:
            return {
                "ok": False,
                "skipped": False,
                "detail": f"expected alg={ALG_DPAPI!r}, got {alg!r}",
            }
        opened = open_json(boxed)
        if opened != {"prometheus_platform_probe": True, "n": 1}:
            return {"ok": False, "skipped": False, "detail": "DPAPI open_json mismatch"}
        return {"ok": True, "skipped": False, "detail": "DPAPI seal/open roundtrip ok"}
    except Exception as exc:
        return {"ok": False, "skipped": False, "detail": str(exc)}


def probe_data_root_contract() -> dict[str, Any]:
    """Prove data_root packaged APPDATA contract resolves on win32 without claiming installer Go."""
    try:
        import config as cfg
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "skipped": False, "detail": f"import config failed: {exc}"}
    try:
        root = cfg.data_root()
        if not isinstance(root, Path):
            return {"ok": False, "skipped": False, "detail": "data_root() did not return Path"}
        packaged = cfg._packaged_data_dir()
        if sys.platform == "win32":
            # Packaged path must be .../Prometheus under APPDATA or Roaming fallback.
            name_ok = packaged.name == "Prometheus"
            text = packaged.as_posix().lower()
            parent_ok = "appdata" in text or "roaming" in text
            if not (name_ok and parent_ok):
                return {
                    "ok": False,
                    "skipped": False,
                    "detail": f"unexpected packaged data dir {packaged}",
                }
        return {
            "ok": True,
            "skipped": False,
            "detail": f"data_root={root}; packaged_contract={packaged}; is_packaged={cfg.is_packaged()}",
        }
    except Exception as exc:
        return {"ok": False, "skipped": False, "detail": str(exc)}


def probe_playwright_pin_contract() -> dict[str, Any]:
    """Prove browser pin contract loads — not installer Chromium ship Go."""
    try:
        from agents.browser_use.playwright_bundle import load_playwright_pin, reset_playwright_pin_cache
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "skipped": False, "detail": f"import playwright_bundle failed: {exc}"}
    try:
        reset_playwright_pin_cache()
        pin = load_playwright_pin()
        if not isinstance(pin, dict) or not pin:
            return {"ok": False, "skipped": False, "detail": "playwright pin empty"}
        return {"ok": True, "skipped": False, "detail": f"pin keys={sorted(pin.keys())[:8]}"}
    except Exception as exc:
        return {"ok": False, "skipped": False, "detail": str(exc)}


_PROBE_FUNCS = {
    "job_object_api": probe_job_object_api,
    "dpapi_seal_open": probe_dpapi_seal_open,
    "data_root_contract": probe_data_root_contract,
    "playwright_pin_contract": probe_playwright_pin_contract,
}


def run_host_capability_probes(
    *,
    platform_id: Optional[str] = None,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Run YAML-declared proof probes for the host platform only (fail-closed elsewhere)."""
    data = doc if doc is not None else load_platform_capabilities(path)
    host_id = detect_host_platform_id()
    target = platform_id or host_id
    if target != host_id:
        return {
            "ok": False,
            "reason_code": REASON_HOST_MISMATCH,
            "host_platform_id": host_id,
            "requested_platform_id": target,
            "probes": {},
            "detail": "refusing to attest a non-host platform from this machine",
        }
    row = _platform_row(data, target)
    if row is None:
        return {
            "ok": False,
            "reason_code": REASON_UNSUPPORTED_PLATFORM,
            "host_platform_id": host_id,
            "requested_platform_id": target,
            "probes": {},
            "detail": "platform absent from matrix",
        }

    needed: set[str] = set()
    for surface in data.get("surfaces") or []:
        if not isinstance(surface, dict):
            continue
        cell = (surface.get("by_platform") or {}).get(target)
        if not isinstance(cell, dict):
            continue
        for name in cell.get("proof_probes") or []:
            needed.add(str(name))

    results: dict[str, Any] = {}
    all_ok = True
    for name in sorted(needed):
        fn = _PROBE_FUNCS.get(name)
        if fn is None:
            results[name] = {"ok": False, "skipped": False, "detail": f"unknown probe {name!r}"}
            all_ok = False
            continue
        outcome = fn()
        results[name] = outcome
        if outcome.get("skipped"):
            all_ok = False
        elif not outcome.get("ok"):
            all_ok = False

    return {
        "ok": all_ok and bool(needed),
        "reason_code": "OK" if all_ok and needed else "PROBE_FAILED",
        "host_platform_id": host_id,
        "requested_platform_id": target,
        "probes": results,
        "probe_count": len(needed),
        "detail": "host probes executed" if needed else "no proof_probes declared for host platform",
    }


def platform_capabilities_report(
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
    run_probes: bool = False,
) -> dict[str, Any]:
    """Summary for evidence docs — never implies S5 OS / advertise Go by itself."""
    data = doc if doc is not None else load_platform_capabilities(path)
    platforms = [r for r in (data.get("platforms") or []) if isinstance(r, dict)]
    surfaces = [r for r in (data.get("surfaces") or []) if isinstance(r, dict)]
    host_id = detect_host_platform_id()

    advertised_ids = [
        str(r.get("id"))
        for r in platforms
        if bool(r.get("advertised_supported"))
    ]
    tested_ids = [
        str(r.get("id"))
        for r in platforms
        if str(r.get("evidence_status") or "").strip().lower() == "tested"
    ]
    automated_partial_ids = [
        str(r.get("id"))
        for r in platforms
        if str(r.get("evidence_status") or "").strip().lower() == "automated_partial"
    ]
    untested_ids = [
        str(r.get("id"))
        for r in platforms
        if str(r.get("evidence_status") or "untested").strip().lower()
        in {"untested", "partial"}
    ]

    host_attested_surfaces: list[str] = []
    support_claim_surfaces: list[str] = []
    for surface in surfaces:
        sid = str(surface.get("id") or "")
        if not sid:
            continue
        if surface_host_attested(host_id, sid, doc=data).ok:
            host_attested_surfaces.append(sid)
        if platform_surface_status(host_id, sid, doc=data).ok:
            support_claim_surfaces.append(sid)

    advertise = advertise_platform(host_id, doc=data)
    divergence = matrix_arch_divergence(doc=data)
    probe_report: Optional[dict[str, Any]] = None
    if run_probes:
        probe_report = run_host_capability_probes(platform_id=host_id, doc=data)

    return {
        "platform_count": len(platforms),
        "surface_count": len(surfaces),
        "host_platform_id": host_id,
        "advertised_ids": advertised_ids,
        "tested_ids": tested_ids,
        "automated_partial_ids": automated_partial_ids,
        "untested_ids": untested_ids,
        "host_attested_surface_ids": host_attested_surfaces,
        "support_claim_surface_ids": support_claim_surfaces,
        "host_advertise_ok": advertise.ok,
        "host_advertise_reason": advertise.reason_code,
        "arch_divergence": divergence,
        "host_probes": probe_report,
        # Never auto-promote — G6 install drills + claim attestation remain open.
        "s5_os_go": False,
        "any_platform_advertised": bool(advertised_ids),
    }
