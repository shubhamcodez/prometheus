"""QA-51: worktree lifecycle (branch per worktree, merge back uncommitted, discard, prune)."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


def _git(cwd, *a):
    return subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


@unittest.skipIf(shutil.which("git") is None, "git missing")
class WorktreeLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.repo = Path(self.td.name) / "proj"
        self.repo.mkdir()
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "qa@example.com")
        _git(self.repo, "config", "user.name", "qa")
        (self.repo / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "init")

    def tearDown(self):
        subprocess.run(["git", "worktree", "prune"], cwd=str(self.repo), capture_output=True)
        self.td.cleanup()

    def test_create_isolate_merge_discard(self):
        from tools.worktrees import create_worktree, discard_worktree, list_worktrees, merge_worktree

        made = create_worktree(self.repo, "fix")
        self.assertTrue(made["ok"], made)
        wt = Path(made["path"])
        self.assertEqual(made["branch"], "prometheus/wt-fix")
        self.assertTrue((wt / "a.py").is_file())
        (wt / "a.py").write_text("x = 2\n", encoding="utf-8")
        (wt / "new.py").write_text("y = 3\n", encoding="utf-8")
        # Isolation: main tree untouched.
        self.assertEqual(_git(self.repo, "status", "--porcelain").strip(), "")
        rows = [r for r in list_worktrees(self.repo) if not r["main"]]
        self.assertEqual(rows[0]["name"], "fix")
        self.assertEqual(rows[0]["dirty"], 2)
        res = merge_worktree(self.repo, "fix")
        self.assertTrue(res["ok"], res)
        self.assertEqual(set(res["files"]), {"a.py", "new.py"})
        self.assertEqual((self.repo / "a.py").read_text(encoding="utf-8"), "x = 2\n")
        self.assertEqual((self.repo / "new.py").read_text(encoding="utf-8"), "y = 3\n")
        self.assertEqual(_git(self.repo, "log", "--oneline").count("\n"), 1, "merge must not commit")
        gone = discard_worktree(self.repo, "fix")
        self.assertTrue(gone["ok"], gone)
        self.assertFalse(wt.exists())
        self.assertNotIn("prometheus/wt-fix", _git(self.repo, "branch"))
        self.assertEqual(len(_git(self.repo, "worktree", "list").strip().splitlines()), 1)

    def test_merge_includes_commits_on_worktree_branch(self):
        from tools.worktrees import create_worktree, merge_worktree

        wt = Path(create_worktree(self.repo, "c")["path"])
        (wt / "a.py").write_text("x = 5\n", encoding="utf-8")
        _git(wt, "commit", "-qam", "wt change")
        res = merge_worktree(self.repo, "c")
        self.assertEqual(res["files"], ["a.py"])
        self.assertEqual((self.repo / "a.py").read_text(encoding="utf-8"), "x = 5\n")

    def test_discard_refuses_foreign_worktree_and_slash(self):
        from tools.slash_runtime import run_slash
        from tools.worktrees import discard_worktree

        other = Path(self.td.name) / "elsewhere"
        _git(self.repo, "worktree", "add", "--detach", str(other), "HEAD")
        self.assertFalse(discard_worktree(self.repo, "elsewhere")["ok"])
        self.assertTrue(other.exists())
        out = run_slash("worktree", "new t1", workspace_root=str(self.repo))
        self.assertTrue(out["ok"], out)
        self.assertIn("prometheus/wt-t1", out["markdown"])
        listed = run_slash("worktree", "list", workspace_root=str(self.repo))
        self.assertIn("t1", listed["markdown"])
        self.assertTrue(run_slash("worktree", "discard t1", workspace_root=str(self.repo))["ok"])
        self.assertTrue(run_slash("worktree", "prune", workspace_root=str(self.repo))["ok"])


if __name__ == "__main__":
    unittest.main()
