"""QA-60/61/62 regressions (2026-11-04)."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import workspace_run


class ProjectInterpreterQA61(unittest.TestCase):
    def test_run_tree_file_prefers_project_venv(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "s.py").write_text("print(1)\n", encoding="utf-8")
            seen = {}

            def fake_spawn(argv, **k):
                seen["argv"] = argv
                return {"ok": True, "returncode": 0, "stdout": "1\n", "stderr": ""}

            with patch("tools.diagnostics.project_python", lambda root: r"C:\proj\.venv\Scripts\python.exe"), \
                 patch("agents.execution_policy.get_run_mode", return_value="agent"), \
                 patch("tools.code_exec.spawn_limited", fake_spawn):
                workspace_run.run_tree_file(Path(d), "s.py", timeout_sec=5)
            self.assertTrue(seen["argv"][0].endswith(r".venv\Scripts\python.exe"))

    def test_explicit_python_wins(self):
        with tempfile.TemporaryDirectory() as d:
            spec = workspace_run.command_for_path(Path(d, "a.py"), jail=Path(d), python="X:/py.exe")
            self.assertEqual(spec["argv"][0], "X:/py.exe")


class ReadBlockQA60(unittest.TestCase):
    def test_f11_does_not_hard_close_discovery(self):
        """F11: forced-edit / reads-forbidden are nudges only, not hard refuses."""
        src = Path(__file__).resolve().parents[1].joinpath("agents", "swe_loop.py").read_text(encoding="utf-8")
        self.assertNotIn("Discovery is closed:", src)
        self.assertIn("and not search_blocked", src)
        self.assertIn("forced-edit", src.lower())


class LookupNounsQA63(unittest.TestCase):
    def test_write_site_is_a_noun(self):
        from tools.coding_harness import lookup_goal

        self.assertTrue(lookup_goal("Where is the autonomy config key read and written? List file:line for each read and write site."))
        self.assertFalse(lookup_goal("Find where the token is parsed and fix it."))
        self.assertFalse(lookup_goal("Which function guesses the context size? Then update it to return 16k."))
        self.assertFalse(lookup_goal("Fix the failing test in tests/test_x.py"))

class CodeLookupRouteQA65(unittest.TestCase):
    def test_lookup_goes_to_code_task_only_with_linked_repo(self):
        import tempfile

        import agents.supervisor as s

        with tempfile.TemporaryDirectory() as d:
            with patch("config.get_workspace_root", return_value=d):
                hit = s._heuristic_code_lookup("Where is run_coding_agent defined in this repo? Give file:line.")
                self.assertTrue(hit)
                self.assertFalse(s._heuristic_code_lookup("What is the capital of France?"))
                self.assertFalse(s._heuristic_code_lookup("What time is it?"))
            with patch("config.get_workspace_root", return_value=""):
                self.assertFalse(s._heuristic_code_lookup("Where is run_coding_agent defined in this repo?"))


class HunkCrlfQA66(unittest.TestCase):
    def test_crlf_file_applies_after_approval(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from tools import remaining

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "m.py"
            f.write_bytes(b"def a():\r\n    return 1\r\n")
            remaining._HUNKS.clear()
            remaining.begin_patch_approval("m.py", "    return 1\n", "    return 2\n")
            remaining.approve_hunk("m.py", "1")
            import tools.workspace_io as wio
            with mock.patch.object(wio, "_root", return_value=Path(d)), \
                 mock.patch.object(wio, "resolve_under_root", side_effect=lambda r: Path(d) / r), \
                 mock.patch.object(wio, "write_file", side_effect=wio.write_file_raw):
                got = remaining.apply_approved_hunks("m.py")
            self.assertTrue(got.get("ok"), got)
            self.assertEqual(f.read_bytes(), b"def a():\r\n    return 2\r\n")


class LookupClosingSummaryQA68(unittest.TestCase):
    def test_lookup_out_of_turns_still_answers(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from agents.swe_loop import run_swe_loop

        def llm(_key, _prov, _system, history, **_kw):
            last = str(history[-1].get("content") or "") if history else ""
            if "tool budget is spent" in last:
                return json.dumps({"tool": "finish", "args": {"summary": "foo is defined at a.py:1"}})
            return json.dumps({"tool": "grep", "args": {"pattern": "foo", "path": "."}})

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
            with patch("agents.swe_loop._llm_json", side_effect=llm):
                reply, _meta = run_swe_loop("Where is foo defined in this repo? Give file:line.", str(root), api_key="")
        self.assertIn("a.py:1", reply)
        self.assertNotIn("finished without a summary", reply)


class HunkNewFileQA69(unittest.TestCase):
    def test_new_file_applies_after_approval(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from tools import remaining
        import tools.workspace_io as wio

        with tempfile.TemporaryDirectory() as d:
            remaining._HUNKS.clear()
            remaining.begin_patch_approval("tests/t_new.py", "", "x = 1\n")
            remaining.approve_hunk("tests/t_new.py", "1")
            with mock.patch.object(wio, "_root", return_value=Path(d)), \
                 mock.patch.object(wio, "resolve_under_root", side_effect=lambda r: Path(d) / r), \
                 mock.patch.object(wio, "write_file", side_effect=wio.write_file_raw):
                got = remaining.apply_approved_hunks("tests/t_new.py")
            self.assertTrue(got.get("ok"), got)
            self.assertEqual((Path(d) / "tests" / "t_new.py").read_text(encoding="utf-8"), "x = 1\n")


class HunkResumeQA70(unittest.TestCase):
    def test_approving_the_last_hunk_returns_the_paused_goal(self):
        from unittest.mock import patch as _p
        import tools.remaining as rem
        from tools.slash_runtime import run_slash

        rem.note_paused_goal("pkg/a.py", "rename foo to bar in every file\n\nWORKSPACE SKILLS (load only when relevant):\n- /google-workspace: mail")
        with (
            _p("tools.remaining.approve_hunk", return_value={"ok": True, "open": []}),
            _p("tools.remaining.apply_approved_hunks", return_value={"ok": True}),
            _p("tools.remaining.list_open_hunks", return_value=[]),
        ):
            out = run_slash("hunk", "approve pkg/a.py 1", chat_id="")
        self.assertIn("Resuming", out["markdown"])
        self.assertIn("rename foo to bar", out.get("resume_prompt", ""))
        self.assertNotIn("WORKSPACE SKILLS", out.get("resume_prompt", ""))
        self.assertEqual(rem.take_paused_goal("pkg/a.py"), "")

    def test_no_paused_goal_means_no_resume(self):
        from unittest.mock import patch as _p
        from tools.slash_runtime import run_slash

        with (
            _p("tools.remaining.approve_hunk", return_value={"ok": True, "open": []}),
            _p("tools.remaining.apply_approved_hunks", return_value={"ok": True}),
        ):
            out = run_slash("hunk", "approve other/b.py 1", chat_id="")
        self.assertNotIn("resume_prompt", out)


class BaselineTestsGap1(unittest.TestCase):
    def _ws(self):
        import tempfile
        from pathlib import Path as _P
        from tools.overlay_workspace import OverlayWorkspace
        root = _P(tempfile.mkdtemp(prefix="prometheus-base-"))
        (root / "a.py").write_text("a = 1\n", encoding="utf-8")
        ws = OverlayWorkspace(root)
        ws.write("a.py", "a = 2\n")
        return ws

    def test_preexisting_failures_are_labelled(self):
        from unittest.mock import patch as _p
        from agents import swe_loop
        ws = self._ws()
        after = {"passed": False, "summary": "FAILED tests/test_x.py::test_old - boom"}
        with _p("agents.swe_loop.run_python_tests", return_value={"passed": False, "summary": "FAILED tests/test_x.py::test_old - boom"}):
            out = swe_loop._with_baseline(ws, after, {})
        self.assertEqual(out["new_failures"], [])
        self.assertIn("already failed", out["summary"])

    def test_new_failures_are_named(self):
        from unittest.mock import patch as _p
        from agents import swe_loop
        ws = self._ws()
        after = {"passed": False, "summary": "FAILED tests/test_x.py::test_old\nFAILED tests/test_x.py::test_new"}
        cache = {}
        with _p("agents.swe_loop.run_python_tests", return_value={"passed": False, "summary": "FAILED tests/test_x.py::test_old"}) as m:
            out = swe_loop._with_baseline(ws, after, cache)
            swe_loop._with_baseline(ws, after, cache)
        self.assertEqual(out["new_failures"], ["tests/test_x.py::test_new"])
        self.assertEqual(m.call_count, 1)

    def test_passing_tests_are_untouched(self):
        from agents import swe_loop
        ws = self._ws()
        t = {"passed": True, "summary": "ok"}
        self.assertIs(swe_loop._with_baseline(ws, t, {}), t)


class IndexAnswerQA77(unittest.TestCase):
    IDX = "Defined at backend/agents/router.py:59 (_ASK_PLAN_SAFE_TOOLS, variable).\n- backend/agents/router.py:107 [reference]"

    def test_not_found_summary_gets_the_index_answer(self):
        from agents.swe_loop import _keep_index_answer
        out = _keep_index_answer("Not found in the files that could be opened.", self.IDX)
        self.assertIn("router.py:59", out)
        self.assertIn("Model notes", out)

    def test_correct_summary_is_kept(self):
        from agents.swe_loop import _keep_index_answer
        s = "Defined at backend/agents/router.py:59, used at :107."
        self.assertEqual(_keep_index_answer(s, self.IDX), s)

    def test_no_index_definition_keeps_summary(self):
        from agents.swe_loop import _keep_index_answer
        self.assertEqual(_keep_index_answer("Not found.", "3 matches"), "Not found.")


if __name__ == "__main__":
    unittest.main()


