"""G0 runtime/static introspection vs callable-surface-registry.yaml."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
SURFACE_YAML = ROOT / "docs" / "release" / "callable-surface-registry.yaml"
REPORT_JSON = ROOT / "docs" / "release" / "g0-introspection-report.json"


class G0IntrospectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SURFACE_YAML.is_file():
            raise unittest.SkipTest("callable-surface-registry.yaml not present")

    def test_validate_introspection_ok(self):
        from surfaces.introspection import validate_introspection

        result = validate_introspection(root=ROOT, yaml_path=SURFACE_YAML)
        self.assertTrue(result["static_ok"], result["errors"])
        self.assertTrue(
            result["ok"],
            f"introspection gaps: {result['errors'][:20]}",
        )
        self.assertEqual(result["diff"]["missing_from_yaml"], [])

    def test_dynamic_meta_rows_are_explicit_unknown(self):
        from surfaces.introspection import DYNAMIC_META_SURFACE_IDS
        from surfaces.registry import list_surfaces

        rows = {r["surface_id"]: r for r in list_surfaces(SURFACE_YAML)}
        for sid in sorted(DYNAMIC_META_SURFACE_IDS):
            self.assertIn(sid, rows, f"missing dynamic meta surface {sid}")
            row = rows[sid]
            self.assertEqual(row.get("attestation"), "explicit_unknown", sid)
            self.assertEqual(row.get("owner"), "UNKNOWN_UNTIL_AUDITED", sid)
            self.assertEqual(row.get("current_policy"), "UNKNOWN_UNTIL_AUDITED", sid)
            self.assertTrue((row.get("residual") or "").strip(), sid)

    def test_new_static_http_route_fails_closed(self):
        from surfaces.introspection import InventoriedSurface, validate_introspection

        fake = [
            InventoriedSurface(
                surface_id="http.post.evil.unregistered",
                family="http",
                entrypoint="POST /evil/unregistered",
                source_path="backend/main.py",
                source_line=1,
            )
        ]
        with mock.patch(
            "surfaces.introspection.inventory_static_surfaces",
            return_value=fake,
        ):
            result = validate_introspection(root=ROOT, yaml_path=SURFACE_YAML)
        self.assertFalse(result["ok"])
        self.assertFalse(result["static_ok"])
        self.assertIn(
            "static_missing_from_yaml:http.post.evil.unregistered",
            result["errors"],
        )

    def test_catalog_mcp_tools_reported_not_fail_closed(self):
        from surfaces.introspection import diff_introspection

        diff = diff_introspection(root=ROOT, yaml_path=SURFACE_YAML)
        # Catalog may print hundreds of tool names — they must not appear as
        # static_missing_from_yaml errors.
        for err in diff.errors:
            self.assertFalse(err.startswith("static_missing_from_yaml:mcp_"))
            self.assertFalse(err.startswith("static_missing_from_yaml:mcp."))
        self.assertGreaterEqual(diff.catalog_mcp_tool_count, 0)
        kinds = {d.get("kind") for d in diff.dynamic_reported}
        self.assertIn("mcp", kinds)
        self.assertIn("slash_file", kinds)

    def test_workspace_file_slash_discovered_when_present(self):
        from surfaces.introspection import inventory_workspace_file_slash

        with tempfile.TemporaryDirectory() as tmp:
            cmd_dir = Path(tmp) / ".agents" / "commands"
            cmd_dir.mkdir(parents=True)
            (cmd_dir / "g0-probe.md").write_text(
                "---\nname: g0-probe\ndescription: introspection fixture\n---\nHi\n",
                encoding="utf-8",
            )
            found = inventory_workspace_file_slash(tmp)
        names = {str(c.get("name") or "") for c in found}
        self.assertIn("g0-probe", names)

    def test_yaml_header_marks_static_introspection_closed(self):
        text = SURFACE_YAML.read_text(encoding="utf-8")
        self.assertIn("must_expand_via_runtime_introspection: false", text)
        self.assertIn("dynamic.mcp_runtime_tools", text)
        self.assertIn("dynamic.workspace_file_slash", text)

    def test_write_introspection_report_artifact_shape(self):
        from surfaces.introspection import validate_introspection

        payload = validate_introspection(root=ROOT, yaml_path=SURFACE_YAML)
        raw = json.dumps(payload)
        loaded = json.loads(raw)
        self.assertIn("ok", loaded)
        self.assertIn("diff", loaded)
        self.assertIn("catalog_mcp_tool_count", loaded["diff"])


if __name__ == "__main__":
    unittest.main()
