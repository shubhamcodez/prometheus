"""QA-48/50/52/56: indexed code search, bundled ripgrep, venv discovery, targeted tests, repo retarget."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock


def _repo(tmp: Path) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "pkg").mkdir()
    (tmp / "tests").mkdir()
    (tmp / "web").mkdir()
    (tmp / "pkg" / "agent.py").write_text(
        "import os\n\nMAX_TURNS = 4\n\n\ndef run_coding_agent(goal):\n    return goal\n\n\n"
        "class Planner:\n    def plan(self):\n        return run_coding_agent('x')\n",
        encoding="utf-8",
    )
    (tmp / "pkg" / "local_context.py").write_text(
        "def local_context_tokens(ram_gb):\n    return 16384 if ram_gb >= 16 else 4096\n", encoding="utf-8"
    )
    (tmp / "pkg" / "main.py").write_text(
        "from pkg.agent import run_coding_agent\nimport os\n\nTOKEN = os.environ.get(\"PROMETHEUS_TOKEN\")\n"
        "PORT = os.environ.get(\"PROMETHEUS_PORT\", \"8000\")\n\n\ndef handle(x):\n    return run_coding_agent(x)\n",
        encoding="utf-8",
    )
    (tmp / "tests" / "test_agent.py").write_text(
        "from pkg.agent import run_coding_agent\n\n\ndef test_it():\n    assert run_coding_agent('a') == 'a'\n",
        encoding="utf-8",
    )
    (tmp / "web" / "App.jsx").write_text(
        "export function ConfirmButton() {\n  return null\n}\nconst onConfirm = async () => {\n  await fetch('/agent/approve')\n}\n",
        encoding="utf-8",
    )
    return tmp


class CodeIndexTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = _repo(Path(self._tmp.name) / "repo")
        self._cache = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"PROMETHEUS_CODE_INDEX_DIR": self._cache.name})
        self._env.start()
        import tools.code_index as ci

        ci._MEM.clear()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()
        self._cache.cleanup()

    def test_definition_and_callers_ranked(self):
        from tools.code_index import search_code

        out = search_code(self.root, "where is run_coding_agent defined and list every call site")
        self.assertTrue(out["ok"])
        first = out["results"][0]
        self.assertEqual((first["path"], first["line"]), ("pkg/agent.py", 6))
        hits = {(r["path"], r["line"]) for r in out["results"]}
        for want in [("pkg/agent.py", 12), ("pkg/main.py", 9), ("tests/test_agent.py", 5), ("pkg/main.py", 1)]:
            self.assertIn(want, hits)
        self.assertIn("Defined at pkg/agent.py:6", out["answer"])
        # source refs rank above test refs
        paths = [r["path"] for r in out["results"] if r.get("kind") == "call"]
        self.assertLess(paths.index("pkg/main.py"), paths.index("tests/test_agent.py"))
        self.assertEqual(len(hits), len(out["results"]))  # de-duplicated

    def test_fuzzy_name(self):
        from tools.code_index import search_code

        out = search_code(self.root, "the function that guesses context size for local models")
        self.assertEqual(out["results"][0]["symbol"], "local_context_tokens")

    def test_literal_pattern(self):
        from tools.code_index import search_code

        out = search_code(self.root, 'Find every `os.environ.get("PROMETHEUS_`')
        lines = {(r["path"], r["line"]) for r in out["results"] if r["kind"] == "match"}
        self.assertEqual(lines, {("pkg/main.py", 4), ("pkg/main.py", 5)})

    def test_jsx_definitions(self):
        from tools.code_index import search_code

        out = search_code(self.root, "where is onConfirm defined")
        self.assertEqual((out["results"][0]["path"], out["results"][0]["line"]), ("web/App.jsx", 4))

    def test_incremental_and_cached(self):
        from tools import code_index as ci

        first = ci.build_index(self.root)
        self.assertGreaterEqual(first["stats"]["parsed"], 5)
        again = ci.build_index(self.root)
        self.assertEqual(again["stats"]["parsed"], 0)
        time.sleep(0.05)
        (self.root / "pkg" / "new_mod.py").write_text("def brand_new_helper():\n    pass\n", encoding="utf-8")
        third = ci.build_index(self.root)
        self.assertEqual(third["stats"]["parsed"], 1)
        out = ci.search_code(self.root, "where is brand_new_helper defined")
        self.assertEqual(out["results"][0]["path"], "pkg/new_mod.py")
        ci._MEM.clear()  # disk cache survives a restart
        self.assertEqual(ci.build_index(self.root)["stats"]["parsed"], 0)

    def test_python_fallback_without_rg(self):
        import tools.code_index as ci

        with mock.patch("tools.file_grep.rg_path", return_value=None):
            ci._MEM.clear()
            out = ci.search_code(self.root, "callers of run_coding_agent")
        hits = {(r["path"], r["line"]) for r in out["results"]}
        self.assertIn(("pkg/main.py", 9), hits)

    def test_swe_dispatch_search_tool(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        ws = OverlayWorkspace(str(self.root))
        res = dispatch(ws, "search", {"query": "where is Planner defined"}, run_id="t", plan=[])
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"][0]["path"], "pkg/agent.py")

    def test_grep_honours_relative_path_and_regex(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        ws = OverlayWorkspace(str(self.root))
        res = dispatch(ws, "grep", {"pattern": "Planner", "path": "pkg/agent.py"}, run_id="t", plan=[])
        self.assertTrue(res["matches"])
        self.assertTrue(all(m["path"] == "pkg/agent.py" for m in res["matches"]), res["matches"])
        alt = dispatch(ws, "grep", {"pattern": "class Planner|def run_planner", "path": "pkg"}, run_id="t", plan=[])
        self.assertTrue(alt["matches"], alt)
        self.assertTrue(all(m["path"].startswith("pkg/") for m in alt["matches"]))

    def test_task_and_results_stay_inline(self):
        import agents.swe_loop as swe

        self.assertGreaterEqual(swe._INLINE_RESULT, 8000)


class BundledRgTests(unittest.TestCase):
    def test_bundled_rg_found(self):
        import tools.file_grep as fg

        fg._RG_CACHE.clear()
        path = fg.rg_path()
        fg._RG_CACHE.clear()
        backend = Path(fg.__file__).resolve().parent.parent
        if any((backend / "bin" / "ripgrep").glob("*/rg.exe")) and os.name == "nt":
            self.assertIn(str(backend / "bin" / "ripgrep"), path)


class VenvAndTargetTests(unittest.TestCase):
    def test_project_python_finds_venv_dir(self):
        from tools.diagnostics import project_python

        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "venv" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
            exe.parent.mkdir(parents=True)
            exe.write_text("", encoding="utf-8")
            self.assertEqual(project_python(Path(d)), str(exe))

    def test_related_tests(self):
        from tools.diagnostics import related_tests

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tests").mkdir()
            (root / "tests" / "test_alias_generators.py").write_text("", encoding="utf-8")
            self.assertEqual(related_tests(root, ["pydantic/alias_generators.py"]), "tests/test_alias_generators.py")
            self.assertEqual(related_tests(root, ["pydantic/nothing.py"]), "")


class RetargetTests(unittest.TestCase):
    def test_named_repo_overrides_linked(self):
        from agents.coding_agent import named_repo_root

        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            goal = f"In the repo {b}, the test tests/test_x.py fails, fix the bug"
            self.assertEqual(named_repo_root(goal, a), str(Path(b).resolve()))
            self.assertEqual(named_repo_root(f"look at {a}", a), "")
            self.assertEqual(named_repo_root("fix the bug in mathutils.py", a), "")


class SweBudgetTests(unittest.TestCase):
    def test_budget_constants(self):
        import agents.swe_loop as swe

        self.assertGreaterEqual(swe._MAX_STEPS, 30)
        self.assertLess(swe._FORCE_EDIT_LEFT, swe._MAX_STEPS // 2)


class LoopContextTests(unittest.TestCase):
    def test_comment_only_patch_is_trivial(self):
        from agents.swe_loop import _trivial_patch

        self.assertTrue(_trivial_patch("apply_patch", {"old": "x = 1\n", "new": "x = 1  # note\n# more\n"}))
        self.assertFalse(_trivial_patch("apply_patch", {"old": "x = 1\n", "new": "x = 2\n"}))
        self.assertFalse(_trivial_patch("write_file", {"content": "x"}))

    def test_overlay_reads_window_past_100kb(self):
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "big.py"
            p.write_text("".join(f"line_{i} = {i}  # padding padding padding padding\n" for i in range(1, 6001)), encoding="utf-8")
            self.assertGreater(p.stat().st_size, 200_000)
            ws = OverlayWorkspace(td)
            r = ws.read("big.py", offset=5500, limit=2)
            self.assertTrue(r["ok"], r)
            self.assertIn("5500|line_5500 = 5500", r["content"])


if __name__ == "__main__":
    unittest.main()
