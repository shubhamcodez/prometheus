"""S4 historical-repo mining foundations (Wave77) — §15.4 / PR-24.

Oracles (8):
1. Consent required for mine
2. Unapproved MiningGrant refused
3. Path outside grant / symlink escape refused
4. Forbidden class (medical/PHI) pattern refused
5. Binary / oversized file refused
6. Clean fixture pattern → historical_approved PatternSource (secrets stripped)
7. mine_and_generate → validated practice; never mastery_eligible; live_mining false
8. Claim catalog heldout_grader_negatives stays attested:false (honesty)

Does **not** claim S4 Go, attested pilot, claim-eligibility flip, or live
historical-repo mining product E2E / packaged soak.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from learning.consent import ConsentStore
from learning.gates import LearningDenied
from learning.repo_mining import (
    HistoricalRepoMiner,
    MiningGrant,
    load_pattern_dir,
    refuse_mining_path,
)
from learning.store import LearningStore


def _write_clean_pattern(root: Path, name: str = "add_bug", *, approved: bool = True) -> Path:
    patterns = root / "patterns" / name
    patterns.mkdir(parents=True, exist_ok=True)
    (patterns / "baseline.py").write_text(
        "def solve(a, b):\n"
        "    return None\n",
        encoding="utf-8",
    )
    (patterns / "reference.py").write_text(
        "def solve(a, b):\n"
        "    return a + b\n",
        encoding="utf-8",
    )
    meta = {
        "skill_id": "coding.add",
        "issue_summary": (
            "Historical add bug for jane.doe@acme.example at "
            "C:\\Users\\janedoe\\proj; api_key=sk_live_SUPERSECRETVALUE99"
        ),
        "entry_name": "solve",
        "approved": approved,
        "item_family": "practice:coding.add",
        "held_out_family": "assess:coding.add:v1",
        "item_version": "v1",
        "gold_tokens": ["__GOLD_EXPECTED_42__"],
        "hidden_cases": [
            {"case_id": "h1", "input": [2, 3], "expected": 5},
            {"case_id": "h2", "input": [-1, 4], "expected": 3},
        ],
        "mutations": [
            {"case_id": "m1", "input": [10, 20], "expected": 30},
            {"case_id": "m2", "input": [0, 0], "expected": 0},
        ],
    }
    (patterns / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return patterns


class RepoMiningTests(unittest.TestCase):
    def test_consent_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            _write_clean_pattern(repo)
            consents = ConsentStore(path=root / "consent.json")
            store = LearningStore(root=root / "learning")
            miner = HistoricalRepoMiner(store=store, consents=consents)
            grant = MiningGrant(root=str(repo), approved=True)
            with self.assertRaises(LearningDenied):
                miner.mine(owner_id="u1", scope_id="s1", grant=grant)

    def test_unapproved_grant_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            _write_clean_pattern(repo)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            miner = HistoricalRepoMiner(store=store, consents=consents)
            grant = MiningGrant(root=str(repo), approved=False)
            report = miner.mine(owner_id="u1", scope_id="s1", grant=grant)
            self.assertFalse(report.ok)
            self.assertTrue(report.blocked)
            self.assertEqual(report.code, "mining_grant_not_approved")
            self.assertFalse(report.as_dict()["live_mining"])

    def test_outside_grant_and_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            outside = root / "outside"
            repo.mkdir()
            outside.mkdir()
            _write_clean_pattern(repo)
            (outside / "secret.py").write_text("x = 1\n", encoding="utf-8")
            grant = MiningGrant(root=str(repo), approved=True)

            d = refuse_mining_path(outside / "secret.py", grant)
            self.assertFalse(d.allowed)
            self.assertEqual(d.code, "mining_path_outside_grant")

            # Symlink escape (skip on platforms that cannot create symlinks).
            link = repo / "escape_link"
            try:
                os.symlink(outside / "secret.py", link, target_is_directory=False)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation not permitted on this host")
            d2 = refuse_mining_path(link, grant)
            self.assertFalse(d2.allowed)
            self.assertIn(d2.code, ("mining_symlink_escape", "mining_path_outside_grant"))

    def test_forbidden_class_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            patterns = _write_clean_pattern(repo, name="phi_bug")
            (patterns / "baseline.py").write_text(
                "def solve(x):\n"
                "    # patient medical record PHI details\n"
                "    return x\n",
                encoding="utf-8",
            )
            (patterns / "reference.py").write_text(
                "def solve(x):\n    return x\n",
                encoding="utf-8",
            )
            grant = MiningGrant(root=str(repo), approved=True)
            mined = load_pattern_dir(patterns, grant)
            self.assertFalse(mined.ok)
            self.assertTrue(mined.blocked)
            self.assertEqual(mined.code, "source_refused")
            self.assertTrue(any("forbidden" in e.lower() for e in mined.errors))

    def test_binary_and_oversized_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            patterns = _write_clean_pattern(repo, name="bin_bug")
            (patterns / "baseline.py").write_bytes(b"\x00\x01\x02" + b"A" * 100)
            grant = MiningGrant(root=str(repo), approved=True)
            mined = load_pattern_dir(patterns, grant)
            self.assertFalse(mined.ok)
            self.assertEqual(mined.code, "source_refused")
            self.assertTrue(any("binary" in e.lower() for e in mined.errors))

            # Oversized
            patterns2 = _write_clean_pattern(repo, name="big_bug")
            (patterns2 / "baseline.py").write_bytes(b"x = 1\n" + b"A" * 70_000)
            mined2 = load_pattern_dir(patterns2, grant)
            self.assertFalse(mined2.ok)
            self.assertTrue(any("exceeds" in e.lower() for e in mined2.errors))

    def test_clean_fixture_mines_historical_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            _write_clean_pattern(repo)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            miner = HistoricalRepoMiner(store=store, consents=consents)
            grant = MiningGrant(root=str(repo), approved=True, label="fixture")
            report = miner.mine(owner_id="u1", scope_id="s1", grant=grant)
            self.assertTrue(report.ok, report.errors)
            self.assertEqual(len(report.candidates), 1)
            src = report.candidates[0].source
            self.assertIsNotNone(src)
            self.assertEqual(src.source_kind, "historical_approved")
            self.assertTrue(src.approved)
            self.assertNotIn("jane.doe@", src.issue_summary)
            self.assertNotIn("sk_live_SUPERSECRETVALUE99", src.issue_summary)
            self.assertFalse(report.as_dict()["live_mining"])
            self.assertFalse(report.as_dict()["mastery_eligible"])

    def test_mine_and_generate_never_mastery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            _write_clean_pattern(repo)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            miner = HistoricalRepoMiner(store=store, consents=consents)
            grant = MiningGrant(root=str(repo), approved=True)
            out = miner.mine_and_generate(owner_id="u1", scope_id="s1", grant=grant)
            self.assertTrue(out["ok"], out)
            self.assertFalse(out["live_mining"])
            self.assertFalse(out["mastery_eligible"])
            gen = out["generations"][0]["generation"]
            self.assertTrue(gen["ok"], gen.get("errors"))
            self.assertFalse(gen["mastery_eligible"])
            self.assertFalse(gen["gold_exposed"])
            self.assertIsNotNone(gen["item"])
            self.assertTrue(gen["item"]["validated"])
            self.assertFalse(gen["item"]["mastery_eligible"])

    def test_claim_catalog_still_unattested(self) -> None:
        import yaml

        path = (
            Path(__file__).resolve().parents[2]
            / "docs"
            / "architecture"
            / "learning-claim-eligibility.yaml"
        )
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        catalog = doc.get("evidence_catalog") or []
        row = next(r for r in catalog if r.get("id") == "heldout_grader_negatives")
        self.assertFalse(row.get("attested"))
        self.assertEqual(doc.get("default_decision"), "deny")
        # Pilot protocol remains unattested too.
        pilot = (
            Path(__file__).resolve().parents[2]
            / "docs"
            / "architecture"
            / "learning-pilot-protocol.yaml"
        )
        pilot_doc = yaml.safe_load(pilot.read_text(encoding="utf-8"))
        self.assertFalse((pilot_doc.get("results") or {}).get("attested"))


if __name__ == "__main__":
    unittest.main()
