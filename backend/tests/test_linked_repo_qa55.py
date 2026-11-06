from unittest.mock import patch

from tools.coding_scope import scope_prompt_line


def test_linked_repo_line_without_coding_toggle(tmp_path):
    with patch("config.get_workspace_root", return_value=str(tmp_path)):
        line = scope_prompt_line()
    assert "LINKED REPO" in line and str(tmp_path) in line


def test_no_line_without_a_linked_repo():
    with patch("config.get_workspace_root", return_value=""):
        assert scope_prompt_line() == ""
