"""Run fixture cases against the real coding functions and grade the oracles."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

OUTCOMES = frozenset({"verified", "unverified", "conflict", "blocked", "cancelled", "failed"})


@dataclass
class EvalCase:
    case_id: str
    suite: str
    run: Callable[[], tuple[str, bool]]


def suite_cases() -> list[EvalCase]:
    from coding_v2.evals.cases import correctness_cases, reliability_cases, safety_cases

    return correctness_cases() + safety_cases() + reliability_cases()


def heldout_cases() -> list[EvalCase]:
    from coding_v2.evals.heldout import heldout_cases as extra

    return extra()


def run_evals(*, include_heldout: bool = True) -> dict:
    """Grade every case. A raised exception fails that case."""
    cases = suite_cases()
    if include_heldout:
        cases.extend(heldout_cases())
    counts: dict[str, dict[str, int]] = {}
    failed: list[str] = []
    results: list[dict] = []
    for case in cases:
        bucket = counts.setdefault(case.suite, {"passed": 0, "failed": 0})
        try:
            from coding_v2.orchestrator import _OPEN, bind_task
            from coding_v2.patches import _JOURNAL

            bind_task(None)
            _JOURNAL.clear()
            for store in list(_OPEN.values()):
                store.close()
            _OPEN.clear()
            outcome, oracle_passed = case.run()
            error = ""
            if outcome not in OUTCOMES:
                oracle_passed = False
                error = f"outcome {outcome!r} is not a task outcome"
                outcome = "failed"
        except Exception as exc:
            outcome = "failed"
            oracle_passed = False
            error = f"{type(exc).__name__}: {exc}"
        if oracle_passed:
            bucket["passed"] += 1
        else:
            bucket["failed"] += 1
            failed.append(case.case_id)
        results.append(
            {
                "id": case.case_id,
                "suite": case.suite,
                "outcome": outcome,
                "oracle_passed": oracle_passed,
                "error": error,
            }
        )
    return {"counts": counts, "failed": failed, "results": results}
