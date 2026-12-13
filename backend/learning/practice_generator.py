"""Coding practice synthesis from consented, sanitized patterns (§15.4 / PR-24).

Wave76 foundations (unit-proven, not S4 Go):

  approved pattern → strip secrets / private identifiers → novel safe variant →
  issue + behavioral oracle (ProtectedFixture) → baseline fail / reference pass /
  mutation checks → no gold leakage → hash + freeze practice item →
  optional grade in coding sandbox.

Wave79 packaged coding-sandbox soak (real ``run_sandboxed_code`` path) lives in
``learning.sandbox_soak`` — install-reject + real-runner grade; not S4 Go.

Does **not** claim attested pilot, claim-eligibility attestation, live historical
repo mining product E2E, or S4 Go. Practice remains never mastery-eligible.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional, Sequence

from learning.consent import ConsentStore
from learning.gates import GateDecision, LearningDenied, require_consent
from learning.practice import PracticeItem, PracticeService
from learning.protected_grader import (
    CandidateFn,
    HiddenCase,
    ProtectedFixture,
    ValidationReport,
    freeze_grader,
    grade_attempt,
)
from learning.store import LearningStore
from observability.redact import redact_text

SandboxRunner = Callable[[str, str, float], dict[str, Any]]

# §15.4 — do not generate from these classes of source material.
_FORBIDDEN_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(ssn|social\s*security|medical\s*record|phi|hipaa)\b"),
    re.compile(r"(?i)\b(credit\s*card|cvv|routing\s*number|bank\s*account)\b"),
    re.compile(r"(?i)\b(intimate|regulated\s*record|patient\s*id)\b"),
    re.compile(r"(?i)\b(employer[-_\s]?confidential|proprietary\s*third[-_\s]?party)\b"),
)

_HOME_PATH = re.compile(
    r"(?i)(?:[A-Za-z]:\\Users\\[^\\\s\"']+|/(?:home|Users)/[^/\s\"']+)"
)
_FN_DEF = re.compile(r"(?m)^def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")


@dataclass(frozen=True)
class PatternSource:
    """User-approved historical / synthetic bug pattern for practice synthesis."""

    skill_id: str
    issue_summary: str
    baseline_source: str
    reference_source: str
    hidden_cases: tuple[HiddenCase, ...]
    mutations: tuple[HiddenCase, ...] = ()
    gold_tokens: tuple[str, ...] = ()
    entry_name: str = "solve"
    source_kind: str = "synthetic"  # synthetic | historical_approved
    item_family: str = ""
    held_out_family: str = ""
    item_version: str = "v1"
    approved: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "issue_summary": self.issue_summary,
            "baseline_source": self.baseline_source,
            "reference_source": self.reference_source,
            "hidden_cases": [asdict(c) for c in self.hidden_cases],
            "mutations": [asdict(c) for c in self.mutations],
            "gold_tokens": list(self.gold_tokens),
            "entry_name": self.entry_name,
            "source_kind": self.source_kind,
            "item_family": self.item_family,
            "held_out_family": self.held_out_family,
            "item_version": self.item_version,
            "approved": self.approved,
        }


@dataclass
class SanitizeReport:
    ok: bool
    text: str
    stripped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GenerationResult:
    ok: bool
    blocked: bool
    code: str
    item: Optional[PracticeItem]
    fixture: Optional[ProtectedFixture]
    report: Optional[ValidationReport]
    sanitize: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    mastery_eligible: bool = False  # always false for practice synthesis
    source_kind: str = ""
    entry_name: str = ""
    reference_source: str = ""
    baseline_source: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "blocked": self.blocked,
            "code": self.code,
            "item": self.item.as_dict() if self.item else None,
            "fixture": self.fixture.as_dict() if self.fixture else None,
            "report": self.report.as_dict() if self.report else None,
            "sanitize": dict(self.sanitize),
            "errors": list(self.errors),
            "mastery_eligible": False,
            "source_kind": self.source_kind,
            "gold_exposed": False,
            "entry_name": self.entry_name,
            "reference_source": self.reference_source,
            "baseline_source": self.baseline_source,
        }


def refuse_unsafe_source(source: PatternSource) -> GateDecision:
    """Refuse credentials / regulated / intimate / proprietary-without-consent material."""
    if not source.approved:
        return GateDecision(
            allowed=False,
            code="pattern_not_approved",
            reason="Pattern must be explicitly user-approved before practice synthesis",
        )
    if source.source_kind not in ("synthetic", "historical_approved"):
        return GateDecision(
            allowed=False,
            code="pattern_source_kind_refused",
            reason=f"Unsupported source_kind={source.source_kind!r}",
        )
    blob = "\n".join(
        [
            source.issue_summary or "",
            source.baseline_source or "",
            source.reference_source or "",
        ]
    )
    for pat in _FORBIDDEN_MARKERS:
        if pat.search(blob):
            return GateDecision(
                allowed=False,
                code="forbidden_source_class",
                reason=f"Source matches forbidden generation class ({pat.pattern})",
            )
    if not source.hidden_cases:
        return GateDecision(
            allowed=False,
            code="missing_hidden_cases",
            reason="Practice synthesis requires at least one hidden behavioral case",
        )
    if not (source.baseline_source or "").strip():
        return GateDecision(
            allowed=False,
            code="missing_baseline",
            reason="Baseline (failing) source required",
        )
    if not (source.reference_source or "").strip():
        return GateDecision(
            allowed=False,
            code="missing_reference",
            reason="Reference (passing) source required",
        )
    return GateDecision(allowed=True, code="source_admissible")


def sanitize_pattern_text(text: str) -> SanitizeReport:
    """Strip secrets and private identifiers from pattern source text."""
    raw = text or ""
    stripped: list[str] = []
    errors: list[str] = []

    # Secrets / tokens first (reuse observability redactor; emails on).
    redacted = redact_text(raw, emails=True, max_len=max(4000, len(raw) + 64))
    if redacted != raw:
        stripped.append("secrets_or_emails")

    # Absolute home paths → synthetic workspace stub.
    if _HOME_PATH.search(redacted):
        redacted = _HOME_PATH.sub("/practice/workspace", redacted)
        stripped.append("home_paths")

    # Residual credential-shaped tokens that redact_text leaves as *** still mark sanitized.
    if "***" in redacted or "[email]" in redacted or "[jwt]" in redacted:
        if "secrets_or_emails" not in stripped:
            stripped.append("secrets_or_emails")

    # Fail closed if an obvious unredacted sk-/ghp- style token remains.
    if re.search(r"\b(?:sk|xai|ghp)_[A-Za-z0-9]{8,}\b", redacted):
        errors.append("unredacted secret token remains after sanitize")

    ok = not errors
    return SanitizeReport(ok=ok, text=redacted, stripped=stripped, errors=errors)


def _novel_entry_name(skill_id: str, entry: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", (entry or "solve").strip()) or "solve"
    skill = re.sub(r"[^A-Za-z0-9]", "", (skill_id or "skill").split(".")[-1])[:12] or "skill"
    digest = hashlib.sha256(f"{skill_id}:{entry}".encode("utf-8")).hexdigest()[:6]
    return f"practice_{skill}_{base}_{digest}"


def novelize_source(source_text: str, *, old_entry: str, new_entry: str) -> str:
    """Create a novel safe variant: rename entry + drop module docstring PII cues."""
    text = source_text or ""
    if old_entry and old_entry != new_entry:
        text = re.sub(
            rf"(?m)^def\s+{re.escape(old_entry)}\s*\(",
            f"def {new_entry}(",
            text,
            count=1,
        )
        # Call-site renames inside the same snippet (simple identifier swap).
        text = re.sub(rf"\b{re.escape(old_entry)}\b", new_entry, text)
    return text


def candidate_fn_from_source(source: str, *, entry: str = "solve") -> CandidateFn:
    """Compile a Python candidate snippet into a callable (in-process validator path)."""
    ns: dict[str, Any] = {}
    try:
        compiled = compile(source, "<practice_candidate>", "exec")
        exec(compiled, ns, ns)  # noqa: S102 — intentional bounded practice compile
    except Exception as exc:  # noqa: BLE001
        def _boom(_inp: Any) -> Any:
            raise RuntimeError(f"candidate_compile_failed: {exc}") from exc

        return _boom
    fn = ns.get(entry)
    if not callable(fn):
        def _missing(_inp: Any) -> Any:
            raise RuntimeError(f"entry {entry!r} not defined in candidate source")

        return _missing

    def _call(inp: Any) -> Any:
        if isinstance(inp, (list, tuple)):
            return fn(*inp)
        if isinstance(inp, dict):
            return fn(**inp)
        return fn(inp)

    return _call


def _default_sandbox_runner(language: str, code: str, timeout_sec: float) -> dict[str, Any]:
    from tools.code_exec import run_sandboxed_code

    return run_sandboxed_code(language, code, timeout_sec)


def _sandbox_harness(source: str, *, entry: str, cases: Sequence[HiddenCase]) -> str:
    """Build a sandbox script that evaluates cases and prints JSON results only."""
    payload = [{"case_id": c.case_id, "input": c.input} for c in cases]
    return (
        "import json\n"
        f"{source}\n"
        f"_CASES = {json.dumps(payload, default=str)}\n"
        "_OUT = []\n"
        "for _c in _CASES:\n"
        "    _inp = _c['input']\n"
        "    try:\n"
        f"        if isinstance(_inp, list):\n"
        f"            _got = {entry}(*_inp)\n"
        f"        elif isinstance(_inp, dict):\n"
        f"            _got = {entry}(**_inp)\n"
        f"        else:\n"
        f"            _got = {entry}(_inp)\n"
        "        _OUT.append({'case_id': _c['case_id'], 'ok': True, 'got': _got})\n"
        "    except Exception as _exc:\n"
        "        _OUT.append({\n"
        "            'case_id': _c['case_id'],\n"
        "            'ok': False,\n"
        "            'error': type(_exc).__name__ + ': ' + str(_exc),\n"
        "        })\n"
        "print('__PRACTICE_RESULTS__' + json.dumps(_OUT, default=str))\n"
    )


def parse_sandbox_results(stdout: str) -> list[dict[str, Any]]:
    marker = "__PRACTICE_RESULTS__"
    text = stdout or ""
    if marker not in text:
        return []
    blob = text.rsplit(marker, 1)[-1].strip().splitlines()[0].strip()
    try:
        rows = json.loads(blob)
    except json.JSONDecodeError:
        return []
    return rows if isinstance(rows, list) else []


class PracticeGenerator:
    """§15.4 coding practice generator/validator foundations."""

    def __init__(
        self,
        *,
        store: Optional[LearningStore] = None,
        consents: Optional[ConsentStore] = None,
        practice: Optional[PracticeService] = None,
        sandbox_runner: Optional[SandboxRunner] = None,
    ):
        self.store = store or LearningStore()
        self.consents = consents or ConsentStore()
        self.practice = practice or PracticeService(store=self.store, consents=self.consents)
        self.sandbox_runner = sandbox_runner or _default_sandbox_runner

    @property
    def uses_packaged_sandbox(self) -> bool:
        """True when grading uses the default ``run_sandboxed_code`` runner."""
        return self.sandbox_runner is _default_sandbox_runner

    def generate(
        self,
        *,
        owner_id: str,
        scope_id: str,
        source: PatternSource,
    ) -> GenerationResult:
        consent = self.consents.get_active(owner_id, scope_id)
        decision = require_consent(consent is not None, action="practice_generate")
        if not decision.allowed:
            raise LearningDenied(decision.reason, code=decision.code)

        unsafe = refuse_unsafe_source(source)
        if not unsafe.allowed:
            return GenerationResult(
                ok=False,
                blocked=True,
                code=unsafe.code,
                item=None,
                fixture=None,
                report=None,
                errors=[unsafe.reason],
                source_kind=source.source_kind,
            )

        base_s = sanitize_pattern_text(source.baseline_source)
        ref_s = sanitize_pattern_text(source.reference_source)
        issue_s = sanitize_pattern_text(source.issue_summary)
        sanitize_blob = {
            "baseline": base_s.as_dict(),
            "reference": ref_s.as_dict(),
            "issue": issue_s.as_dict(),
        }
        if not (base_s.ok and ref_s.ok and issue_s.ok):
            errs = base_s.errors + ref_s.errors + issue_s.errors
            return GenerationResult(
                ok=False,
                blocked=True,
                code="sanitize_failed",
                item=None,
                fixture=None,
                report=None,
                sanitize=sanitize_blob,
                errors=errs or ["sanitize failed"],
                source_kind=source.source_kind,
            )

        new_entry = _novel_entry_name(source.skill_id, source.entry_name)
        baseline_src = novelize_source(
            base_s.text, old_entry=source.entry_name, new_entry=new_entry
        )
        reference_src = novelize_source(
            ref_s.text, old_entry=source.entry_name, new_entry=new_entry
        )

        # Syntax gate — reject unsound generated variants early.
        for label, src in (("baseline", baseline_src), ("reference", reference_src)):
            try:
                ast.parse(src)
            except SyntaxError as exc:
                return GenerationResult(
                    ok=False,
                    blocked=True,
                    code="variant_syntax_error",
                    item=None,
                    fixture=None,
                    report=None,
                    sanitize=sanitize_blob,
                    errors=[f"{label} syntax error: {exc}"],
                    source_kind=source.source_kind,
                )

        prompt = (
            f"{issue_s.text.strip()}\n\n"
            f"Implement `{new_entry}` for skill `{source.skill_id}`.\n"
            "Do not hardcode grader gold tokens. Alternate correct solutions are accepted."
        )
        family = source.item_family or f"practice:{source.skill_id}"
        held_out = source.held_out_family or f"assess:{source.skill_id}:{source.item_version}"
        from ontology.competency import verify_assessment_disjointness

        disjoint = verify_assessment_disjointness(
            practice_families=[family],
            held_out_family=held_out,
        )
        if not disjoint.allowed:
            return GenerationResult(
                ok=False,
                blocked=True,
                code=disjoint.code,
                item=None,
                fixture=None,
                report=None,
                sanitize=sanitize_blob,
                errors=[disjoint.reason],
                source_kind=source.source_kind,
            )

        fixture = ProtectedFixture(
            skill_id=source.skill_id,
            prompt_surface=prompt,
            hidden_cases=source.hidden_cases,
            mutations=source.mutations,
            gold_tokens=source.gold_tokens,
            item_family=family,
            held_out_family=held_out,
            item_version=source.item_version,
        )

        baseline_fn = candidate_fn_from_source(baseline_src, entry=new_entry)
        reference_fn = candidate_fn_from_source(reference_src, entry=new_entry)

        item, report = self.practice.create_from_protected(
            owner_id=owner_id,
            scope_id=scope_id,
            fixture=fixture,
            baseline_fn=baseline_fn,
            reference_fn=reference_fn,
            sanitized=True,
        )
        ok = bool(item.validated and report.ok)
        if ok:
            try:
                from ontology.provenance import record_learning_provenance

                record_learning_provenance(
                    kind="practice",
                    record_id=item.item_id,
                    owner_id=owner_id,
                    scope_id=scope_id,
                    consent_id=consent.consent_id if consent else "",
                    root=self.store.root.parent,
                )
            except Exception:
                pass
        return GenerationResult(
            ok=ok,
            blocked=not ok,
            code="generated" if ok else "validation_failed",
            item=item if ok else None,
            fixture=fixture,
            report=report,
            sanitize=sanitize_blob,
            errors=list(report.errors) + list(item.errors),
            source_kind=source.source_kind,
            entry_name=new_entry,
            reference_source=reference_src,
            baseline_source=baseline_src,
        )

    def grade_in_sandbox(
        self,
        item: PracticeItem,
        *,
        fixture: ProtectedFixture,
        seal_hash: str,
        candidate_source: str,
        entry: str = "solve",
        timeout_sec: float = 15.0,
    ) -> dict[str, Any]:
        """Grade a candidate source string via coding sandbox (injectable runner).

        Learner-facing payload never includes gold / expected. Never mastery_eligible.
        """
        if not item.validated:
            return {
                "ok": False,
                "blocked": True,
                "code": "practice_not_validated",
                "error": "Practice item failed validation; not graded.",
                "mastery_eligible": False,
                "gold_exposed": False,
                "expected_exposed": False,
            }

        from learning.protected_grader import GraderSeal

        seal = GraderSeal(
            grader_hash=seal_hash,
            skill_id=fixture.skill_id,
            item_version=fixture.item_version,
            hidden_count=len(fixture.hidden_cases),
            mutation_count=len(fixture.mutations),
        )
        live = freeze_grader(fixture)
        if live.grader_hash != seal.grader_hash:
            return {
                "ok": False,
                "blocked": True,
                "code": "grader_seal_mismatch",
                "error": "Grader seal mismatch — refuse altered grader",
                "mastery_eligible": False,
                "gold_exposed": False,
                "expected_exposed": False,
            }

        # Gold-token refuse before sandbox (same honesty as protected grader).
        inproc = grade_attempt(
            fixture,
            seal=seal,
            candidate_fn=candidate_fn_from_source(candidate_source, entry=entry),
            candidate_source=candidate_source,
        )
        if inproc.blocked and inproc.code == "hardcoded_gold_refused":
            return {
                "ok": False,
                "blocked": True,
                "code": inproc.code,
                "error": "Candidate embeds gold token(s) — refuse hardcoded gold",
                "mastery_eligible": False,
                "gold_exposed": False,
                "expected_exposed": False,
            }

        cases = list(fixture.hidden_cases) + list(fixture.mutations)
        harness = _sandbox_harness(candidate_source, entry=entry, cases=cases)
        raw = self.sandbox_runner("python", harness, float(timeout_sec))
        if not raw.get("ok"):
            return {
                "ok": False,
                "blocked": True,
                "code": "sandbox_exec_failed",
                "error": str(raw.get("error") or "sandbox failed"),
                "mastery_eligible": False,
                "gold_exposed": False,
                "expected_exposed": False,
            }

        rows = parse_sandbox_results(str(raw.get("stdout") or raw.get("output") or ""))
        by_id = {str(r.get("case_id")): r for r in rows if isinstance(r, dict)}
        passed_n = 0
        total = len(cases)
        errors: list[str] = []
        for case in cases:
            row = by_id.get(case.case_id) or {}
            if not row.get("ok"):
                errors.append(str(row.get("error") or f"{case.case_id}: missing"))
                continue
            if row.get("got") == case.expected:
                passed_n += 1
            else:
                errors.append(f"{case.case_id}: behavioral_mismatch")

        all_pass = total > 0 and passed_n == total
        out = {
            "ok": True,
            "blocked": False,
            "code": "graded_sandbox",
            "kind": "practice_grade_sandbox",
            "item_id": item.item_id,
            "skill_id": item.skill_id,
            "owner_id": item.owner_id,
            "passed": all_pass,
            "cases_passed": passed_n,
            "cases_total": total,
            "grader_hash": seal.grader_hash,
            "errors": errors,
            "mastery_eligible": False,
            "gold_exposed": False,
            "expected_exposed": False,
            "sandbox_run_id": raw.get("run_id") or uuid.uuid4().hex[:12],
        }
        if all_pass:
            self.store.append_practice(out)
        return out


def generate_practice(
    *,
    owner_id: str,
    scope_id: str,
    source: PatternSource,
    store: Optional[LearningStore] = None,
    consents: Optional[ConsentStore] = None,
) -> GenerationResult:
    return PracticeGenerator(store=store, consents=consents).generate(
        owner_id=owner_id, scope_id=scope_id, source=source
    )
