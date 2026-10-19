"""Token estimates and budget clipping for context assembly.

Conservative heuristic (no extra dependency): ASCII ~3 chars/token, non-ASCII
1 char/token. Overestimates vs English so budgets fail closed and do not
silently overflow provider windows.
"""
from __future__ import annotations

_ELLIPSIS = "…"


def estimate_tokens(text: str) -> int:
    t = text or ""
    if not t:
        return 0
    # English prompts and code are ASCII. isascii() is a single C scan and
    # avoids allocating an encoded copy on every budget check.
    if t.isascii():
        return max(1, (len(t) + 2) // 3)
    ascii_n = len(t.encode("ascii", "ignore"))
    non_ascii = len(t) - ascii_n
    return max(1, (ascii_n + 2) // 3 + non_ascii)


def _ascii_clip_room(budget: int, suffix: str) -> int | None:
    """Max kept ASCII characters, or None when the suffix is mixed.

    (n + 2) // 3 <= budget for an all-ASCII string iff n <= 3 * budget.
    An ellipsis adds one non-ASCII token, so the body gets the rest.
    """
    if budget <= 0:
        return 0
    if suffix == _ELLIPSIS:
        if budget == 1:
            return 0
        return 3 * (budget - 1)
    if suffix.isascii():
        return 3 * budget - len(suffix)
    return None


def clip_to_tokens(text: str, budget: int, *, suffix: str = "…") -> str:
    """Keep the start of `text` within `budget` tokens (binary search)."""
    if budget <= 0 or not text:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    if text.isascii():
        room = _ascii_clip_room(budget, suffix)
        if room is not None:
            if room <= 0:
                return suffix if estimate_tokens(suffix) <= budget else ""
            return text[:room] + suffix
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(text[:mid] + suffix) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo] + suffix) if lo else suffix


def clip_tail_to_tokens(text: str, budget: int, *, prefix: str = "…") -> str:
    """Keep the end of `text` within `budget` tokens (binary search)."""
    if budget <= 0 or not text:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    if text.isascii():
        room = _ascii_clip_room(budget, prefix)
        if room is not None:
            if room <= 0:
                return prefix if estimate_tokens(prefix) <= budget else ""
            return prefix + text[-room:]
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(prefix + text[-mid:]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return (prefix + text[-lo:]) if lo else prefix
