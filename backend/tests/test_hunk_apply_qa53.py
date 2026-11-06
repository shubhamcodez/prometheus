"""QA-53: approving the last hunk applies the staged change."""
from pathlib import Path

from tools import remaining
from tools.remaining import apply_approved_hunks, approve_hunk, begin_patch_approval


def test_approve_then_apply(tmp_path: Path, monkeypatch):
    f = tmp_path / "m.py"
    f.write_text("def f():\n    return 1\n", encoding="utf-8")
    monkeypatch.setattr("tools.workspace_io.read_file", lambda p, *a, **k: {"ok": True, "content": f.read_text(encoding="utf-8")})
    monkeypatch.setattr("tools.workspace_io.write_file", lambda p, c: (f.write_text(c, encoding="utf-8"), {"ok": True})[1])
    remaining._HUNKS.clear()
    gate = begin_patch_approval("m.py", "return 1", "return 2")
    assert gate["action"] == "ask"
    assert apply_approved_hunks("m.py")["ok"] is False
    for hid in gate["hunks"]:
        approve_hunk("m.py", hid)
    assert apply_approved_hunks("m.py")["ok"] is True
    assert "return 2" in f.read_text(encoding="utf-8")
    assert not remaining._HUNKS.get("m.py")


def test_stale_file_is_refused(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("tools.workspace_io.read_file", lambda p, *a, **k: {"ok": True, "content": "something else"})
    remaining._HUNKS.clear()
    gate = begin_patch_approval("x.py", "return 1", "return 2")
    for hid in gate["hunks"]:
        approve_hunk("x.py", hid)
    out = apply_approved_hunks("x.py")
    assert out["ok"] is False and "changed" in out["error"]