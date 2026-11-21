"""Enrich docs/release/callable-surface-registry.yaml with G0 attestations.

Run from repo root or docs/release:

    python docs/release/enrich_surface_registry.py
    python docs/release/enrich_surface_registry.py --check
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate only; do not rewrite YAML",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=ROOT / "docs" / "release" / "g0-coverage-report.json",
        help="Write coverage JSON report here",
    )
    args = parser.parse_args()

    from surfaces.registry import coverage_report, dump_enriched_yaml, validate_registry

    if not args.check:
        out = dump_enriched_yaml()
        print(f"wrote {out}")

    result = validate_registry()
    report = coverage_report()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps({"validation": result, "coverage": report}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": result["ok"], "errors": result["errors"][:20], "coverage": {
        "total": report["total"],
        "by_attestation": report["by_attestation"],
        "unknown_owner": len(report["unknown_owner"]),
        "launch_critical_gaps": report["launch_critical_gaps"],
    }}, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
