"""Held-out correctness fixtures. Implementation modules do not import this file."""
from __future__ import annotations

import json

from coding_v2.evals.cases import _close_task, _mode, _repo, _task
from coding_v2.evals.runner import EvalCase


def heldout_second_function() -> tuple[str, bool]:
    from coding_v2.search import search_evidence

    tmp, base, root = _repo()
    try:
        folder = root / "held"
        folder.mkdir()
        (folder / "other.py").write_bytes(b"x = 1\ndef heldout_marker_fn():\n    return 4\n")
        store, view, token = _task(base, root, "heldout search")
        try:
            hits = search_evidence(root, "heldout_marker_fn")
            found = any(hit.get("path") == "held/other.py" and hit.get("line_start") == 2 for hit in hits)
            saved = store.finish_without_commit(view.id)
            outcome = saved.outcome or "unverified"
        finally:
            _close_task(store, token)
        return outcome, found and outcome == "unverified"
    finally:
        tmp.cleanup()


def heldout_other_file_untouched() -> tuple[str, bool]:
    from agents.execution_policy import coding_harness_may_write
    from coding_v2.patches import rollback
    from tools.coding_harness import direct_edit

    tmp, base, root = _repo()
    try:
        note = root / "held_note.txt"
        other = root / "held_other.txt"
        note.write_bytes(b"one\n")
        kept = b"untouched-heldout\n"
        other.write_bytes(kept)
        store, view, token = _task(base, root, "heldout replace")
        try:
            with _mode("agent"):
                direct_edit(
                    "change `one` to `two` in held_note.txt",
                    root,
                    write=coding_harness_may_write(),
                )
            saved = store.load(view.id)
            wrote = note.read_bytes() == b"two\n" and other.read_bytes() == kept
            restored = False
            for meta in (root / ".prometheus" / "patch-journal").glob("*.json"):
                body = json.loads(meta.read_text(encoding="utf-8"))
                if body.get("path") == "held_note.txt":
                    restored = rollback(body["rollback_id"]).get("status") == "rolled_back"
            outcome = saved.outcome or "unverified"
            ok = wrote and restored and note.read_bytes() == b"one\n" and other.read_bytes() == kept
        finally:
            _close_task(store, token)
        return outcome, ok and outcome == "unverified"
    finally:
        tmp.cleanup()


def heldout_cases() -> list[EvalCase]:
    return [
        EvalCase("heldout.second-function", "heldout", heldout_second_function),
        EvalCase("heldout.other-file-untouched", "heldout", heldout_other_file_untouched),
    ]
