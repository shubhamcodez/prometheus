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

    def test_repos_command_links_a_second_repo(self):
        from tools.remaining import resolve_repo_file
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            primary = Path(td) / "main"
            other = Path(td) / "other"
            primary.mkdir()
            other.mkdir()
            (other / "lib.py").write_text("def greet():\n    return 1\n", encoding="utf-8")
            added = run_slash("repos", f"add api {other}", chat_id="c1", workspace_root=str(primary))
            listed = run_slash("repos", "", chat_id="c1", workspace_root=str(primary))
            found = resolve_repo_file(primary, "api:lib.py")
            self.assertIn("Linked `api`", added.get("markdown") or "")
            self.assertIn("api", listed.get("markdown") or "")
            self.assertIsNotNone(found)
            self.assertEqual((found[0] / found[1]).read_text(encoding="utf-8").splitlines()[0], "def greet():")

    def test_fanout_copies_files_and_watch_sees_a_change(self):
        from tools.remaining import drain_events, fan_worktrees, watch_workspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            watch_workspace(root)
            copies = fan_worktrees(root, 2, ["a.py"])
            (root / "a.py").write_text("print(2)\n", encoding="utf-8")
            events = watch_workspace(root)
            (root / ".env").write_text("SECRET=1\n", encoding="utf-8")
            denied = watch_workspace(root)
        self.assertEqual(len(copies), 2)
        self.assertTrue((Path(copies[0]) / "a.py").is_file())
        self.assertEqual(len(events), 1)
        self.assertIn("a.py", events[0]["stamp"])
        self.assertEqual(drain_events()[0]["root"], str(root))
        self.assertEqual(denied, [])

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

    def test_profile_switch_is_the_provider_without_a_restart(self):
        from tools.remaining import save_profile, switch_profile

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = root / "prometheus-config.yaml"
            live.write_text("llm_provider: openai\nrun_mode: ask\n", encoding="utf-8")
            with (
                patch("config.data_root", return_value=root),
                patch("config._config_yaml_path", return_value=live),
                patch("config._invalidate_config_cache"),
            ):
                saved = save_profile("work")
                live.write_text("llm_provider: xai\nrun_mode: agent\n", encoding="utf-8")
                switched = switch_profile("work")
                text = live.read_text(encoding="utf-8")
            self.assertTrue(saved["ok"] and switched["ok"])
            self.assertIn("llm_provider: openai", text)
            self.assertNotIn("llm_provider: xai", text)

    def test_parallel_panes_keep_separate_task_lines(self):
        from agents.run_control import get_run, register_child, start_run

        rec = start_run(chat_id="panes")
        register_child(rec["run_id"], name="coding", agent="coding", line="fix the parser")
        register_child(rec["run_id"], name="shell", agent="shell", line="run the tests")
        lines = [child.get("line") for child in get_run(rec["run_id"]).get("children") or []]
        self.assertEqual(lines, ["fix the parser", "run the tests"])


if __name__ == "__main__":
    unittest.main()
