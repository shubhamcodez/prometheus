"""Historical-repo mining foundations for coding practice (§15.4 / PR-24).

Wave77 — unit-proven, not S4 Go / not live product mining E2E:

  consented owner + explicit MiningGrant root → scan fixture pattern dirs →
  refuse escape / forbidden / binary / oversized → PatternSource
  (source_kind=historical_approved) → optional PracticeGenerator.generate.

Does **not** claim attested pilot, claim-eligibility attestation, packaged
sandbox soak, or unattended mining of arbitrary user repos without grant.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from learning.consent import ConsentStore
from learning.gates import GateDecision, LearningDenied, require_consent
from learning.practice_generator import (
    GenerationResult,
    PatternSource,
    PracticeGenerator,
    refuse_unsafe_source,
    sanitize_pattern_text,
)
from learning.protected_grader import HiddenCase
from learning.store import LearningStore

_MAX_FILE_BYTES = 64_000
_ALLOWED_TEXT_SUFFIXES = frozenset({".py", ".json", ".md", ".txt"})
_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".tox",
        "dist",
        "build",
    }
)
_FORBIDDEN_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(ssn|social\s*security|medical\s*record|phi|hipaa)\b"),
    re.compile(r"(?i)\b(credit\s*card|cvv|routing\s*number|bank\s*account)\b"),
    re.compile(r"(?i)\b(intimate|regulated\s*record|patient\s*id)\b"),
    re.compile(r"(?i)\b(employer[-_\s]?confidential|proprietary\s*third[-_\s]?party)\b"),
)


@dataclass(frozen=True)
class MiningGrant:
    """Explicit local root the owner approved for historical pattern mining."""

    root: str
    approved: bool = False
    label: str = ""

    def resolved(self) -> Path:
        return Path(self.root).expanduser().resolve()

    def as_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.resolved()),
            "approved": self.approved,
            "label": self.label,
        }


@dataclass
class MinedCandidate:
    ok: bool
    blocked: bool
    code: str
    pattern_dir: str = ""
    source: Optional[PatternSource] = None
    errors: list[str] = field(default_factory=list)
    sanitize: dict[str, Any] = field(default_factory=dict)
    live_mining: bool = False  # foundations never claim live product mining

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "blocked": self.blocked,
            "code": self.code,
            "pattern_dir": self.pattern_dir,
            "source": self.source.as_dict() if self.source else None,
            "errors": list(self.errors),
            "sanitize": dict(self.sanitize),
            "live_mining": False,
            "mastery_eligible": False,
        }


@dataclass
class MiningReport:
    ok: bool
    blocked: bool
    code: str
    grant: dict[str, Any] = field(default_factory=dict)
    candidates: list[MinedCandidate] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    live_mining: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "blocked": self.blocked,
            "code": self.code,
            "grant": dict(self.grant),
            "candidates": [c.as_dict() for c in self.candidates],
            "skipped": list(self.skipped),
            "errors": list(self.errors),
            "live_mining": False,
            "mastery_eligible": False,
            "candidate_count": len(self.candidates),
        }


def _under_grant(path: Path, grant_root: Path) -> bool:
    try:
        path.resolve().relative_to(grant_root)
        return True
    except ValueError:
        return False


def _is_probably_binary(raw: bytes) -> bool:
    if b"\x00" in raw[:4096]:
        return True
    # High ratio of non-text bytes → refuse.
    sample = raw[:4096]
    if not sample:
        return False
    nontext = sum(1 for b in sample if b < 9 or (13 < b < 32) or b == 127)
    return (nontext / len(sample)) > 0.30


def refuse_mining_path(path: Path, grant: MiningGrant) -> GateDecision:
    """Refuse unapproved grants, escapes, and symlink targets outside the grant."""
    if not grant.approved:
        return GateDecision(
            allowed=False,
            code="mining_grant_not_approved",
            reason="MiningGrant.approved must be True before historical mining",
        )
    try:
        grant_root = grant.resolved()
    except OSError as exc:
        return GateDecision(
            allowed=False,
            code="mining_grant_unresolvable",
            reason=f"Grant root unresolvable: {exc}",
        )
    if not grant_root.is_dir():
        return GateDecision(
            allowed=False,
            code="mining_grant_missing",
            reason=f"Grant root is not a directory: {grant_root}",
        )

    try:
        resolved = path.expanduser().resolve()
    except OSError as exc:
        return GateDecision(
            allowed=False,
            code="mining_path_unresolvable",
            reason=f"Path unresolvable: {exc}",
        )

    if not _under_grant(resolved, grant_root):
        # Distinguish symlink escape when the lexically-named path sits under grant
        # but resolves outside (or any other escape).
        try:
            lexical = path.expanduser()
            if lexical.is_symlink():
                return GateDecision(
                    allowed=False,
                    code="mining_symlink_escape",
                    reason="Symlink target escapes approved mining grant",
                )
        except OSError:
            pass
        return GateDecision(
            allowed=False,
            code="mining_path_outside_grant",
            reason="Path escapes approved mining grant root",
        )

    return GateDecision(allowed=True, code="mining_path_admissible")


def _read_text_under_grant(path: Path, grant: MiningGrant) -> tuple[Optional[str], list[str]]:
    gate = refuse_mining_path(path, grant)
    if not gate.allowed:
        return None, [gate.reason]
    if path.suffix.lower() not in _ALLOWED_TEXT_SUFFIXES and path.name != "meta.json":
        return None, [f"disallowed suffix: {path.suffix}"]
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, [f"read failed: {exc}"]
    if len(raw) > _MAX_FILE_BYTES:
        return None, [f"file exceeds {_MAX_FILE_BYTES} bytes"]
    if _is_probably_binary(raw):
        return None, ["binary or non-text content refused"]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, ["utf-8 decode failed"]
    for pat in _FORBIDDEN_MARKERS:
        if pat.search(text):
            return None, [f"forbidden source class ({pat.pattern})"]
    return text, []


def _cases_from_meta(rows: Any, *, field_name: str) -> tuple[HiddenCase, ...]:
    if not isinstance(rows, list):
        raise ValueError(f"{field_name} must be a list")
    out: list[HiddenCase] = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"{field_name}[{i}] must be an object")
        cid = str(row.get("case_id") or f"{field_name}_{i}")
        if "input" not in row or "expected" not in row:
            raise ValueError(f"{field_name}[{i}] requires input and expected")
        out.append(
            HiddenCase(
                case_id=cid,
                input=row["input"],
                expected=row["expected"],
            )
        )
    return tuple(out)


def load_pattern_dir(pattern_dir: Path, grant: MiningGrant) -> MinedCandidate:
    """Load one fixture pattern directory into a PatternSource candidate."""
    gate = refuse_mining_path(pattern_dir, grant)
    if not gate.allowed:
        return MinedCandidate(
            ok=False,
            blocked=True,
            code=gate.code,
            pattern_dir=str(pattern_dir),
            errors=[gate.reason],
        )

    meta_path = pattern_dir / "meta.json"
    baseline_path = pattern_dir / "baseline.py"
    reference_path = pattern_dir / "reference.py"
    for required in (meta_path, baseline_path, reference_path):
        if not required.is_file():
            return MinedCandidate(
                ok=False,
                blocked=True,
                code="pattern_incomplete",
                pattern_dir=str(pattern_dir),
                errors=[f"missing required file: {required.name}"],
            )

    meta_text, meta_errs = _read_text_under_grant(meta_path, grant)
    if meta_text is None:
        return MinedCandidate(
            ok=False,
            blocked=True,
            code="meta_refused",
            pattern_dir=str(pattern_dir),
            errors=meta_errs,
        )
    try:
        meta = json.loads(meta_text)
    except json.JSONDecodeError as exc:
        return MinedCandidate(
            ok=False,
            blocked=True,
            code="meta_invalid_json",
            pattern_dir=str(pattern_dir),
            errors=[str(exc)],
        )
    if not isinstance(meta, dict):
        return MinedCandidate(
            ok=False,
            blocked=True,
            code="meta_invalid_json",
            pattern_dir=str(pattern_dir),
            errors=["meta.json must be an object"],
        )
    if not meta.get("approved"):
        return MinedCandidate(
            ok=False,
            blocked=True,
            code="pattern_not_approved",
            pattern_dir=str(pattern_dir),
            errors=["meta.json approved must be true"],
        )

    baseline_text, base_errs = _read_text_under_grant(baseline_path, grant)
    reference_text, ref_errs = _read_text_under_grant(reference_path, grant)
    if baseline_text is None or reference_text is None:
        return MinedCandidate(
            ok=False,
            blocked=True,
            code="source_refused",
            pattern_dir=str(pattern_dir),
            errors=(base_errs or []) + (ref_errs or []),
        )

    issue = str(meta.get("issue_summary") or f"Historical pattern from {pattern_dir.name}")
    issue_s = sanitize_pattern_text(issue)
    base_s = sanitize_pattern_text(baseline_text)
    ref_s = sanitize_pattern_text(reference_text)
    sanitize_blob = {
        "issue": issue_s.as_dict(),
        "baseline": base_s.as_dict(),
        "reference": ref_s.as_dict(),
    }
    if not (issue_s.ok and base_s.ok and ref_s.ok):
        return MinedCandidate(
            ok=False,
            blocked=True,
            code="sanitize_failed",
            pattern_dir=str(pattern_dir),
            errors=issue_s.errors + base_s.errors + ref_s.errors,
            sanitize=sanitize_blob,
        )

    try:
        hidden = _cases_from_meta(meta.get("hidden_cases"), field_name="hidden_cases")
        mutations = _cases_from_meta(meta.get("mutations") or [], field_name="mutations")
    except ValueError as exc:
        return MinedCandidate(
            ok=False,
            blocked=True,
            code="cases_invalid",
            pattern_dir=str(pattern_dir),
            errors=[str(exc)],
            sanitize=sanitize_blob,
        )

    gold_raw = meta.get("gold_tokens") or []
    gold_tokens = tuple(str(t) for t in gold_raw) if isinstance(gold_raw, list) else ()
    skill_id = str(meta.get("skill_id") or f"coding.{pattern_dir.name}")
    entry_name = str(meta.get("entry_name") or "solve")
    source = PatternSource(
        skill_id=skill_id,
        issue_summary=issue_s.text,
        baseline_source=base_s.text,
        reference_source=ref_s.text,
        hidden_cases=hidden,
        mutations=mutations,
        gold_tokens=gold_tokens,
        entry_name=entry_name,
        source_kind="historical_approved",
        item_family=str(meta.get("item_family") or f"practice:{skill_id}"),
        held_out_family=str(
            meta.get("held_out_family") or f"assess:{skill_id}:{meta.get('item_version') or 'v1'}"
        ),
        item_version=str(meta.get("item_version") or "v1"),
        approved=True,
    )
    unsafe = refuse_unsafe_source(source)
    if not unsafe.allowed:
        return MinedCandidate(
            ok=False,
            blocked=True,
            code=unsafe.code,
            pattern_dir=str(pattern_dir),
            errors=[unsafe.reason],
            sanitize=sanitize_blob,
        )

    from ontology.competency import verify_assessment_disjointness

    disjoint = verify_assessment_disjointness(
        practice_families=[source.item_family],
        held_out_family=source.held_out_family,
    )
    if not disjoint.allowed:
        return MinedCandidate(
            ok=False,
            blocked=True,
            code=disjoint.code,
            pattern_dir=str(pattern_dir),
            errors=[disjoint.reason],
            sanitize=sanitize_blob,
        )

    return MinedCandidate(
        ok=True,
        blocked=False,
        code="mined",
        pattern_dir=str(pattern_dir.resolve()),
        source=source,
        sanitize=sanitize_blob,
    )


def _iter_pattern_dirs(root: Path) -> list[Path]:
    patterns_root = root / "patterns"
    base = patterns_root if patterns_root.is_dir() else root
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        # Prune junk + do not follow symlinked dirs.
        dirnames[:] = [
            d
            for d in dirnames
            if d not in _SKIP_DIR_NAMES and not (Path(dirpath) / d).is_symlink()
        ]
        names = set(filenames)
        if {"meta.json", "baseline.py", "reference.py"} <= names:
            found.append(Path(dirpath))
    return sorted(found)


class HistoricalRepoMiner:
    """Mine consented, granted local fixture trees into PatternSource candidates."""

    def __init__(
        self,
        *,
        store: Optional[LearningStore] = None,
        consents: Optional[ConsentStore] = None,
        generator: Optional[PracticeGenerator] = None,
    ):
        self.store = store or LearningStore()
        self.consents = consents or ConsentStore()
        self.generator = generator or PracticeGenerator(
            store=self.store, consents=self.consents
        )

    def mine(
        self,
        *,
        owner_id: str,
        scope_id: str,
        grant: MiningGrant,
        max_candidates: int = 32,
    ) -> MiningReport:
        consent = self.consents.get_active(owner_id, scope_id)
        decision = require_consent(consent is not None, action="repo_mining")
        if not decision.allowed:
            raise LearningDenied(decision.reason, code=decision.code)

        if not grant.approved:
            return MiningReport(
                ok=False,
                blocked=True,
                code="mining_grant_not_approved",
                grant=grant.as_dict() if grant.root else {},
                errors=["MiningGrant.approved must be True"],
            )

        try:
            grant_root = grant.resolved()
        except OSError as exc:
            return MiningReport(
                ok=False,
                blocked=True,
                code="mining_grant_unresolvable",
                grant={"root": grant.root, "approved": grant.approved, "label": grant.label},
                errors=[str(exc)],
            )

        path_gate = refuse_mining_path(grant_root, grant)
        if not path_gate.allowed:
            return MiningReport(
                ok=False,
                blocked=True,
                code=path_gate.code,
                grant=grant.as_dict(),
                errors=[path_gate.reason],
            )

        candidates: list[MinedCandidate] = []
        skipped: list[dict[str, Any]] = []
        for pattern_dir in _iter_pattern_dirs(grant_root):
            if len(candidates) >= max(1, int(max_candidates)):
                skipped.append(
                    {
                        "pattern_dir": str(pattern_dir),
                        "code": "max_candidates_reached",
                    }
                )
                continue
            mined = load_pattern_dir(pattern_dir, grant)
            if mined.ok and mined.source is not None:
                candidates.append(mined)
            else:
                skipped.append(mined.as_dict())

        ok = bool(candidates)
        return MiningReport(
            ok=ok,
            blocked=not ok,
            code="mined" if ok else "no_candidates",
            grant=grant.as_dict(),
            candidates=candidates,
            skipped=skipped,
            errors=[] if ok else ["no admissible historical patterns under grant"],
        )

    def mine_and_generate(
        self,
        *,
        owner_id: str,
        scope_id: str,
        grant: MiningGrant,
        max_candidates: int = 8,
    ) -> dict[str, Any]:
        """Mine then synthesize practice for each admissible candidate.

        Never sets mastery_eligible. Does not claim live product mining E2E.
        """
        report = self.mine(
            owner_id=owner_id,
            scope_id=scope_id,
            grant=grant,
            max_candidates=max_candidates,
        )
        generations: list[dict[str, Any]] = []
        if report.ok:
            for cand in report.candidates:
                assert cand.source is not None
                result: GenerationResult = self.generator.generate(
                    owner_id=owner_id,
                    scope_id=scope_id,
                    source=cand.source,
                )
                if result.ok and result.item is not None:
                    try:
                        from ontology.provenance import record_learning_provenance

                        record_learning_provenance(
                            kind="practice",
                            record_id=result.item.item_id,
                            owner_id=owner_id,
                            scope_id=scope_id,
                            parent_uri=f"mining:{Path(cand.pattern_dir).name}",
                            root=self.store.root.parent,
                        )
                    except Exception:
                        pass
                generations.append(
                    {
                        "pattern_dir": cand.pattern_dir,
                        "generation": result.as_dict(),
                    }
                )
        any_ok = any(g["generation"].get("ok") for g in generations)
        return {
            "ok": bool(report.ok and any_ok),
            "blocked": not (report.ok and any_ok),
            "code": "mined_and_generated" if (report.ok and any_ok) else report.code,
            "mining": report.as_dict(),
            "generations": generations,
            "live_mining": False,
            "mastery_eligible": False,
        }


def mine_historical_patterns(
    *,
    owner_id: str,
    scope_id: str,
    grant: MiningGrant,
    consents: Optional[ConsentStore] = None,
    store: Optional[LearningStore] = None,
) -> MiningReport:
    return HistoricalRepoMiner(store=store, consents=consents).mine(
        owner_id=owner_id, scope_id=scope_id, grant=grant
    )
