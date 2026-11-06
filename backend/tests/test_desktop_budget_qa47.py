"""QA-47: a one-shot desktop goal must not get a hidden time budget that blocks `done`."""
from agents.computer_use.budget import implied_duration, parse_duration


def test_one_shot_goal_has_no_budget():
    g = "Open Settings, go to System > Display, read the resolution. Do not change any setting."
    assert parse_duration(g) is None and implied_duration(g) is None


def test_prose_single_letters_ignored():
    assert parse_duration("press 2 s then wait about 8 h of docs") is None


def test_real_durations_still_parse():
    assert parse_duration("play for 5 minutes") == 300
    assert parse_duration("watch it for 30 seconds") == 30
    assert parse_duration("keep it up 10m") == 600
    assert implied_duration("play chess against the computer") == 900


def test_desktop_agent_ignores_injected_context():
    from agents.desktop_agent import _approval_goal

    g = "Read the display resolution.\n\nWORKSPACE SKILLS\nwait 10 minutes between polls"
    assert parse_duration(_approval_goal(g)) is None