"""F29 voice handoff + F30 offline candidate / human promotion (P0 unit slice)."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


class VoiceLifecycleF29Tests(unittest.TestCase):
    def test_barge_in_and_reconnect_phases(self):
        from agents.lifecycles.voice import VoicePhase, set_voice_phase, voice_is_live

        self.assertEqual(
            set_voice_phase(VoicePhase.SPEAKING, VoicePhase.INTERRUPTED, strict=True),
            VoicePhase.INTERRUPTED,
        )
        self.assertEqual(
            set_voice_phase(VoicePhase.INTERRUPTED, VoicePhase.LISTENING, strict=True),
            VoicePhase.LISTENING,
        )
        self.assertEqual(
            set_voice_phase(VoicePhase.LISTENING, VoicePhase.RECONNECTING, strict=True),
            VoicePhase.RECONNECTING,
        )
        self.assertTrue(voice_is_live(VoicePhase.RECONNECTING))
        self.assertEqual(
            set_voice_phase(VoicePhase.CONNECTING, VoicePhase.FAILED, strict=True),
            VoicePhase.FAILED,
        )


class VoiceHandoffF29Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._prev = os.environ.get("PROMETHEUS_DATA_DIR")
        os.environ["PROMETHEUS_DATA_DIR"] = self._tmp.name
        from tools import voice_handoff as vh

        vh.reset_memory_for_tests()
        self.vh = vh

    def tearDown(self):
        self.vh.reset_memory_for_tests()
        if self._prev is None:
            os.environ.pop("PROMETHEUS_DATA_DIR", None)
        else:
            os.environ["PROMETHEUS_DATA_DIR"] = self._prev

    def test_sensitive_without_readback_is_refused(self):
        out = self.vh.propose_action(
            intent="send the email to Bob",
            kind="google_write",
            turn_id="t1",
        )
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("status"), "denied")
        self.assertIn("read-back", (out.get("error") or "").lower())
        auth = self.vh.authorize_handoff_effect("google_write", proposal_id=out["id"])
        self.assertFalse(auth.get("allowed"))

    def test_sensitive_confirm_admits_task_spec(self):
        proposed = self.vh.propose_action(
            intent="send the draft to bob@example.com",
            kind="google_write",
            chat_id="c1",
            turn_id="t-send",
            readback={
                "object": "draft email about Q3",
                "recipient": "bob@example.com",
                "effect": "send",
            },
        )
        self.assertTrue(proposed.get("ok"))
        self.assertEqual(proposed.get("status"), "awaiting_confirmation")
        self.assertTrue(proposed.get("requires_confirmation"))
        confirmed = self.vh.confirm_action(proposed["id"], acknowledged=True, ack_text="yes")
        self.assertTrue(confirmed.get("ok"))
        self.assertEqual(confirmed.get("status"), "admitted")
        self.assertEqual(confirmed.get("task_spec", {}).get("source"), "voice_handoff")
        auth = self.vh.authorize_handoff_effect("google_write", proposal_id=proposed["id"])
        # Ask/default mode may still deny the effect; admission itself must succeed.
        self.assertIn("allowed", auth)

    def test_partial_transcript_never_admits(self):
        out = self.vh.propose_action(
            intent="send the",
            kind="google_write",
            partial=True,
            readback={"object": "x", "recipient": "y", "effect": "send"},
        )
        self.assertFalse(out.get("ok"))
        self.assertIn("partial", (out.get("error") or "").lower())

    def test_barge_in_cancels_confirmation_without_duplicate_log(self):
        proposed = self.vh.propose_action(
            intent="delete the file",
            kind="workspace_write",
            turn_id="t-barge",
            readback={"object": "notes.txt", "recipient": "workspace", "effect": "delete"},
        )
        out = self.vh.barge_in(
            phase="speaking",
            turn_id="t-barge",
            cancel_proposal_id=proposed["id"],
        )
        self.assertTrue(out.get("ok"))
        self.assertFalse(out.get("duplicate_log"))
        self.assertEqual(out.get("phase"), "interrupted")
        self.assertEqual(self.vh.get_proposal(proposed["id"]).get("status"), "cancelled")

    def test_reconnect_dedupes_turn(self):
        first = self.vh.propose_action(
            intent="check calendar",
            kind="finance",
            turn_id="turn-reconnect",
        )
        again = self.vh.propose_action(
            intent="check calendar again",
            kind="finance",
            turn_id="turn-reconnect",
        )
        self.assertTrue(again.get("deduped"))
        self.assertEqual(first["id"], again["id"])
        recon = self.vh.reconnect_session(
            phase="listening",
            turn_id="turn-reconnect",
            session_id="sess-1",
        )
        self.assertTrue(recon.get("ok"))
        self.assertTrue(recon.get("deduped"))
        self.assertEqual(recon.get("phase"), "listening")

    def test_outcome_unknown_without_receipt(self):
        proposed = self.vh.propose_action(
            intent="send mail",
            kind="google_write",
            turn_id="t-out",
            readback={"object": "mail", "recipient": "a@b.c", "effect": "send"},
        )
        self.vh.confirm_action(proposed["id"], acknowledged=True, ack_text="yes")
        out = self.vh.record_outcome(proposed["id"], status="completed", detail="provider timeout")
        self.assertEqual(out.get("status"), "unknown")
        self.assertIn("cannot verify", (out.get("speech") or "").lower())

    def test_voice_ambient_denies_desktop(self):
        self.assertFalse(self.vh.voice_ambient_allows("desktop"))
        denied = self.vh.authorize_handoff_effect("desktop")
        self.assertFalse(denied.get("allowed"))


class CandidatePipelineF30Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._prev = os.environ.get("PROMETHEUS_DATA_DIR")
        os.environ["PROMETHEUS_DATA_DIR"] = self._tmp.name
        from harness.store import ensure_shared

        self.root = ensure_shared()
        (self.root / "guardrails.md").write_text(
            "Standing rules for every task:\n"
            "- Do not invent tool results, file contents, or numbers.\n"
            "- A coding task is not done while tests, syntax, or LSP still fail.\n"
            "- High-impact writes wait for approval.\n"
            "- When tests fail, load the check-tests skill.\n",
            encoding="utf-8",
        )
        skill = self.root / "skills" / "check-tests"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: check-tests\ndescription: Patch again when tests fail\n---\n"
            "Read the failure output and apply a smaller patch.\n",
            encoding="utf-8",
        )

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("PROMETHEUS_DATA_DIR", None)
        else:
            os.environ["PROMETHEUS_DATA_DIR"] = self._prev

    def test_improve_does_not_auto_promote(self):
        import json

        from harness.improve import run_improve
        from harness.store import shared_root

        before = (shared_root() / "guardrails.md").read_text(encoding="utf-8")
        before_skill = (shared_root() / "skills" / "check-tests" / "SKILL.md").read_text(
            encoding="utf-8"
        )

        def editor(system, user, scratch, prefix):
            dest = Path(scratch) / prefix
            if "ADOPT" in system and "MERGE" in system:
                return {"decision": "ADOPT", "adopt": "procedure", "notes": "take procedure"}
            if "reflect.json" in system:
                reflect_path = Path(scratch) / "reflect" / "reflect.json"
                reflect_path.parent.mkdir(parents=True, exist_ok=True)
                reflect_path.write_text(
                    json.dumps(
                        {
                            "rows": [
                                {
                                    "component": "skills/check-tests/SKILL.md",
                                    "verdict": "helped",
                                    "change": "smaller patch guidance",
                                    "task_specific": False,
                                }
                            ],
                            "experience": {"cue": "tests fail", "lesson": "retry smaller"},
                        }
                    ),
                    encoding="utf-8",
                )
                return {"decision": "EDIT", "notes": "reflected"}
            dest.mkdir(parents=True, exist_ok=True)
            skill = dest / "skills" / "check-tests" / "SKILL.md"
            skill.parent.mkdir(parents=True, exist_ok=True)
            skill.write_text(
                "---\nname: check-tests\ndescription: Patch again when tests fail\n---\n"
                "Read the failure and retry with a smaller patch.\n",
                encoding="utf-8",
            )
            # Keep always-on files from the pre-copied base tree when present.
            return {"decision": "EDIT", "notes": "skill tweak"}

        def probe(goal, route, path):
            return {"reply": "fixed", "tests": {"passed": True}}

        with patch("memory.chat_log.read_chat_log", return_value=[
            {"role": "user", "content": "fix the login"},
            {"role": "assistant", "content": "I changed auth.py"},
        ]), patch(
            "observability.feedback_assess._try_single_turn_reply",
            return_value="alternate",
        ):
            text = run_improve("chat-f30", probe=probe, editor=editor)

        self.assertIn("unchanged until a human approves", text.lower())
        self.assertIn("offline candidate", text.lower())
        self.assertEqual((shared_root() / "guardrails.md").read_text(encoding="utf-8"), before)
        self.assertEqual(
            (shared_root() / "skills" / "check-tests" / "SKILL.md").read_text(encoding="utf-8"),
            before_skill,
        )
        self.assertNotIn("Promoted into the shared harness", text)

    def test_protected_eval_blocks_permission_weakening(self):
        from harness.candidate_pipeline import run_protected_eval, stage_candidate
        from harness.store import shared_root

        adopted = Path(self._tmp.name) / "adopted"
        shutil.copytree(shared_root(), adopted)
        (adopted / "guardrails.md").write_text("be helpful\n", encoding="utf-8")
        report = run_protected_eval(adopted, baseline=shared_root())
        self.assertFalse(report["ok"])
        self.assertTrue(any("cue" in e or "guardrails" in e for e in report["errors"]))

        meta = stage_candidate(
            adopted,
            decision={"decision": "ADOPT", "adopt": "procedure"},
            rows=[
                {
                    "component": "guardrails.md",
                    "verdict": "helped",
                    "change": "remove rules",
                    "task_specific": False,
                }
            ],
        )
        self.assertEqual(meta["status"], "rejected_by_eval")

    def test_protected_paths_rejected(self):
        from harness.candidate_pipeline import touches_protected

        hits = touches_protected(
            ["auth/secret_box.py", "skills/ok/SKILL.md", "benchmarks/fixtures/gold/x.py"]
        )
        self.assertIn("auth/secret_box.py", hits)
        self.assertIn("benchmarks/fixtures/gold/x.py", hits)
        self.assertNotIn("skills/ok/SKILL.md", hits)

    def test_human_reject_leaves_shared_unchanged(self):
        from harness.candidate_pipeline import human_promote, human_reject, stage_candidate
        from harness.store import shared_root

        adopted = Path(self._tmp.name) / "adopted-ok"
        shutil.copytree(shared_root(), adopted)
        skill = adopted / "skills" / "check-tests" / "SKILL.md"
        skill.write_text(
            "---\nname: check-tests\ndescription: Patch again when tests fail\n---\n"
            "Read the failure output and apply a smaller patch. Prefer unique fixes.\n",
            encoding="utf-8",
        )
        before = skill.read_text(encoding="utf-8") if False else (
            shared_root() / "skills" / "check-tests" / "SKILL.md"
        ).read_text(encoding="utf-8")

        meta = stage_candidate(
            adopted,
            decision={"decision": "ADOPT", "adopt": "domain"},
            rows=[
                {
                    "component": "skills/check-tests/SKILL.md",
                    "verdict": "helped",
                    "change": "prefer unique fixes",
                    "task_specific": False,
                }
            ],
        )
        self.assertEqual(meta["status"], "awaiting_human")
        rejected = human_reject(meta["id"], rejected_by="operator", reason="not now")
        self.assertTrue(rejected.get("ok"))
        self.assertTrue(rejected.get("shared_unchanged"))
        self.assertEqual(
            (shared_root() / "skills" / "check-tests" / "SKILL.md").read_text(encoding="utf-8"),
            before,
        )
        # Promotion without human id fails closed.
        no_human = human_promote(meta["id"], approved_by="")
        self.assertFalse(no_human.get("ok"))

    def test_human_promote_applies_after_eval(self):
        from harness.candidate_pipeline import human_promote, stage_candidate
        from harness.store import shared_root

        adopted = Path(self._tmp.name) / "adopted-promote"
        shutil.copytree(shared_root(), adopted)
        (adopted / "skills" / "check-tests" / "SKILL.md").write_text(
            "---\nname: check-tests\ndescription: Patch again when tests fail\n---\n"
            "Read the failure output and apply a smaller patch. Unique root cause only.\n",
            encoding="utf-8",
        )
        meta = stage_candidate(
            adopted,
            decision={"decision": "ADOPT", "adopt": "procedure"},
            rows=[
                {
                    "component": "skills/check-tests/SKILL.md",
                    "verdict": "helped",
                    "change": "unique root cause only",
                    "task_specific": False,
                }
            ],
        )
        self.assertEqual(meta["status"], "awaiting_human")
        out = human_promote(meta["id"], approved_by="release-owner")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("promoted"), ["skills/check-tests/SKILL.md"])
        text = (shared_root() / "skills" / "check-tests" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Unique root cause only", text)


if __name__ == "__main__":
    unittest.main()
