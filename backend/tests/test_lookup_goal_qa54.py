from tools.coding_harness import lookup_goal, report_only_goal


def test_search_questions_are_lookup():
    for q in (
        "Where is the autonomy config key read and written in this repo? List file:line for each.",
        "Find the function that guesses the context window size for local models. Give its file:line.",
        "Which places across backend and frontend reference port 8000?",
        "List every caller of needs_approval",
        "where is run_coding_agent defined?",
    ):
        assert lookup_goal(q), q


def test_edit_and_bug_reports_are_not_lookup():
    for q in (
        "fix the bug in fen.py",
        "Find the bug in mathutils.py and fix it",
        "rename helper foo to bar in every file",
        "Model serialization drops private attrs\n\n```python\nclass A: ...\n```",
    ):
        assert not lookup_goal(q), q


def test_report_only_unchanged():
    assert report_only_goal("run the tests and tell me which fail, don't change any files")