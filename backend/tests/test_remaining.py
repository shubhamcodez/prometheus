"""Extra repos, hunk gates, profiles, worktree copies, and the workspace watch."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class RemainingTests(unittest.TestCase):
    def test_extra_root_and_hunk_gate(self):
        from tools.remaining import approve_hunk, extra_roots, hunk_block_reason, resolve_repo_file, stage_hunks

        with tempfile.TemporaryDirectory() as td:
            primary = Path(td) / "main"
            other = Path(td) / "other"
            primary.mkdir()
            other.mkdir()
            (other / "lib.py").write_text("x = 1\n", encoding="utf-8")
            (primary / ".prometheus").mkdir()
            (primary / ".prometheus" / "extra-roots").write_text(f"other={other}\n", encoding="utf-8")
            self.assertEqual(extra_roots(primary)[0][0], "other")
            found = resolve_repo_file(primary, "other:lib.py")
            self.assertIsNotNone(found)
            self.assertTrue((found[0] / found[1]).is_file())
        hunks = stage_hunks("a.py", "@@ -1 +1 @@\n-a\n+b\n@@ -3 +3 @@\n-c\n+d\n")
        self.assertEqual(len(hunks), 2)
        self.assertIn("Approve hunks", hunk_block_reason("a.py") or "")
        approve_hunk("a.py", "1")
        approve_hunk("a.py", "2")
        self.assertIsNone(hunk_block_reason("a.py"))

    def test_fanout_copies_files_and_watch_sees_a_change(self):
        from tools.remaining import drain_events, fan_worktrees, watch_workspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            watch_workspace(root)
            copies = fan_worktrees(root, 2, ["a.py"])
            (root / "a.py").write_text("print(2)\n", encoding="utf-8")
            events = watch_workspace(root)
        self.assertEqual(len(copies), 2)
        self.assertTrue((Path(copies[0]) / "a.py").is_file())
        self.assertEqual(len(events), 1)
        self.assertEqual(drain_events()[0]["root"], str(root))

    def test_profile_switch_replaces_the_config_file(self):
        from tools.remaining import save_profile, switch_profile

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = root / "prometheus-config.yaml"
            live.write_text("run_mode: agent\n", encoding="utf-8")
            with (
                patch("config.data_root", return_value=root),
                patch("config._config_yaml_path", return_value=live),
                patch("config._invalidate_config_cache"),
            ):
                saved = save_profile("work")
                live.write_text("run_mode: plan\n", encoding="utf-8")
                switched = switch_profile("work")
                self.assertTrue(saved["ok"] and switched["ok"])
                self.assertIn("agent", live.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
