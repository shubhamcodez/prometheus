"""QA-49: Ask mode with a linked folder keeps a read-only coding pass."""
from unittest.mock import patch

from agents.router import apply_supervisor_gates


def _plan(tool):
    return {"run_agent": True, "agents": [{"tool": tool, "goal": "trace the Confirm click"}]}


def test_ask_with_workspace_turns_writer_into_readonly_coding():
    with patch("agents.router._workspace_linked", return_value=True):
        out = apply_supervisor_gates(_plan("swe"), mode="ask")
    assert out["run_agent"] and out["agents"][0]["tool"] == "coding"


def test_ask_without_workspace_still_drops_writers():
    with patch("agents.router._workspace_linked", return_value=False):
        out = apply_supervisor_gates(_plan("shell"), mode="ask")
    assert not out["run_agent"]


def test_ask_edit_request_still_dropped():
    with patch("agents.router._workspace_linked", return_value=True):
        out = apply_supervisor_gates({"run_agent": True, "agents": [{"tool": "swe", "goal": "fix the bug in fen.py and save the file"}]}, mode="ask")
    assert not out["run_agent"]


def test_plan_mode_unchanged():
    with patch("agents.router._workspace_linked", return_value=True):
        out = apply_supervisor_gates(_plan("swe"), mode="plan")
    assert not out["run_agent"]


def test_ask_coding_mode_does_not_grant_harness_live_writes():
    from agents.execution_policy import coding_harness_may_write

    with patch("agents.execution_policy.get_run_mode", return_value="ask"):
        assert coding_harness_may_write() is False


if __name__ == "__main__":
    test_ask_with_workspace_turns_writer_into_readonly_coding()
    test_ask_without_workspace_still_drops_writers()
    test_ask_edit_request_still_dropped()
    test_plan_mode_unchanged()
    test_ask_coding_mode_does_not_grant_harness_live_writes()