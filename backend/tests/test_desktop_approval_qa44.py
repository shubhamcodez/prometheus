"""QA-44: desktop input always waits for approval, whatever the autonomy level."""
import pytest

from agents import desktop_agent, hitl
import agents.execution_policy as ep
import agents.computer_use.loop as loop_mod


@pytest.mark.parametrize(
    "level",
    ["confirm", "assist", "gated", "low_risk_auto", "limited_auto", "recommend", "draft"],
)
def test_desktop_run_needs_approval_at_every_level(monkeypatch, level):
    monkeypatch.setattr(hitl, "require_desktop_armed", lambda: None)
    monkeypatch.setattr(hitl, "get_autonomy_level", lambda: level)
    monkeypatch.setattr(ep, "mode_label", lambda: "agent")
    queued = []
    monkeypatch.setattr(hitl, "enqueue_approval", lambda **kw: queued.append(kw) or {"id": "x1"})
    ran = []
    monkeypatch.setattr(desktop_agent, "run_computer_use_loop", lambda *a, **k: ran.append(a) or "done")
    out = desktop_agent.run_desktop_agent("Open Notepad and type hi", api_key="k", provider="xai")
    assert "Awaiting user confirmation" in out
    assert len(queued) == 1 and queued[0]["kind"] == "desktop"
    assert ran == []


def test_approved_run_tells_loop_not_to_wait(monkeypatch):
    monkeypatch.setattr(hitl, "require_desktop_armed", lambda: None)
    monkeypatch.setattr(ep, "mode_label", lambda: "agent")
    queued = []
    monkeypatch.setattr(hitl, "enqueue_approval", lambda **kw: queued.append(kw) or {"id": "x2"})
    seen = []
    monkeypatch.setattr(desktop_agent, "run_computer_use_loop", lambda goal, **k: seen.append(goal) or "done")
    desktop_agent.run_desktop_agent(
        "Open Notepad. Wait for confirmation before the first desktop action.\n\nWORKSPACE SKILLS x",
        api_key="k", provider="xai")
    assert queued[0]["execute"]() == "done"
    assert "WORKSPACE SKILLS" not in seen[0] and "Wait for confirmation" not in seen[0]
    assert "already confirmed" in seen[0]
    assert "WORKSPACE" not in queued[0]["summary"]