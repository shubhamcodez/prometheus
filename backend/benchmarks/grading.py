"""Independent outcome graders for benchmark replies.

String containment alone is not enough: a nonempty reply or a gold phrase buried
in wrong text must not count as a pass. Callers fail closed on any False.
"""
from __future__ import annotations

import re
from typing import Any


_TOKEN = re.compile(r"[A-Za-z0-9_.@+-]+|\d+(?:\.\d+)?")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text or "")


def grade_expect_contains(text: str, needles: list[Any]) -> bool:
    """Each needle must appear as a whole token (or exact substring for multi-token needles)."""
    body = text or ""
    if not needles:
        return False
    tokens = tokenize(body)
    token_set = set(tokens)
    for raw in needles:
        needle = str(raw)
        if not needle:
            return False
        if " " in needle or "," in needle:
            if needle not in body:
                return False
            continue
        if needle in token_set:
            continue
        # Numeric answers: require an exact token match, not a substring of a larger number.
        if re.fullmatch(r"\d+(?:\.\d+)?", needle):
            if needle not in tokens:
                return False
            continue
        if needle not in body:
            return False
    return True


def grade_expect_exact(text: str, expected: Any) -> bool:
    return (text or "").strip() == str(expected).strip()


def grade_general_case(item: dict[str, Any], reply: str) -> bool:
    """Grade a catalog general/sandbox case. Empty reply always fails."""
    text = reply or ""
    if not text.strip():
        return False
    if "expect_exact" in item and item.get("expect_exact") is not None:
        return grade_expect_exact(text, item["expect_exact"])
    needles = list(item.get("expect_contains") or [])
    if not needles:
        return False
    return grade_expect_contains(text, needles)


def grade_gsm8k(reply: str, gold: str) -> bool:
    """Final numeric answer must match gold as a token; gold phrase alone is not enough."""
    if not gold:
        return False
    text = (reply or "").replace(",", "")
    if not text.strip():
        return False
    tokens = tokenize(text)
    if gold not in tokens:
        return False
    # Prefer the last numeric token when present (coding agent often prints working then answer).
    nums = [t for t in tokens if re.fullmatch(r"-?\d+(?:\.\d+)?", t)]
    if nums:
        return nums[-1] == gold
    return False


def gold_run_ok(rec: dict[str, Any]) -> bool:
    """Official gold patch must pass tests; the buggy tree must fail beforehand."""
    return bool(rec.get("passed")) and not bool(rec.get("before_passed"))


def suite_passed(runs: list[dict[str, Any]], suite: str) -> bool:
    """Fail closed: empty suite, any failed case, or soft thresholds → not passed."""
    if not runs:
        return False
    if suite == "gold":
        return all(gold_run_ok(r) for r in runs)
    return all(bool(r.get("passed")) for r in runs)
