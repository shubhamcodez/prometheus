"""Wave93+ registry pin + verify — fail closed on static drift.

Pins git HEAD, checks handoff starters against the tree, validates live
callable/trigger registries, and requires static introspection gaps to be zero.

Starters are explicitly non-exhaustive; live YAML + ``surfaces.introspection``
are the fail-closed inventory.

Usage (repo root or docs/release)::

    python docs/release/verify_registry_pin.py
    python docs/release/verify_registry_pin.py --json docs/release/wave93-registry-pin-verify.json

Exit 0 only when live static inventory matches YAML and starter path refs exist.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

HANDOFF = ROOT / "Prometheus_V5_Final_Engineering_Handoff"
SURFACE_STARTER = HANDOFF / "Prometheus_V5_Surface_Registry_STARTER.yaml"
TRIGGER_STARTER = HANDOFF / "Prometheus_V5_Trigger_Registry_STARTER.yaml"
CANONICAL = HANDOFF / "Prometheus_V5_Canonical_Test_Registry.json"
LIVE_SURFACE = ROOT / "docs" / "release" / "callable-surface-registry.yaml"
LIVE_TRIGGER = ROOT / "docs" / "release" / "trigger-registry.yaml"

_ROUTE_RE = re.compile(
    r"^(GET|POST|PUT|DELETE|PATCH)\s+(\S+)",
    re.I,
)


def _git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return ""


def _git_status_brief() -> dict[str, Any]:
    try:
        sb = subprocess.check_output(
            ["git", "-C", str(ROOT), "status", "-sb"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip().splitlines()
        staged = subprocess.check_output(
            ["git", "-C", str(ROOT), "diff", "--cached", "--name-only"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip().splitlines()
        dirty = subprocess.check_output(
            ["git", "-C", str(ROOT), "status", "--porcelain"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip().splitlines()
        return {
            "branch_line": sb[0] if sb else "",
            "staged_path_count": len([p for p in staged if p.strip()]),
            "porcelain_line_count": len([p for p in dirty if p.strip()]),
            "dirty": bool(dirty),
        }
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return {"branch_line": "", "staged_path_count": 0, "porcelain_line_count": 0, "dirty": False}


def _load_yaml(path: Path) -> dict[str, Any]:
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _verify_starters() -> dict[str, Any]:
    errors: list[str] = []
    surf = _load_yaml(SURFACE_STARTER)
    examples = surf.get("examples") or surf.get("surfaces") or []
    path_missing: list[dict[str, str]] = []
    route_style_notes: list[dict[str, str]] = []
    main_txt = (ROOT / "backend" / "main.py").read_text(encoding="utf-8", errors="replace")
    for ex in examples:
        sid = str(ex.get("surface_id") or "")
        sp = str(ex.get("source_path") or "").strip()
        if sp and not (ROOT / sp).exists():
            path_missing.append({"surface_id": sid, "source_path": sp})
            errors.append(f"starter_surface_missing_path:{sid}:{sp}")
        ep = str(ex.get("entrypoint") or "").strip()
        m = _ROUTE_RE.match(ep)
        if not m:
            continue
        path = m.group(2)
        # Starters may use <token> / * / {id} while tree uses {token}/{agent_id}.
        if path in main_txt or path.rstrip("/") in main_txt:
            continue
        # Honest style mismatch — not a fail if a close FastAPI form exists.
        softened = (
            path.replace("<token>", "{token}")
            .replace("/*", "/{token}")
            .replace("{id}", "{agent_id}")
        )
        if softened in main_txt:
            route_style_notes.append(
                {
                    "surface_id": sid,
                    "starter_entrypoint": ep,
                    "note": "path_style_diff_vs_tree_ok",
                    "tree_like": softened,
                }
            )
            continue
        route_style_notes.append(
            {
                "surface_id": sid,
                "starter_entrypoint": ep,
                "note": "starter_http_not_literal_in_main_non_exhaustive_or_outdated",
            }
        )

    trig = _load_yaml(TRIGGER_STARTER)
    starter_ids = sorted({str(t.get("id") or "") for t in (trig.get("triggers") or []) if t.get("id")})
    live_trig = _load_yaml(LIVE_TRIGGER)
    live_ids = sorted({str(t.get("id") or "") for t in (live_trig.get("triggers") or []) if t.get("id")})
    live_path_miss: list[dict[str, str]] = []
    for t in live_trig.get("triggers") or []:
        sp = str(t.get("source_path") or "").strip()
        if sp and not (ROOT / sp).exists():
            live_path_miss.append({"id": str(t.get("id")), "source_path": sp})
            errors.append(f"live_trigger_missing_path:{t.get('id')}:{sp}")

    ctr = json.loads(CANONICAL.read_text(encoding="utf-8"))
    tests = ctr.get("tests") or []
    forbidden_tick_keys = {"status", "pass", "passed", "tick", "verified", "go"}
    tick_violations = []
    for row in tests[:5]:  # sample; also scan all keys once
        pass
    for row in tests:
        bad = sorted(k for k in row.keys() if k.lower() in forbidden_tick_keys)
        if bad:
            tick_violations.append({"id": row.get("id"), "keys": bad})
    if tick_violations:
        errors.append(f"canonical_registry_has_progress_ticks:{len(tick_violations)}")

    return {
        "surface_starter_count": len(examples),
        "surface_starter_path_missing": path_missing,
        "surface_starter_route_style_notes": route_style_notes,
        "trigger_starter_ids": starter_ids,
        "trigger_starter_not_in_live": sorted(set(starter_ids) - set(live_ids)),
        "live_trigger_not_in_starter": sorted(set(live_ids) - set(starter_ids)),
        "live_trigger_path_missing": live_path_miss,
        "canonical_test_count": len(tests),
        "canonical_executable_true": sum(1 for t in tests if t.get("executable")),
        "canonical_tick_violations": tick_violations[:20],
        "errors": errors,
    }


def verify() -> dict[str, Any]:
    from surfaces.introspection import validate_introspection
    from surfaces.registry import coverage_report, validate_registry

    head = _git_head()
    status = _git_status_brief()
    starter = _verify_starters()
    errors = list(starter.get("errors") or [])

    if not LIVE_SURFACE.is_file():
        errors.append("missing_live_callable_surface_registry")
    if not LIVE_TRIGGER.is_file():
        errors.append("missing_live_trigger_registry")
    if not SURFACE_STARTER.is_file():
        errors.append("missing_surface_starter")
    if not TRIGGER_STARTER.is_file():
        errors.append("missing_trigger_starter")
    if not CANONICAL.is_file():
        errors.append("missing_canonical_test_registry")

    live_val = validate_registry(LIVE_SURFACE) if LIVE_SURFACE.is_file() else {"ok": False, "errors": ["missing"]}
    intro = (
        validate_introspection(root=ROOT, yaml_path=LIVE_SURFACE)
        if LIVE_SURFACE.is_file()
        else {"ok": False, "static_ok": False, "errors": ["missing"], "diff": {}}
    )
    cov = coverage_report(LIVE_SURFACE) if LIVE_SURFACE.is_file() else {}

    for err in live_val.get("errors") or []:
        errors.append(f"live_registry:{err}")
    for err in intro.get("errors") or []:
        errors.append(f"introspection:{err}")

    # Live YAML source_path existence
    from surfaces.registry import load_inventory_yaml

    inv = load_inventory_yaml(LIVE_SURFACE) if LIVE_SURFACE.is_file() else {"surfaces": [], "header": {}}
    src_miss = []
    for row in inv.get("surfaces") or []:
        sp = str(row.get("source_path") or "").strip()
        if sp and not (ROOT / sp).exists():
            src_miss.append({"surface_id": row.get("surface_id"), "source_path": sp})
            errors.append(f"live_surface_missing_path:{row.get('surface_id')}:{sp}")

    yaml_commit = str(inv.get("header", {}).get("source_commit") or "")
    pin_note = (
        "live_yaml_source_commit_matches_HEAD"
        if yaml_commit and head and yaml_commit == head
        else "live_yaml_source_commit_is_inventory_pin_not_necessarily_HEAD"
    )

    main_routes = set(
        re.findall(
            r"@app\.(?:get|post|put|delete|patch)\([\"']([^\"']+)",
            (ROOT / "backend" / "main.py").read_text(encoding="utf-8", errors="replace"),
            flags=re.I,
        )
    )
    starter_http = set()
    for note in starter.get("surface_starter_route_style_notes") or []:
        pass
    surf_starter = _load_yaml(SURFACE_STARTER)
    for ex in surf_starter.get("examples") or surf_starter.get("surfaces") or []:
        m = _ROUTE_RE.match(str(ex.get("entrypoint") or "").strip())
        if m:
            starter_http.add(m.group(2))

    payload = {
        "schema_version": 1,
        "kind": "registry_pin_verify",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pin": {
            "head": head,
            "product_baseline_expected": "0.1.6",
            "status": status,
            "live_yaml_source_commit": yaml_commit,
            "pin_note": pin_note,
        },
        "starters": {
            "surface": str(SURFACE_STARTER.relative_to(ROOT)).replace("\\", "/"),
            "trigger": str(TRIGGER_STARTER.relative_to(ROOT)).replace("\\", "/"),
            "canonical": str(CANONICAL.relative_to(ROOT)).replace("\\", "/"),
            "non_exhaustive": True,
            "surface_starter_count": starter["surface_starter_count"],
            "trigger_starter_count": len(starter["trigger_starter_ids"]),
            "trigger_starter_not_in_live": starter["trigger_starter_not_in_live"],
            "live_trigger_not_in_starter": starter["live_trigger_not_in_starter"],
            "route_style_notes": starter["surface_starter_route_style_notes"],
            "main_app_routes_not_in_starter_count": len(main_routes - starter_http),
            "main_app_routes_not_in_starter_sample": sorted(main_routes - starter_http)[:30],
        },
        "live": {
            "callable_surface_registry": str(LIVE_SURFACE.relative_to(ROOT)).replace("\\", "/"),
            "trigger_registry": str(LIVE_TRIGGER.relative_to(ROOT)).replace("\\", "/"),
            "surface_count": live_val.get("surface_count"),
            "validate_ok": bool(live_val.get("ok")),
            "introspection_ok": bool(intro.get("ok")),
            "introspection_static_ok": bool(intro.get("static_ok")),
            "missing_from_yaml": list((intro.get("diff") or {}).get("missing_from_yaml") or []),
            "coverage": {
                "total": cov.get("total"),
                "by_attestation": cov.get("by_attestation"),
                "launch_critical_gaps": cov.get("launch_critical_gaps"),
            },
            "source_path_missing": src_miss,
        },
        "canonical_test_registry": {
            "count": starter["canonical_test_count"],
            "executable_true": starter["canonical_executable_true"],
            "tick_violations": starter["canonical_tick_violations"],
            "note": "Spec requirements only; executable false expected; no progress ticks",
        },
        "errors": errors,
        "ok": len(errors) == 0,
        "s0_s5": "all Not Go",
        "leap_still_number_one": True,
        "fake_go": False,
    }
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json",
        type=Path,
        default=None,
        help="Write machine-readable report JSON",
    )
    args = parser.parse_args()
    payload = verify()
    text = json.dumps(payload, indent=2) + "\n"
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text, encoding="utf-8")
        print(f"wrote {args.json}")
    print(
        json.dumps(
            {
                "ok": payload["ok"],
                "head": payload["pin"]["head"],
                "surface_count": payload["live"]["surface_count"],
                "missing_from_yaml": payload["live"]["missing_from_yaml"],
                "error_count": len(payload["errors"]),
                "errors_sample": payload["errors"][:15],
            },
            indent=2,
        )
    )
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
