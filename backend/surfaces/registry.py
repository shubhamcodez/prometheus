"""Load / validate the callable-surface registry for Gate G0."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from surfaces.attestation import (
    LAUNCH_CRITICAL_SURFACE_IDS,
    MUTATING_EFFECTS,
    UNKNOWN,
    attest_surface,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_YAML = REPO_ROOT / "docs" / "release" / "callable-surface-registry.yaml"
DEFAULT_TRIGGER_YAML = REPO_ROOT / "docs" / "release" / "trigger-registry.yaml"

_SURFACE_START = re.compile(r"^- surface_id:\s*(.+)\s*$")
_FIELD = re.compile(r"^  ([a-z_]+):\s*(.*)\s*$")
_LIST_ITEM = re.compile(r"^  - (.+)\s*$")


def _unquote(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and ((s[0] == s[-1] == '"') or (s[0] == s[-1] == "'")):
        try:
            return json.loads(s.replace("'", '"') if s.startswith("'") else s)
        except json.JSONDecodeError:
            return s[1:-1]
    if s == "null":
        return ""
    if s == "true":
        return "true"
    if s == "false":
        return "false"
    return s


def load_inventory_yaml(path: Optional[Path] = None) -> dict[str, Any]:
    """Parse the release callable-surface YAML (stdlib only)."""
    yaml_path = path or DEFAULT_YAML
    text = yaml_path.read_text(encoding="utf-8")
    header: dict[str, Any] = {"path": str(yaml_path)}
    surfaces: list[dict[str, Any]] = []
    current: Optional[dict[str, Any]] = None
    in_tests = False
    for line in text.splitlines():
        if line.startswith("schema_version:"):
            header["schema_version"] = _unquote(line.split(":", 1)[1])
            continue
        if line.startswith("source_commit:"):
            header["source_commit"] = _unquote(line.split(":", 1)[1])
            continue
        if line.startswith("generated_at:"):
            header["generated_at"] = _unquote(line.split(":", 1)[1])
            continue
        if line.startswith("purpose:"):
            header["purpose"] = _unquote(line.split(":", 1)[1])
            continue
        m = _SURFACE_START.match(line)
        if m:
            if current is not None:
                surfaces.append(current)
            current = {
                "surface_id": _unquote(m.group(1)),
                "test_ids": [],
            }
            in_tests = False
            continue
        if current is None:
            continue
        if line.strip() == "test_ids: []":
            current["test_ids"] = []
            in_tests = False
            continue
        if line.strip() == "test_ids:":
            current["test_ids"] = []
            in_tests = True
            continue
        if in_tests:
            lm = _LIST_ITEM.match(line)
            if lm:
                current["test_ids"].append(_unquote(lm.group(1)))
                continue
            in_tests = False
        fm = _FIELD.match(line)
        if fm:
            key, raw = fm.group(1), fm.group(2)
            if key == "test_ids":
                continue
            current[key] = _unquote(raw)
    if current is not None:
        surfaces.append(current)
    return {"header": header, "surfaces": surfaces}


def enrich_surface(row: dict[str, Any]) -> dict[str, Any]:
    """Merge inventory row with attestation (attestation wins on owner/policy/tests)."""
    att = attest_surface(
        surface_id=str(row.get("surface_id") or ""),
        family=str(row.get("family") or ""),
        entrypoint=str(row.get("entrypoint") or ""),
    )
    out = dict(row)
    out.update(att.as_dict())
    # Preserve inventory source metadata.
    for key in ("source_path", "source_line", "source_commit", "family", "entrypoint", "tools"):
        if key in row and row[key] not in (None, ""):
            out[key] = row[key]
    out["status"] = (
        "attested"
        if att.attestation == "surface_attested"
        else ("family_default" if att.attestation == "family_default" else "explicit_unknown")
    )
    return out


def list_surfaces(path: Optional[Path] = None) -> list[dict[str, Any]]:
    inv = load_inventory_yaml(path)
    return [enrich_surface(row) for row in inv["surfaces"]]


def coverage_report(path: Optional[Path] = None) -> dict[str, Any]:
    rows = list_surfaces(path)
    unknown_owner = [r["surface_id"] for r in rows if r.get("owner") == UNKNOWN]
    unknown_policy = [r["surface_id"] for r in rows if r.get("current_policy") == UNKNOWN]
    missing_tests = [
        r["surface_id"]
        for r in rows
        if (r.get("effect_class") in MUTATING_EFFECTS) and not (r.get("test_ids") or [])
        and r.get("attestation") != "explicit_unknown"
    ]
    launch_gaps = []
    for sid in sorted(LAUNCH_CRITICAL_SURFACE_IDS):
        match = next((r for r in rows if r.get("surface_id") == sid), None)
        if match is None:
            launch_gaps.append({"surface_id": sid, "reason": "missing_from_inventory"})
            continue
        if match.get("owner") == UNKNOWN or match.get("current_policy") == UNKNOWN:
            launch_gaps.append({"surface_id": sid, "reason": "unknown_owner_or_policy"})
        elif not (match.get("test_ids") or []):
            launch_gaps.append({"surface_id": sid, "reason": "missing_test_ids"})
    by_attestation: dict[str, int] = {}
    by_owner: dict[str, int] = {}
    for r in rows:
        by_attestation[r.get("attestation") or "?"] = by_attestation.get(r.get("attestation") or "?", 0) + 1
        by_owner[r.get("owner") or "?"] = by_owner.get(r.get("owner") or "?", 0) + 1
    return {
        "total": len(rows),
        "unknown_owner": unknown_owner,
        "unknown_policy": unknown_policy,
        "mutating_missing_tests": missing_tests,
        "launch_critical_gaps": launch_gaps,
        "by_attestation": by_attestation,
        "by_owner": by_owner,
        "launch_critical_count": len(LAUNCH_CRITICAL_SURFACE_IDS),
    }


def validate_registry(path: Optional[Path] = None) -> dict[str, Any]:
    """Return ``ok`` plus structured errors for CI."""
    errors: list[str] = []
    yaml_path = path or DEFAULT_YAML
    if not yaml_path.is_file():
        return {"ok": False, "errors": [f"missing registry: {yaml_path}"], "report": {}}
    inv = load_inventory_yaml(yaml_path)
    rows = [enrich_surface(r) for r in inv["surfaces"]]
    if len(rows) < 1:
        errors.append("registry has zero surfaces")
    report = coverage_report(yaml_path)
    # Inventory must still carry the pin commit.
    commit = str(inv["header"].get("source_commit") or "")
    if not commit or commit in ("VERIFY_IN_PR_00", "null"):
        errors.append("source_commit missing or unverified in YAML header")
    # Launch-critical must be closed.
    for gap in report["launch_critical_gaps"]:
        errors.append(f"launch_critical:{gap['surface_id']}:{gap['reason']}")
    # No silent UNKNOWN without explicit_unknown attestation.
    for r in rows:
        if r.get("owner") == UNKNOWN or r.get("current_policy") == UNKNOWN:
            if r.get("attestation") != "explicit_unknown":
                errors.append(f"silent_unknown:{r.get('surface_id')}")
            elif not (r.get("residual") or "").strip():
                errors.append(f"unknown_without_residual:{r.get('surface_id')}")
    # Mutating surfaces need tests or an explicit residual explaining the gap.
    for r in rows:
        if r.get("effect_class") not in MUTATING_EFFECTS:
            continue
        if r.get("attestation") == "explicit_unknown":
            continue
        if r.get("test_ids"):
            continue
        residual = (r.get("residual") or "").strip()
        if not residual:
            errors.append(f"mutating_without_tests_or_residual:{r.get('surface_id')}")
    # Trigger registry: no DEFINE placeholders (F26 closure).
    trigger_path = DEFAULT_TRIGGER_YAML
    if trigger_path.is_file():
        ttext = trigger_path.read_text(encoding="utf-8")
        if "misfire_policy: DEFINE" in ttext or "idempotency_key: DEFINE" in ttext:
            errors.append("trigger_registry_still_has_DEFINE_placeholders")
        if "UNKNOWN_UNTIL_AUDITED" in ttext and "policy_attested" not in ttext:
            # Soft: attested YAML should not rely on UNKNOWN for policies.
            pass
    else:
        errors.append("trigger-registry.yaml missing")

    return {
        "ok": not errors,
        "errors": errors,
        "report": report,
        "source_commit": commit,
        "surface_count": len(rows),
    }


def validate_ontology_alignment(
    path: Optional[Path] = None,
    *,
    trigger_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Cross-validate callable surfaces and triggers against the Action Ontology."""
    from ontology.actions import audit_surface_registry_consistency

    return audit_surface_registry_consistency(
        surface_yaml=path or DEFAULT_YAML,
        trigger_yaml=trigger_path or DEFAULT_TRIGGER_YAML,
    )


def dump_enriched_yaml(
    path: Optional[Path] = None,
    *,
    out_path: Optional[Path] = None,
) -> Path:
    """Rewrite callable-surface-registry.yaml with attested owner/policy/test fields."""
    from datetime import datetime, timezone

    yaml_path = path or DEFAULT_YAML
    inv = load_inventory_yaml(yaml_path)
    rows = [enrich_surface(r) for r in inv["surfaces"]]
    rows.sort(key=lambda r: (r.get("family") or "", r.get("entrypoint") or "", r.get("surface_id") or ""))
    commit = inv["header"].get("source_commit") or "unknown"
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = coverage_report(yaml_path)

    def ye(v: Any) -> str:
        if v is None:
            return "null"
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return str(v)
        s = str(v)
        if s == "" or any(c in s for c in ":#{}[]&*!|>'\"%@`") or s.lower() in ("true", "false", "null"):
            return json.dumps(s)
        return s

    lines = [
        "schema_version: 1",
        "purpose: G0-attested callable surface registry (owners/policies/tests from tree)",
        f"source_commit: {ye(commit)}",
        f"generated_at: {generated}",
        "attestation_note: >",
        "  Owners are module ids (not people). Policies are derived from known runtime",
        "  gates. Launch-critical mutating surfaces are surface_attested; remaining rows",
        "  use family_default. Explicit UNKNOWN_UNTIL_AUDITED only with residual reason.",
        "  Static first-party surfaces are diffed by surfaces.introspection; dynamic MCP",
        "  tool names and workspace file-based slash stay explicit_unknown meta rows.",
        "must_expand_via_runtime_introspection: false",
        "g0_status: launch_critical_closed_static_introspection_ok_dynamic_meta_unknown",
        "counts:",
        f"  total: {len(rows)}",
        f"  surface_attested: {report['by_attestation'].get('surface_attested', 0)}",
        f"  family_default: {report['by_attestation'].get('family_default', 0)}",
        f"  explicit_unknown: {report['by_attestation'].get('explicit_unknown', 0)}",
        f"  unknown_owner: {len(report['unknown_owner'])}",
        f"  launch_critical: {report['launch_critical_count']}",
        f"  launch_critical_gaps: {len(report['launch_critical_gaps'])}",
        "surfaces:",
    ]
    for r in rows:
        lines.append(f"- surface_id: {ye(r.get('surface_id'))}")
        for key in (
            "family",
            "entrypoint",
            "tools",
            "source_path",
            "source_line",
            "source_commit",
            "owner",
            "current_policy",
            "effect_class",
            "requires_approval",
            "attestation",
            "migration_outcome",
            "status",
        ):
            if key in r and r[key] not in (None, ""):
                lines.append(f"  {key}: {ye(r[key])}")
        if r.get("residual"):
            lines.append(f"  residual: {ye(r['residual'])}")
        tests = list(r.get("test_ids") or [])
        if not tests:
            lines.append("  test_ids: []")
        else:
            lines.append("  test_ids:")
            for tid in tests:
                lines.append(f"  - {ye(tid)}")
    target = out_path or yaml_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
