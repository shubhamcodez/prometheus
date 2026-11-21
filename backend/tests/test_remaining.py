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

    def test_a_large_extra_roots_file_is_not_used(self):
        from tools.remaining import add_extra_root, extra_roots

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "extra-roots" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            primary = Path(td) / "main"
            other = Path(td) / "other"
            primary.mkdir()
            other.mkdir()
            folder = primary / ".prometheus"
            folder.mkdir()
            path = folder / "extra-roots"
            path.write_text("other=" + str(other) + "\n" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            with patch("tools.remaining._EXTRA_ROOTS_MAX", 40), patch.object(Path, "open", wrapped):
                self.assertEqual(extra_roots(primary), [])
                added = add_extra_root(primary, "api", other)
            self.assertFalse(added["ok"])
            self.assertEqual(reads, [])
            self.assertEqual(path.read_text(encoding="utf-8"), before)
            self.assertNotIn("SECRET-TAIL", str(added))

    def test_git_worktree_output_is_discarded(self):
        import subprocess

        from tools.remaining import fan_git_worktrees

        seen: dict = {}

        class _Proc:
            def __init__(self, code: int):
                self.code = code

            def wait(self):
                return self.code

        def fake_popen(cmd, **kwargs):
            seen["stdout"] = kwargs.get("stdout")
            seen["stderr"] = kwargs.get("stderr")
            seen["capture"] = kwargs.get("capture_output")
            return _Proc(0)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            (root / ".git").mkdir()
            with patch("tools.win_subprocess.popen_hidden", fake_popen), patch("tools.remaining.shutil.which", return_value="git"):
                made = fan_git_worktrees(root, 1)
        self.assertEqual(seen["stdout"], subprocess.DEVNULL)
        self.assertEqual(seen["stderr"], subprocess.DEVNULL)
        self.assertIsNone(seen["capture"])
        self.assertEqual(len(made), 1)
        self.assertTrue(made[0].endswith("repo-wt-0"))

    def test_stopped_run_does_not_start_worktree_or_handoff_git(self):
        from tools.remaining import _git as handoff_git
        from tools.remaining import fan_git_worktrees
        from tools.worktrees import _git as worktree_git
        from tools.worktrees import _git_bytes

        started = {"n": 0}

        def popen(*_args, **_kwargs):
            started["n"] += 1
            raise AssertionError("git started after stop")

        def run(*_args, **_kwargs):
            started["n"] += 1
            raise AssertionError("git started after stop")

        stops = {"n": 0}

        def stop():
            stops["n"] += 1
            # The first look is the entry check. Later looks are the next worktree slot.
            return "Stopped by user." if stops["n"] > 1 else None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            (root / ".git").mkdir()
            with (
                patch("agents.run_control.current_run_id", return_value="git-stop"),
                patch("agents.run_control.stop_reason", return_value="Stopped by user."),
                patch("tools.win_subprocess.popen_hidden", side_effect=popen),
                patch("tools.worktrees.subprocess.run", side_effect=run),
            ):
                code, text = worktree_git(["status"], root)
                byte_code, _out, err = _git_bytes(["diff"], root)
                proc = handoff_git(root, "status")
            with (
                patch("agents.run_control.active_stop_reason", side_effect=stop),
                patch("tools.remaining.shutil.which", return_value="git"),
                patch("tools.win_subprocess.popen_hidden", side_effect=popen),
            ):
                made = fan_git_worktrees(root, 2)
        self.assertEqual(started["n"], 0)
        self.assertEqual(code, 1)
        self.assertIn("Stopped by user.", text)
        self.assertEqual(byte_code, 1)
        self.assertIn("Stopped by user.", err)
        self.assertIn("Stopped by user.", proc.stderr or "")
        self.assertEqual(made, [])

    def test_stopped_run_does_not_spawn_gh_and_a_quiet_fetch_still_starts(self):
        from tools.github_issues import fetch_issue

        started = {"n": 0}

        def popen(*_args, **_kwargs):
            started["n"] += 1
            raise AssertionError("gh started after stop")

        with (
            patch("agents.run_control.current_run_id", return_value="gh-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("tools.github_issues.shutil.which", return_value="gh"),
            patch("tools.win_subprocess.popen_hidden", side_effect=popen),
        ):
            stopped = fetch_issue("owner/repo#424242")
        self.assertEqual(started["n"], 0)
        self.assertFalse(stopped.get("ok"))
        self.assertIn("Stopped by user.", stopped.get("error") or "")

        class Proc:
            returncode = 1
            args = ["gh"]

            def __init__(self):
                self.stdout = __import__("io").StringIO("")
                self.stderr = __import__("io").StringIO("nope")

            def wait(self, timeout=None):
                return 1

            def kill(self):
                return None

        with (
            patch("agents.run_control.current_run_id", return_value=None),
            patch("tools.github_issues.shutil.which", return_value="gh"),
            patch("tools.win_subprocess.popen_hidden", return_value=Proc()),
        ):
            quiet = fetch_issue("owner/repo#424243")
        self.assertFalse(quiet.get("ok"))
        self.assertNotIn("Stopped", quiet.get("error") or "")

    def test_worktree_git_still_starts_when_there_is_no_run(self):
        from tools.worktrees import _git as worktree_git

        started = {"n": 0}

        class Proc:
            returncode = 0
            stdout = "ok\n"
            stderr = ""

        def run(*_args, **_kwargs):
            started["n"] += 1
            return Proc()

        def stop(rid):
            return "Stopped by user." if rid else None

        with (
            patch("agents.run_control.current_run_id", return_value=None),
            patch("agents.run_control.stop_reason", side_effect=stop),
            patch("tools.worktrees.subprocess.run", side_effect=run),
        ):
            code, text = worktree_git(["status"], Path("."))
        self.assertEqual(started["n"], 1)
        self.assertEqual(code, 0)
        self.assertIn("ok", text)

    def test_fanout_copies_files_and_watch_sees_a_change(self):
        from tools import remaining
        from tools.remaining import drain_events, fan_worktrees, watch_workspace

        remaining._STAMPS.clear()
        remaining._EVENTS.clear()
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
        import os

        # Actions TEMP may be 8.3 (RUNNER~1) while drain_events stores resolve().
        self.assertEqual(
            os.path.normcase(str(Path(drain_events()[0]["root"]).resolve())),
            os.path.normcase(str(root.resolve())),
        )
        self.assertEqual(denied, [])

    def test_workspace_watch_keeps_the_newest_roots(self):
        from tools import remaining

        remaining._STAMPS.clear()
        remaining._EVENTS.clear()
        try:
            with tempfile.TemporaryDirectory() as td:
                roots = []
                for i in range(remaining._STAMP_MAX + 2):
                    root = Path(td) / f"repo-{i}"
                    root.mkdir()
                    (root / "a.py").write_text("print(1)\n", encoding="utf-8")
                    remaining.watch_workspace(root)
                    roots.append(root)
                import os

                self.assertEqual(len(remaining._STAMPS), remaining._STAMP_MAX)
                stamp_keys = {os.path.normcase(str(Path(k).resolve())) for k in remaining._STAMPS}
                self.assertNotIn(os.path.normcase(str(roots[0].resolve())), stamp_keys)
                self.assertIn(os.path.normcase(str(roots[-1].resolve())), stamp_keys)
                (roots[-1] / "a.py").write_text("print(2)\n\n", encoding="utf-8")
                seen = remaining.watch_workspace(roots[-1])
                (roots[0] / "a.py").write_text("print(3)\n\n\n", encoding="utf-8")
                reset = remaining.watch_workspace(roots[0])
            self.assertEqual(len(seen), 1)
            self.assertIn("a.py", seen[0]["stamp"])
            self.assertEqual(reset, [])
        finally:
            remaining._STAMPS.clear()
            remaining._EVENTS.clear()

    def test_a_patch_stores_the_file_once_and_old_paths_leave(self):
        from tools.remaining import _HUNKS, begin_patch_approval, hunk_block_reason

        _HUNKS.clear()
        try:
            old = "a\n" + "".join(f"k{i}\n" for i in range(20)) + "z\n"
            new = "A\n" + "".join(f"k{i}\n" for i in range(20)) + "Z\n"
            first = begin_patch_approval("a.py", old, new)
            self.assertEqual(first["action"], "ask")
            rows = _HUNKS["a.py"]
            self.assertGreater(len(rows), 1)
            self.assertEqual(rows[0]["old"], old)
            self.assertNotIn("old", rows[1])
            self.assertNotIn("new", rows[1])
            again = begin_patch_approval("a.py", old, new)
            self.assertEqual(again["action"], "ask")
            for i in range(8):
                begin_patch_approval(f"f{i}.py", "x\n", "y\n")
            self.assertNotIn("a.py", _HUNKS)
            self.assertIn("f7.py", _HUNKS)
            self.assertIn("f7.py", hunk_block_reason("f7.py") or "")
        finally:
            _HUNKS.clear()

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

    def test_a_large_profile_is_not_copied(self):
        from tools.remaining import save_profile, switch_profile

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name in {"prometheus-config.yaml", "work.yaml"} and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            live = root / "prometheus-config.yaml"
            live.write_text("run_mode: ask\n" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
            with (
                patch("config.data_root", return_value=root),
                patch("config._config_yaml_path", return_value=live),
                patch("config._invalidate_config_cache"),
                patch("tools.remaining._PROFILE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                saved = save_profile("work")
                self.assertFalse(saved["ok"])
                self.assertFalse((root / "profiles" / "work.yaml").exists())
                (root / "profiles").mkdir(exist_ok=True)
                (root / "profiles" / "work.yaml").write_text("SECRET-TAIL\n" + ("B" * 80), encoding="utf-8")
                live.write_text("run_mode: keep\n", encoding="utf-8")
                reads.clear()
                switched = switch_profile("work")
            kept = live.read_text(encoding="utf-8")
        self.assertFalse(switched["ok"])
        self.assertEqual(kept, "run_mode: keep\n")
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(saved) + str(switched))

    def test_parallel_panes_keep_separate_task_lines(self):
        from agents.run_control import get_run, register_child, start_run

        rec = start_run(chat_id="panes")
        register_child(rec["run_id"], name="coding", agent="coding", line="fix the parser")
        register_child(rec["run_id"], name="shell", agent="shell", line="run the tests")
        lines = [child.get("line") for child in get_run(rec["run_id"]).get("children") or []]
        self.assertEqual(lines, ["fix the parser", "run the tests"])


if __name__ == "__main__":
    unittest.main()
