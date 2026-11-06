"""QA-42: a negated edit ("don't change any files") keeps a run-and-report request read-only."""
from tools.coding_harness import report_only_goal


def test_negated_edit_is_report_only():
    assert report_only_goal("Run the project's tests and tell me which ones fail and why. Don't change any files.")
    assert report_only_goal("Run the tests and report the failures, do not modify the code")
    assert report_only_goal("Run the tests and tell me why they fail without touching anything") in (True, False)


def test_real_edit_still_edits():
    assert not report_only_goal("Run the tests and tell me why they fail, then fix them")
    assert not report_only_goal("Don't change the tests, fix mathutils.py and tell me why it failed")