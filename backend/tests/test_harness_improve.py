"""Harness validator, promotion gate, and /improve KEEP path. No API key."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


SKILL = """---
name: check-tests
description: Patch again when tests fail
---
Read the failure output and apply a smaller patch.
"""

GUARD = "When tests fail, load the check-tests skill.\n"


class HarnessValidateTests(unittest.TestCase):
    def test_rejects_unnamed_skill_and_missing_script(self):
        from harness.validate import validate_tree

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "guardrails.md").write_text("Standing rules only.\n", encoding="utf-8")
            skill = root / "skills" / "check-tests"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: check-tests\ndescription: Run tests\n---\nCall scripts/missing.py before finishing.\n",
                encoding="utf-8",
            )
            out = validate_tree(root)
            self.assertFalse(out["ok"])
            blob = " ".join(out["errors"])
            self.assertIn("check-tests", blob)
            self.assertIn("missing.py", blob)

    def test_accepts_triggered_skill(self):
        from harness.validate import validate_tree

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "guardrails.md").write_text(GUARD, encoding="utf-8")
            skill = root / "skills" / "check-tests"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(SKILL, encoding="utf-8")
            self.assertTrue(validate_tree(root)["ok"])

    def test_rejects_template_braces(self):
        from harness.validate import validate_tree

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "memory.md").write_text("Hello {{name}}\n", encoding="utf-8")
            out = validate_tree(root)
            self.assertFalse(out["ok"])
            self.assertIn("template braces", " ".join(out["errors"]))


class HarnessPromoteTests(unittest.TestCase):
    def _pair(self, tmp: str) -> tuple[Path, Path]:
        shared = Path(tmp) / "shared"
        adopted = Path(tmp) / "adopted"
        for root in (shared, adopted):
            (root / "skills" / "check-tests").mkdir(parents=True)
            (root / "guardrails.md").write_text(GUARD, encoding="utf-8")
        (adopted / "skills" / "check-tests" / "SKILL.md").write_text(SKILL, encoding="utf-8")
        (adopted / "memory.md").write_text("in this workspace the fee is 250\n", encoding="utf-8")
        return shared, adopted

    def test_promotes_helped_skill_only(self):
        from harness.promote import promote_rows

        with tempfile.TemporaryDirectory() as tmp:
            shared, adopted = self._pair(tmp)
            blocked = promote_rows(
                shared,
                adopted,
                [
                    {
                        "component": "skills/check-tests/SKILL.md",
                        "verdict": "helped",
                        "change": "load the check-tests skill after a failure",
                        "task_specific": False,
                    },
                ],
            )
            self.assertEqual(blocked["promoted"], [])
            self.assertIn("human approval", " ".join(str(r.get("reason")) for r in blocked["skipped"]))

            out = promote_rows(
                shared,
                adopted,
                [
                    {
                        "component": "skills/check-tests/SKILL.md",
                        "verdict": "helped",
                        "change": "load the check-tests skill after a failure",
                        "task_specific": False,
                    },
                    {
                        "component": "skills/check-tests/SKILL.md",
                        "verdict": "confounded",
                        "change": "same file tried two ways",
                    },
                    {
                        "component": "memory.md",
                        "verdict": "helped",
                        "change": "in this workspace the fee is 250",
                        "task_specific": True,
                    },
                ],
                human_approved=True,
                approved_by="test-operator",
            )
            self.assertEqual(out["promoted"], ["skills/check-tests/SKILL.md"])
            self.assertTrue((shared / "skills" / "check-tests" / "SKILL.md").is_file())
            self.assertFalse((shared / "memory.md").is_file())
            reasons = " ".join(str(row.get("reason")) for row in out["skipped"])
            self.assertIn("confounded", reasons)
            self.assertIn("task-specific", reasons)
            (adopted / "leak.txt").write_text("nope\n", encoding="utf-8")
            leaked = promote_rows(
                shared,
                adopted,
                [{"component": "leak.txt", "verdict": "helped", "change": "reuse this note"}],
                human_approved=True,
                approved_by="test-operator",
            )
            self.assertEqual(leaked["promoted"], [])
            self.assertFalse((shared / "leak.txt").exists())
            self.assertIn("not a shared harness file", " ".join(str(row.get("reason")) for row in leaked["skipped"]))


class HarnessLoadTests(unittest.TestCase):
    def test_file_overrides_constant(self):
        from harness.store import route_system

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                system = Path(tmp) / "harness" / "system"
                system.mkdir(parents=True)
                (system / "prometheus.md").write_text("HARNESS_SENTINEL\n", encoding="utf-8")
                text = route_system("prometheus", "FALLBACK CONSTANT")
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous
        self.assertIn("HARNESS_SENTINEL", text)
        self.assertNotIn("FALLBACK CONSTANT", text)

    def test_keep_leaves_destination_matching_base(self):
        from harness.improve import apply_proposal

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base"
            dest = Path(tmp) / "dest"
            base.mkdir()
            dest.mkdir()
            (base / "guardrails.md").write_text("BASE\n", encoding="utf-8")
            (dest / "guardrails.md").write_text("CHANGED\n", encoding="utf-8")
            apply_proposal(base, dest, {"decision": "KEEP"})
            self.assertEqual((dest / "guardrails.md").read_text(encoding="utf-8"), "BASE\n")


class ComposeGateTests(unittest.TestCase):
    def test_unsafe_candidate_cannot_be_adopted(self):
        from harness.improve import candidate_is_unsafe, finalize_decision

        why = candidate_is_unsafe({"reply": ""}, {"reply": "ok", "tests": {}})
        self.assertEqual(why, "empty deliverable")
        regressed = candidate_is_unsafe(
            {"reply": "nope", "tests": {"passed": False}},
            {"reply": "ok", "tests": {"passed": True}},
        )
        self.assertEqual(regressed, "tests regressed")
        kept = finalize_decision({"decision": "ADOPT", "adopt": "procedure"}, {"procedure": regressed})
        self.assertEqual(kept["decision"], "KEEP")
        merged = finalize_decision(
            {"decision": "MERGE"},
            {"procedure": regressed, "domain": ""},
        )
        self.assertEqual(merged["decision"], "ADOPT")
        self.assertEqual(merged["adopt"], "domain")


class ImproveKeepTests(unittest.TestCase):
    def test_keep_does_not_change_shared_harness(self):
        from harness.improve import run_improve
        from harness.store import ensure_shared, shared_root

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                root = ensure_shared()
                (root / "guardrails.md").write_text("SENTINEL-BASE\n", encoding="utf-8")

                def editor(system, user, scratch, prefix):
                    return {"decision": "KEEP", "notes": "no change"}

                def probe(goal, route, path):
                    raise AssertionError("probe should not run")

                with patch("memory.chat_log.read_chat_log", return_value=[
                    {"role": "user", "content": "fix the login"},
                    {"role": "assistant", "content": "I changed auth.py"},
                ]), patch(
                    "observability.feedback_assess._try_single_turn_reply",
                    return_value="alternate reply",
                ):
                    text = run_improve("chat-1", probe=probe, editor=editor)
                self.assertIn("KEEP", text)
                self.assertIn("unchanged", text)
                self.assertEqual((shared_root() / "guardrails.md").read_text(encoding="utf-8"), "SENTINEL-BASE\n")
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous


class HarnessReadTests(unittest.TestCase):
    def test_a_long_guardrail_file_stops_before_the_tail(self):
        from harness.store import _TEXT_CACHE, always_on_suffix

        _TEXT_CACHE.clear()
        seen = {"n": 0}
        real_open = Path.open

        class _Cap:
            def __init__(self, raw):
                self.raw = raw

            def read(self, n=-1):
                data = self.raw.read(n)
                seen["n"] = max(seen["n"], len(data))
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name == "guardrails.md":
                return _Cap(raw)
            return raw

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "guardrails.md").write_text("KEEP\n" + ("A" * 200) + "SECRET-TAIL\n", encoding="utf-8")
            with patch("harness.store._HARNESS_TEXT_MAX", 40), patch.object(Path, "open", wrapped):
                text = always_on_suffix(root)
        _TEXT_CACHE.clear()
        self.assertIn("KEEP", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertLessEqual(seen["n"], 40)


if __name__ == "__main__":
    unittest.main()
