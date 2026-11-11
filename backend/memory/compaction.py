"""History compaction under a token budget (MemGPT flush / ACM compact).

Extractive, deterministic, no extra LLM. Older turns become a bounded summary;
the recent tail stays verbatim and is itself trimmed if it exceeds the budget.
"""
from __future__ import annotations

from .thread_context import is_agent_trace, summarize_agent_trace
from .tokens import clip_tail_to_tokens, estimate_tokens, clip_to_tokens

_SUMMARY_PREFIX = "Earlier conversation ("
_CHECKPOINT_PREFIX = "Long-term chat summary ("
_BRIEF_MARK = "TASK STATE (canonical brief"


def _is_prior_summary(message: dict) -> bool:
    role = (message.get("role") or "").strip()
    text = message.get("content") or ""
    return role == "system" and (text.startswith(_SUMMARY_PREFIX) or text.startswith(_CHECKPOINT_PREFIX))


def _is_task_brief(message: dict) -> bool:
    role = (message.get("role") or "").strip()
    text = str(message.get("content") or "")
    return role == "system" and text.startswith(_BRIEF_MARK)


def _split_brief(messages: list[dict], explicit: str) -> tuple[list[dict], str]:
    """Lift a canonical brief out of history so a later compact cannot drop it."""
    brief = (explicit or "").strip()
    kept: list[dict] = []
    embedded = ""
    for message in messages or []:
        if _is_task_brief(message):
            if not embedded:
                embedded = str(message.get("content") or "").strip()
            continue
        kept.append(message)
    return kept, brief or embedded


def _attach_brief(packed: list[dict], brief: str) -> list[dict]:
    text = (brief or "").strip()
    if not text:
        return packed
    msg = {"role": "system", "content": text}
    if packed and str(packed[0].get("content") or "").startswith(_CHECKPOINT_PREFIX):
        return [packed[0], msg, *packed[1:]]
    return [msg, *packed]


def _finish_compact(packed: list[dict], stats: dict, brief: str) -> tuple[list[dict], dict]:
    text = (brief or "").strip()
    if not text:
        return packed, stats
    out = dict(stats)
    out["task_brief"] = True
    out["task_brief_tokens"] = estimate_tokens(text)
    return _attach_brief(packed, text), out


def _prefix_clip(text: str, limit: int = 180) -> str:
    """`limit` characters, or a finished goal sentence and a later last word.

    When ``GOAL:`` is already in the first `limit` characters and that sentence
    runs past `limit`, the clip keeps the opening and the last word inside the
    same `limit`. When that sentence ends at or before `limit` and the message
    runs past `limit`, a last word that is not already in the head stays with
    the whole sentence inside the same `limit`, and the middle is dropped.
    When ``GOAL:`` plus that whole word is longer than `limit`, the clip keeps
    the goal opening and the end of the word inside the same `limit` when the
    opening fits beside that end, and otherwise ``GOAL:`` and that end. A last
    word that already fits beside ``GOAL:`` inside `limit` stays whole. When
    that last word is already in the head, or the message does not extend past
    `limit`, the line stays ``text[:limit]``. When the marker sits past the
    cut, a sentence that fits in `limit` stays ``text[mark:mark + limit]``. A
    longer sentence keeps its opening and its last word. Callers that omit
    `limit` stay on 180 characters.
    """
    head = text[:limit]
    if "GOAL:" not in text:
        return head
    mark = text.find("GOAL:")
    tail = text[mark:]
    sentence = _goal_sentence(tail)
    if "GOAL:" in head:
        rel = tail.find(sentence)
        if rel >= 0 and mark + rel + len(sentence) > limit:
            return _clip_goal_sentence_ends(sentence, limit)
        if rel >= 0:
            kept = _clip_goal_sentence_and_later_word(text, sentence, limit)
            if kept is not None:
                return kept
            last = _last_word(text)
            if last and last not in head.split():
                overlong = _clip_overlong_last_word(
                    _goal_opening_text(sentence), last, limit
                )
                if overlong:
                    return overlong
        return head
    if len(sentence) <= limit:
        return tail[:limit]
    return _clip_goal_sentence_ends(sentence, limit)


def _replace_trailing_fillers(lines: list[str], goals: list[str]) -> None:
    """Replace fillers with distinct omitted goals. The line cap stays put.

    ``goals`` is oldest first. The newest kept goal ends up closest to the end.
    A line that already contains ``GOAL:`` is not replaced. A later goal whose
    ``GOAL:`` text is already contained in a kept line is left omitted. The
    filler may sit anywhere in the kept lines, including ahead of a kept goal.
    The new goals are placed at the end, in encounter order, so a kept goal
    stays ahead of them. Fewer fillers than goals keeps the earlier goals and
    leaves the rest omitted. No filler at all leaves the later goals omitted.
    """
    if not lines or not goals:
        return
    pending: list[str] = []
    for goal in goals:
        mark = goal.find("GOAL:")
        if mark < 0:
            continue
        text = goal[mark:]
        if any(text in line for line in lines):
            continue
        pending.append(goal)
    if not pending:
        return
    filler_at = [index for index, line in enumerate(lines) if "GOAL:" not in line]
    take = min(len(pending), len(filler_at))
    if not take:
        return
    drop = set(filler_at[-take:])
    kept = [line for index, line in enumerate(lines) if index not in drop]
    lines[:] = [*kept, *pending[:take]]


def dialogue_prefix_summary(messages: list[dict], *, keep_recent: int = 12, max_lines: int = 40) -> tuple[int, str]:
    """Extractive summary of the dialogue prefix. Returns (covered user/assistant count, text).

    At most `max_lines` content lines are kept. A later omitted row whose
    ``GOAL:`` text is not already contained in a kept line replaces one
    filler anywhere in those lines. The new goals are placed at the end.
    A kept line that contains ``GOAL:`` is not removed. The newest of those
    goals stays closest to the end. The omitted count still covers every
    older row that is not one of those content lines.
    """
    dialogue = [m for m in messages or [] if (m.get("role") or "") in ("user", "assistant")]
    if len(dialogue) <= keep_recent + 8:
        return 0, ""
    older = dialogue[:-keep_recent]
    lines = []
    for message in older[:max_lines]:
        role = message.get("role") or "user"
        text = (message.get("content") or "").replace("\n", " ").strip()
        if not text:
            continue
        lines.append(f"- {role}: {_prefix_clip(text)}")
    extra = len(older) - max_lines
    if extra > 0 and lines:
        goals: list[str] = []
        seen: set[str] = set()
        for message in older[max_lines:]:
            role = message.get("role") or "user"
            text = (message.get("content") or "").replace("\n", " ").strip()
            if not text or "GOAL:" not in text:
                continue
            body = _prefix_clip(text)
            if "GOAL:" not in body or body in seen:
                continue
            seen.add(body)
            goals.append(f"- {role}: {body}")
        _replace_trailing_fillers(lines, goals)
    if extra > 0:
        lines.append(f"- … {extra} older lines omitted")
    if not lines:
        return 0, ""
    return len(older), "\n".join(lines)


def _newest_opening_clip(body: str, budget: int, tail: str) -> str | None:
    """Assertion and Decision lines when ``tail`` dropped them.

    The assertion line is first. The Decision line is added only when that
    whole line still fits in ``budget``. Filler after those lines is omitted.
    None means the tail already kept every such line.
    """
    if budget <= 0 or not body:
        return None
    assertion = ""
    decision = ""
    for line in body.splitlines():
        if not assertion and "AssertionError:" in line:
            assertion = line
        elif not decision and line.lstrip().startswith("Decision:"):
            decision = line
        if assertion and decision:
            break
    dropped_assertion = bool(assertion) and "AssertionError:" not in tail
    dropped_decision = bool(decision) and decision not in tail
    if not dropped_assertion and not dropped_decision:
        return None
    chosen: list[str] = []
    if assertion:
        chosen.append(assertion)
    if decision and decision not in chosen:
        chosen.append(decision)
    kept: list[str] = []
    for line in chosen:
        candidate = "\n".join([*kept, line])
        if estimate_tokens(candidate) <= budget:
            kept.append(line)
            continue
        if not kept:
            return clip_to_tokens(line, budget)
        break
    return "\n".join(kept) if kept else None


def _newest_goal_line(body: str, budget: int, tail: str) -> str | None:
    """A whole ``GOAL:`` line the tail dropped, when that line fits.

    None means the tail already contains the line, the line does not fit
    in ``budget``, or the tail already holds an AssertionError or Decision
    line. Those lines stay. Filler after the goal is not part of the
    result. The budget is not raised.
    """
    if budget <= 0 or not body or not tail:
        return None
    if "AssertionError:" in tail or "Decision:" in tail:
        return None
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped.startswith("GOAL:"):
            continue
        if stripped in tail:
            return None
        if estimate_tokens(stripped) <= budget:
            return stripped
        return None
    return None


def _newest_goal_after_opening(body: str, budget: int, opening: str) -> str | None:
    """A whole ``GOAL:`` line that fits after ``opening`` in the same budget.

    The opening already restored a dropped AssertionError or Decision line.
    None means that goal line is already in the opening, or the line plus
    the opening does not fit. Filler after the goal is not included. The
    opening lines stay as they are. The budget is not raised.
    """
    if budget <= 0 or not body or not opening:
        return None
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped.startswith("GOAL:"):
            continue
        if stripped in opening:
            return None
        candidate = f"{opening}\n{stripped}"
        if estimate_tokens(candidate) <= budget:
            return stripped
        return None
    return None


def _newest_later_goals(body: str, budget: int, kept: str) -> str | None:
    """Later distinct ``GOAL:`` lines that still fit after ``kept``.

    ``kept`` already holds the opening and the first goal line. A duplicate
    of a goal already kept stays out. A later whole line is kept when it
    still fits in ``budget``. Order stays chronological. None means no later
    line fits. Filler after the goals is not included. The budget is not
    raised.
    """
    if budget <= 0 or not body or not kept:
        return None
    seen = {line.strip() for line in kept.splitlines() if line.strip()}
    extra: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped.startswith("GOAL:"):
            continue
        if stripped in seen:
            continue
        candidate = "\n".join([kept, *extra, stripped])
        if estimate_tokens(candidate) <= budget:
            extra.append(stripped)
            seen.add(stripped)
            continue
        break
    return "\n".join(extra) if extra else None


def _goal_sentence(tail: str) -> str:
    """``GOAL:`` through the end of that sentence, or the whole tail if it has none."""
    end = len(tail)
    for index, ch in enumerate(tail):
        if index and ch in ".!?":
            end = index + 1
            break
    sentence = tail[:end].strip()
    return sentence or tail


def _summary_line_tokens(role: str, body: str) -> int:
    return estimate_tokens(f"- {role}: {body}")


def _fitting_goal_prefix(role: str, body: str, room: int) -> str:
    """Longest prefix of ``body`` that fits in ``room`` and still shows ``GOAL:``."""
    if room <= 0 or "GOAL:" not in body:
        return ""
    prefix = f"- {role}: "
    lo, hi = 0, len(body)
    best = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if estimate_tokens(prefix + body[:mid]) <= room:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    chunk = body[:best].rstrip()
    if "GOAL:" not in chunk or estimate_tokens(prefix + chunk) > room:
        return ""
    return chunk


def _clip_goal_sentence_ends(sentence: str, limit: int = 180) -> str:
    """Opening and end of a long goal sentence, inside ``limit`` characters.

    The middle is dropped. A sentence that already fits is returned whole.
    This cut is not fitted to a summary token room.
    """
    if len(sentence) <= limit:
        return sentence
    core = sentence.rstrip()
    if len(core) <= limit:
        return core
    space = core.rfind(" ")
    if space > 0:
        last = core[space + 1 :]
        opening = limit - len(last) - 1
        if opening > 0:
            head = core[:opening].rstrip()
            if head:
                body = f"{head} {last}"
                if len(body) <= limit and body.endswith(last) and len(body) < len(sentence):
                    return body
    tail_len = min(len(core) // 2, limit // 2)
    head_len = limit - tail_len
    return core[:head_len] + core[-tail_len:]


def _clip_overlong_last_word(opening: str, last: str, limit: int = 180) -> str | None:
    """Opening or ``GOAL:`` plus a suffix of a last word that does not fit.

    None when the opening plus the whole word, or ``GOAL:`` plus the whole
    word, already fits in ``limit``. A word of eight characters or fewer is
    not cut. The opening stays when it fits beside the last eight characters
    of ``last``. Otherwise the clip starts with ``GOAL:``. The suffix is the
    longest tail of ``last`` that fits beside that prefix, so the clip ends
    with the word and stays within ``limit``.
    """
    if limit <= 0 or not last or not opening.startswith("GOAL:"):
        return None
    if len(last) < 9:
        return None
    if len(f"{opening} {last}") <= limit or len(f"GOAL: {last}") <= limit:
        return None
    end = last[-8:]
    prefix = opening if len(f"{opening} {end}") <= limit else "GOAL:"
    room = limit - len(prefix) - 1
    if room < len(end):
        return None
    suffix = last[-room:]
    clip = f"{prefix} {suffix}"
    if (
        len(clip) <= limit
        and clip.startswith("GOAL:")
        and clip.endswith(end)
        and len(suffix) < len(last)
    ):
        return clip
    return None


def _older_summary_line(role: str, text: str, *, room: int) -> str:
    """One older-turn summary line.

    A line whose goal sentence ends inside the first 180 characters keeps
    that cut when the message stops there, or when a later last word is
    already in that cut. When the sentence ends inside that cut and the
    message continues past it, the body keeps the goal opening and a last
    word that is not already in the cut, inside the same 180 characters,
    when that clip fits in ``room``. Middle words that do not fit beside
    them are dropped. When that clip does not fit, the longest shorter
    limit whose clip fits in ``room``, starts with the goal opening, and
    ends with that last word is kept. When no such shorter clip fits, the line is the goal opening plus
    that last word when the pair fits in 180 characters, otherwise
    ``GOAL:`` plus that last word. When neither of those pairs fits in
    180 characters, the line keeps the goal opening plus the longest
    suffix of that last word that still fits in 180 characters when the
    opening fits beside the last eight characters of the word. Otherwise
    it keeps ``GOAL:`` plus that suffix. The clip starts with ``GOAL:``
    and ends with the last word. The 180-character head is not used for
    that word. When that 180-character suffix fits in ``room``, it is
    returned unchanged. When it does not, the longest shorter limit whose
    clip fits in ``room``, starts with the goal opening, and ends with
    the end of that last word is kept. When even the opening plus that
    end does not fit in ``room``, the line is the goal opening plus that
    end when the pair fits in 180 characters. Otherwise it is ``GOAL:``
    plus that end when that pair fits in 180 characters. The
    180-character suffix is kept only when neither pair fits in 180
    characters. When the later-word clip is not available because the last word is already in
    the head, the line stays ``text[:180]``. When ``GOAL:`` is
    inside that cut and the sentence runs past it, the body starts at
    ``GOAL:``. A sentence shorter than 180 characters is kept whole. A
    longer one keeps the opening and the end of that sentence inside the
    same 180 characters when that clip fits in ``room``. When it does not,
    the longest shorter limit whose opening-and-end clip fits in ``room``,
    starts with ``GOAL:``, and ends with the sentence's last word is kept.
    When no such limit fits, that 180-character clip is kept. When the
    marker sits past the cut, the line starts at ``GOAL:``. A sentence
    longer than 180 characters keeps the opening and the end of that
    sentence inside the same 180 characters when that clip fits in
    ``room``. When it does not, the longest shorter limit whose
    opening-and-end clip fits in ``room``, starts with ``GOAL:``, and
    ends with the sentence's last word is kept. A sentence of 180
    characters or fewer, and a longer sentence that cannot keep that
    last word inside ``room``, keeps a 180-character slice of that tail
    when the slice fits in ``room``; otherwise the goal sentence is kept
    so the summary does not drop the line.
    """
    ordinary = text[:180]
    if "GOAL:" not in text or "GOAL:" in ordinary:
        mark = ordinary.find("GOAL:")
        if mark >= 0:
            tail = text[mark:]
            sentence = _goal_sentence(tail)
            rel = tail.find(sentence)
            if rel >= 0 and mark + rel + len(sentence) > 180:
                if len(sentence) < 180:
                    return f"- {role}: {sentence}"
                clipped = _clip_goal_sentence_ends(sentence, 180)
                if room > 0 and _summary_line_tokens(role, clipped) <= room:
                    return f"- {role}: {clipped}"
                if room > 0:
                    core = sentence.rstrip()
                    space = core.rfind(" ")
                    last_word = core[space + 1 :] if space > 0 else ""
                    if last_word:
                        for limit in range(179, 0, -1):
                            shorter = _clip_goal_sentence_ends(sentence, limit)
                            if (
                                shorter.startswith("GOAL:")
                                and shorter.endswith(last_word)
                                and _summary_line_tokens(role, shorter) <= room
                            ):
                                return f"- {role}: {shorter}"
                return f"- {role}: {clipped}"
            if rel >= 0 and len(text) > mark + rel + len(sentence):
                kept = _clip_goal_sentence_and_later_word(text, sentence, 180)
                if kept is not None:
                    if room > 0 and _summary_line_tokens(role, kept) <= room:
                        return f"- {role}: {kept}"
                    last = _last_word(text)
                    opening = _goal_opening_text(sentence)
                    if last and opening.startswith("GOAL:"):
                        if room > 0:
                            for limit in range(min(179, len(kept) - 1), 0, -1):
                                shorter = _clip_goal_sentence_and_later_word(
                                    text, sentence, limit
                                )
                                if (
                                    shorter
                                    and shorter.startswith(opening)
                                    and shorter.endswith(last)
                                    and len(shorter) < len(kept)
                                    and _summary_line_tokens(role, shorter) <= room
                                ):
                                    return f"- {role}: {shorter}"
                        opened = f"{opening} {last}"
                        if (
                            opened.startswith(opening)
                            and opened.endswith(last)
                            and opened.startswith("GOAL:")
                            and len(opened) <= 180
                            and len(opened) <= len(kept)
                        ):
                            return f"- {role}: {opened}"
                        bare = f"GOAL: {last}"
                        if (
                            bare.startswith("GOAL:")
                            and bare.endswith(last)
                            and len(bare) <= 180
                            and len(bare) < len(kept)
                        ):
                            return f"- {role}: {bare}"
                    return f"- {role}: {kept}"
                opening = _goal_opening_text(sentence)
                last = _last_word(text)
                overlong = _clip_overlong_last_word(opening, last, 180)
                if overlong:
                    if room > 0 and _summary_line_tokens(role, overlong) <= room:
                        return f"- {role}: {overlong}"
                    end = last[-8:] if len(last) >= 8 else ""
                    if room > 0 and opening.startswith("GOAL:") and end:
                        for limit in range(min(179, len(overlong) - 1), 0, -1):
                            shorter = _clip_overlong_last_word(opening, last, limit)
                            if (
                                shorter
                                and shorter.startswith(opening)
                                and shorter.endswith(end)
                                and len(shorter) < len(overlong)
                                and _summary_line_tokens(role, shorter) <= room
                            ):
                                return f"- {role}: {shorter}"
                    if opening.startswith("GOAL:") and end:
                        opened = f"{opening} {end}"
                        if (
                            opened.startswith(opening)
                            and opened.endswith(end)
                            and opened.startswith("GOAL:")
                            and len(opened) <= 180
                            and len(opened) < len(overlong)
                        ):
                            return f"- {role}: {opened}"
                        bare = f"GOAL: {end}"
                        if (
                            bare.startswith("GOAL:")
                            and bare.endswith(end)
                            and len(bare) <= 180
                            and len(bare) < len(overlong)
                        ):
                            return f"- {role}: {bare}"
                    return f"- {role}: {overlong}"
        return f"- {role}: {ordinary}"
    tail = text[text.find("GOAL:") :]
    sentence = _goal_sentence(tail)
    if len(sentence) > 180:
        clipped = _clip_goal_sentence_ends(sentence, 180)
        if room > 0 and _summary_line_tokens(role, clipped) <= room:
            return f"- {role}: {clipped}"
        if room > 0:
            core = sentence.rstrip()
            space = core.rfind(" ")
            last_word = core[space + 1 :] if space > 0 else ""
            if last_word:
                for limit in range(179, 0, -1):
                    shorter = _clip_goal_sentence_ends(sentence, limit)
                    if (
                        shorter.startswith("GOAL:")
                        and shorter.endswith(last_word)
                        and _summary_line_tokens(role, shorter) <= room
                    ):
                        return f"- {role}: {shorter}"
    wide = tail[:180]
    if room > 0 and _summary_line_tokens(role, wide) <= room:
        return f"- {role}: {wide}"
    if room > 0 and _summary_line_tokens(role, sentence) <= room:
        return f"- {role}: {sentence}"
    fitted = _fitting_goal_prefix(role, sentence, room)
    if fitted:
        return f"- {role}: {fitted}"
    return f"- {role}: {sentence}"


def _last_word(text: str) -> str:
    core = (text or "").rstrip()
    space = core.rfind(" ")
    if space <= 0:
        return ""
    return core[space + 1 :]


def _clip_goal_sentence_and_later_word(text: str, sentence: str, limit: int) -> str | None:
    """Goal opening plus a last word that is not already in the head.

    The sentence stays whole, including its closing mark, when that sentence
    and the last word both fit in ``limit``. Middle words that do not fit
    beside them are dropped. When the sentence and the last word cannot both
    fit, the clip still starts with ``GOAL:`` and ends with the last word
    inside ``limit``, dropping middle words. That clip may be shorter than
    the sentence. None means ``text[:limit]`` still applies: the message does
    not extend past ``limit``, that last word is already in the head, or even
    ``GOAL:`` plus the last word cannot fit in ``limit``.
    """
    if limit <= 0 or not sentence:
        return None
    core = text.rstrip()
    if len(core) <= limit:
        return None
    last = _last_word(core)
    if not last or last in text[:limit].split():
        return None
    clipped = _clip_goal_sentence_ends(core, limit)
    if (
        sentence in clipped
        and clipped.endswith(last)
        and len(clipped) <= limit
        and len(clipped) < len(core)
    ):
        return clipped
    direct = f"{sentence} {last}"
    if len(direct) <= limit and direct.startswith(sentence) and direct.endswith(last):
        return direct
    bare = f"GOAL: {last}"
    if len(bare) > limit or "GOAL:" not in core:
        return None
    opened = _clip_goal_sentence_ends(core[core.find("GOAL:") :], limit)
    opening = _goal_opening_text(sentence)
    opening_fits = bool(opening) and len(f"{opening} {last}") <= limit
    if (
        opened.startswith("GOAL:")
        and opened.endswith(last)
        and len(opened) <= limit
        and len(opened) < len(core)
        and (not opening_fits or opening in opened)
    ):
        return opened
    if opening_fits and opening.startswith("GOAL:"):
        kept = f"{opening} {last}"
        if kept.endswith(last) and len(kept) < len(core):
            return kept
    if bare.startswith("GOAL:") and bare.endswith(last) and len(bare) < len(core):
        return bare
    return None


def _goal_opening_text(sentence: str) -> str:
    """Words an end-keeping clip still has to show, apart from the final word.

    A trailing run of one repeated word is the middle padding that clip may
    drop. The distinct opening in front of that run stays.
    """
    words = (sentence or "").rstrip().split(" ")
    if len(words) < 2:
        return (sentence or "").strip()
    body = words[:-1]
    if len(body) >= 2 and body[-1] == body[-2]:
        pad = body[-1]
        while body and body[-1] == pad:
            body.pop()
    return " ".join(body)


def _last_word_tail_clip(last: str, room: int, role: str) -> str | None:
    """``GOAL:`` plus a suffix of ``last`` when the whole word does not fit.

    A last word of eight characters or fewer is not cut. A proper suffix of
    that word is shorter than eight characters, and returning it would
    replace the word. A longer word keeps the longest tail of at least
    eight characters that fits in ``room``. A shorter stub is not a tail:
    the caller keeps walking until this tail fits. None when ``GOAL:``
    itself does not fit.
    """
    if room <= 0 or len(last) < 9:
        return None
    if _summary_line_tokens(role, "GOAL:") > room:
        return None
    for size in range(len(last) - 1, 7, -1):
        clip = f"GOAL: {last[-size:]}"
        if _summary_line_tokens(role, clip) <= room:
            return clip
    return None


def _longest_opening_end_clip(sentence: str, room: int, role: str) -> str | None:
    """Longest opening-and-end clip that fits in ``room``.

    The clip starts with ``GOAL:`` and ends with the sentence's last word.
    One that still holds the goal opening wins. When no clip that fits can
    hold that opening, the longest clip that still starts and ends that way
    is returned. When no clip that ends with the whole last word fits, the
    longest clip that starts with ``GOAL:`` and ends with a tail of at
    least eight characters of that word is returned.
    """
    if room <= 0 or "GOAL:" not in (sentence or ""):
        return None
    last = _last_word(sentence)
    if not last:
        return None
    opening = _goal_opening_text(sentence)
    fallback: str | None = None
    for limit in range(len(sentence), 0, -1):
        clipped = sentence if len(sentence) <= limit else _clip_goal_sentence_ends(sentence, limit)
        if not clipped.startswith("GOAL:") or not clipped.endswith(last):
            continue
        if _summary_line_tokens(role, clipped) > room:
            continue
        if not opening or opening in clipped:
            return clipped
        if fallback is None:
            fallback = clipped
    if fallback is not None:
        return fallback
    return _last_word_tail_clip(last, room, role)


def _shorten_end_clip_for_later_goal(
    role: str,
    body: str,
    *,
    used: int,
    summary_budget: int,
    later_sentence: str,
    later_role: str,
) -> tuple[str, int, str] | None:
    """Shorten ``body`` until a later goal last word fits beside it.

    The longest shorter clip that still starts with ``GOAL:`` and ends with
    ``body``'s last word is kept when the later clip still holds its goal
    opening. A stub that fits beside a longer body does not hide that
    opening: the walk continues while a shorter body might leave the
    opening room. When the opening fits beside none of them, that same
    longest body whose room holds a ``GOAL:`` clip ending with the later
    last word is kept. When the whole last word fits in none of those
    rooms, the longest body whose room holds a ``GOAL:`` clip ending with
    a tail of that word is kept. None means even that tail does not fit
    beside the shortest such body, so the caller keeps ``body`` unchanged.
    When ``body`` is the goal opening plus one last word longer than that
    opening, and no clip that keeps that whole word leaves the later
    opening room, that word is shortened instead. The longest shorter clip that
    still starts with the goal opening and ends with the last eight
    characters of the word is kept when the later clip still holds its
    goal opening and its last word. A clip that only starts with ``GOAL:``
    is used when no opening clip leaves that room. None means even the
    shortest clip that ends with those eight characters leaves the later
    opening no room, so the caller keeps ``body`` unchanged.
    """
    last = _last_word(body)
    if not last or not body.endswith(last):
        return None
    opening = _goal_opening_text(later_sentence)
    later_last = _last_word(later_sentence)
    body_opening = _goal_opening_text(body)
    overlong_suffix = bool(
        len(last) >= 9
        and body_opening.startswith("GOAL:")
        and len(last) > len(body_opening)
        and body == f"{body_opening} {last}"
    )
    end = last[-8:] if len(last) >= 8 else ""
    fallback: tuple[str, int, str] | None = None
    tail_fallback: tuple[str, int, str] | None = None
    for limit in range(len(body) - 1, 0, -1):
        options: list[str] = []
        shorter = _clip_goal_sentence_ends(body, limit)
        if (
            shorter.startswith("GOAL:")
            and shorter.endswith(last)
            and len(shorter) < len(body)
        ):
            options.append(shorter)
        if overlong_suffix and end:
            over = _clip_overlong_last_word(body_opening, last, limit)
            if (
                over
                and over.startswith("GOAL:")
                and over.endswith(end)
                and len(over) < len(body)
                and over not in options
            ):
                options.append(over)
        for shorter in options:
            shorter_cost = _summary_line_tokens(role, shorter)
            if used + shorter_cost > summary_budget:
                continue
            remain = summary_budget - used - shorter_cost
            later_clip = _longest_opening_end_clip(later_sentence, remain, later_role)
            if later_clip is None:
                continue
            later_cost = _summary_line_tokens(later_role, later_clip)
            if used + shorter_cost + later_cost > summary_budget:
                continue
            chosen = (
                f"- {role}: {shorter}",
                shorter_cost,
                f"- {later_role}: {later_clip}",
            )
            if later_last and later_clip.endswith(later_last):
                if not opening or opening in later_clip:
                    return chosen
                if overlong_suffix:
                    continue
                if fallback is None:
                    fallback = chosen
                continue
            if overlong_suffix:
                continue
            if tail_fallback is None:
                tail_fallback = chosen
    if overlong_suffix:
        return None
    return fallback if fallback is not None else tail_fallback


def _drop_covered(messages: list[dict], local_cover: int) -> list[dict]:
    """Drop the first `local_cover` user/assistant turns, and tool rows that sit in that prefix."""
    if local_cover <= 0:
        return list(messages or [])
    kept = []
    seen = 0
    for message in messages or []:
        role = message.get("role") or ""
        if role in ("user", "assistant"):
            if seen < local_cover:
                seen += 1
                continue
            seen += 1
            kept.append(message)
        elif seen < local_cover:
            continue
        else:
            kept.append(message)
    return kept


def compact_history(
    messages: list[dict],
    *,
    token_budget: int = 6000,
    keep_recent: int = 12,
    checkpoint: dict | None = None,
    prefix_offset: int = 0,
    query: str = "",
    task_brief: str = "",
) -> tuple[list[dict], dict]:
    """
    Return (messages_for_model, stats).
    Prior compaction summaries are dropped so they are not treated as policy.
    A canonical task brief is kept whole: it is not summarized and not tail-clipped.
    If the recent tail alone exceeds the budget, oldest recent turns are dropped
    and remaining contents are tail-clipped. The latest tool result stays in
    that tail. When the budget is already spent, that latest message is still
    kept inside a 40-token clip, and the middle turns are not. If that newest
    clip's tail would drop an AssertionError line or a Decision line, the clip
    keeps those lines from the start, inside the same token room, and leaves
    out the filler after them. When a whole ``GOAL:`` line fits after those
    lines in the same room, the clip keeps that line too. A ``GOAL:`` line
    that does not fit beside them stays out. The opening lines are not
    dropped. When that tail drops no AssertionError line
    and no Decision line, and it drops a whole ``GOAL:`` line that fits in
    the same room, the clip keeps that line and leaves the filler out. A
    ``GOAL:`` line that does not fit stays out. A tail that already holds
    an AssertionError or Decision line is left as it is. The 40-token floor
    is not raised. An older line that hides ``GOAL:`` past its
    first 180 characters is summarized from that marker. A sentence longer
    than 180 characters keeps the opening and the end of that sentence
    inside the same 180 characters when that clip fits in the summary room.
    When that clip does not fit, the longest shorter limit that still keeps
    the opening and the last word and fits in the summary room is kept.
    A sentence of 180 characters or fewer, and a longer sentence that
    cannot keep that last word inside the room, keeps the 180-character
    tail slice only when it fits in the summary room; otherwise the goal
    sentence is kept so that line is not dropped. When an earlier
    end-keeping clip of at least 180 characters fits and a later goal
    sentence's last word does not fit in the room it leaves, that clip is
    shortened only until an opening-and-end clip of the later sentence fits
    beside it. The earlier body still ends with its own last word. When the
    whole later last word fits beside none of those shorter bodies, the
    longest body that leaves room for a clip starting with ``GOAL:`` and
    ending with a tail of at least eight characters of that word is kept.
    If ``GOAL:`` itself does not fit beside the shortest such body, the
    earlier line stays as it was. When that earlier body is the goal
    opening plus one last word longer than the opening, and no clip that
    keeps that whole word leaves the later opening room, the word itself
    is shortened. The longest shorter clip that still starts with the
    goal opening and ends with the last eight characters of that word is
    kept when the later clip still holds its goal opening and its last
    word. When no such clip leaves that opening room, the earlier body
    stays as it was. A later line that already
    fits does not shrink the earlier one. When ``GOAL:`` is already
    inside those 180 characters and
    the goal sentence runs past that cut, the body starts at ``GOAL:``
    instead of the filler. A sentence shorter than 180 characters is that
    body. A longer sentence keeps the opening and the end of that sentence
    inside the same 180 characters when that clip fits in the summary room.
    When it does not, the longest shorter limit that still keeps the
    opening and the last word and fits in the summary room is kept. When
    no such limit fits, that 180-character clip is kept.

    `checkpoint` is the durable summary of a prefix of the full chat (MemGPT
    recall storage stays verbatim on disk; this is only the prompt stand-in).
    `prefix_offset` is how many user/assistant turns were sliced off before
    `messages` (the caller passed a tail). Those turns are not in `messages`,
    so the checkpoint text is still prepended.

    When ``query`` is set, older-turn summary lines are ranked by query overlap
    and salience (codes/rates) instead of first-come truncation.
    """
    messages, brief = _split_brief(list(messages or []), task_brief)
    if brief:
        token_budget = max(40, int(token_budget) - estimate_tokens(brief) - 8)
    lead = None
    if isinstance(checkpoint, dict) and str(checkpoint.get("text") or "").strip():
        through = int(checkpoint.get("through_count") or 0)
        if through > 0:
            offset = max(0, int(prefix_offset or 0))
            local_cover = max(0, through - offset)
            messages = _drop_covered(messages, local_cover)
            lead_body = clip_to_tokens(str(checkpoint.get("text") or "").strip(), max(80, token_budget // 4))
            lead = {
                "role": "system",
                "content": f"{_CHECKPOINT_PREFIX}{through} earlier messages):\n{lead_body}",
            }
            token_budget = max(200, token_budget - estimate_tokens(lead["content"]) - 8)
    indexed = list(messages or [])
    latest_tool = -1
    for index, message in enumerate(indexed):
        if (message.get("role") or "") != "tool":
            continue
        if str(message.get("content") or "").strip():
            latest_tool = index
    rows = []
    costs: list[int] = []
    for index, m in enumerate(indexed):
        role = m.get("role") or ""
        if role == "tool":
            if index != latest_tool:
                continue
        elif role not in ("user", "assistant") or _is_prior_summary(m):
            continue
        body = str(m.get("content") or "")
        if (m.get("role") or "") == "assistant" and is_agent_trace(body):
            body = summarize_agent_trace(body)
        rows.append({**m, "content": body})
        costs.append(estimate_tokens(body))
    stats = {
        "original_messages": len(rows),
        "original_tokens": sum(costs),
        "compacted": False,
    }
    if lead is not None:
        stats["checkpoint"] = True
    if not rows or stats["original_tokens"] <= token_budget:
        packed = [lead] + rows if lead is not None else rows
        return _finish_compact(packed, stats, brief)

    recent = rows[-keep_recent:] if len(rows) > keep_recent else list(rows)
    recent_costs = costs[-keep_recent:] if len(costs) > keep_recent else list(costs)
    older = rows[:-keep_recent] if len(rows) > keep_recent else []

    def _recent_tokens(items_costs: list[int]) -> int:
        return sum(items_costs)

    while len(recent) > 2 and _recent_tokens(recent_costs) > token_budget:
        older.append(recent.pop(0))
        recent_costs.pop(0)

    clipped: list[dict] = []
    clipped_costs: list[int] = []
    remain = token_budget
    for m in reversed(recent):
        body = str(m.get("content") or "")
        cost = estimate_tokens(body)
        if cost > remain:
            budget = max(40, remain)
            if is_agent_trace(body) or body.startswith("Desktop task"):
                head = clip_to_tokens(body, max(40, budget // 3))
                tail = clip_tail_to_tokens(body, max(40, budget - estimate_tokens(head)))
                body = head if not tail or tail in head else f"{head}\n{tail}"
            else:
                tail = clip_tail_to_tokens(body, budget)
                if not clipped:
                    opening = _newest_opening_clip(body, budget, tail)
                    if opening:
                        goal_line = _newest_goal_after_opening(body, budget, opening)
                        tail = f"{opening}\n{goal_line}" if goal_line else opening
                        if goal_line:
                            later = _newest_later_goals(body, budget, tail)
                            if later:
                                tail = f"{tail}\n{later}"
                    else:
                        goal_line = _newest_goal_line(body, budget, tail)
                        if goal_line:
                            tail = goal_line
                body = tail
            cost = estimate_tokens(body)
        # A spent budget still keeps this latest message. Later (older) turns do not.
        if remain <= 0 and clipped:
            break
        clipped.append({**m, "content": body})
        clipped_costs.append(cost)
        remain -= cost
    recent = list(reversed(clipped))
    recent_tokens = sum(clipped_costs)
    summary_budget = max(80, token_budget - recent_tokens - 40)

    header = f"{_SUMMARY_PREFIX}{len(older)} messages, compacted):"
    candidates: list[str] = []
    spent = estimate_tokens(header)
    for m in older:
        role = m.get("role") or "user"
        text = (m.get("content") or "").replace("\n", " ").strip()
        if not text:
            continue
        line = _older_summary_line(role, text, room=summary_budget - spent)
        candidates.append(line)
        cost = estimate_tokens(line)
        if spent + cost <= summary_budget:
            spent += cost
    if (query or "").strip() and candidates:
        from memory.query_pack import salience_lines

        # Char budget ~ 4 chars/token heuristic for the summary body.
        kept = salience_lines(
            candidates,
            query=query,
            max_lines=min(40, len(candidates)),
            max_chars=max(200, summary_budget * 4),
        )
        # A GOAL: candidate missing from the kept lines replaces one filler.
        # The line cap stays 40. A kept line that already contains that
        # same GOAL: text stays in place.
        goals: list[str] = []
        seen_goals: set[str] = set()
        for line in candidates:
            mark = line.find("GOAL:")
            if mark < 0:
                continue
            goal_text = line[mark:]
            if goal_text in seen_goals or any(goal_text in kept_line for kept_line in kept):
                continue
            seen_goals.add(goal_text)
            goals.append(line)
        _replace_trailing_fillers(kept, goals)
        omitted = max(0, len(candidates) - len(kept))
        lines = [header] + kept
    else:
        lines = [header]
        used = estimate_tokens(header)
        omitted = 0
        # Earliest GOAL: line that fits in the header plus that line. Earlier
        # non-goal lines that would leave it no room are dropped. An earlier
        # GOAL: line is not dropped. Other lines stay only when they fit
        # beside it. A GOAL: line that does not fit in the room left after
        # lines already kept is kept as its sentence when that sentence fits.
        # When that sentence does not fit, the longest prefix of the body
        # that fits in that same room and still contains GOAL: is kept. The
        # role prefix is counted inside the room. An empty prefix, or one
        # that loses GOAL:, omits the line. A line with no GOAL: is not
        # shortened and is not given that prefix. A GOAL: line that fits at
        # full width is kept as its sentence when a later GOAL: sentence
        # would not fit beside that full line and would fit beside this
        # sentence. A later sentence that already fits beside the full line
        # does not shrink this line. When that later sentence fits beside
        # neither, this line is still kept as its sentence when a prefix of
        # the later line fits beside this sentence and does not fit beside
        # the full line. If that prefix does not fit beside the sentence
        # either, this goal stays at full width. When the line is already
        # that sentence and the body is an end-keeping clip of at least 180
        # characters, a later goal whose last word does not fit in the room
        # this clip leaves shortens the clip with _clip_goal_sentence_ends
        # only until an opening-and-end clip of the later sentence fits in
        # the same budget. When that opening fits beside none of the shorter
        # bodies, the longest body that leaves room for a clip starting with
        # GOAL: and ending with the later last word is kept. When the whole
        # later last word fits beside none of them, the longest body that
        # leaves room for a clip starting with GOAL: and ending with a tail
        # of at least eight characters of that word is kept. The earlier
        # body still starts with GOAL: and still ends with its last word. A
        # later line that already fits does not shorten this one. If GOAL:
        # itself does not fit beside the shortest such body, this line
        # stays as it was. When the earlier body is the goal opening plus
        # one last word longer than that opening, and no clip that keeps
        # that whole word leaves the later opening room, the word is shortened.
        # The longest shorter clip that still starts with the goal opening
        # and ends with the last eight characters of that word is kept when
        # the later clip still holds its goal opening and its last word.
        # When no such clip leaves that opening room, this line stays as it
        # was. The sentence is the role
        # prefix plus the goal sentence. Filler between that prefix and
        # GOAL: is not part of the sentence. When GOAL: already starts
        # immediately after the role prefix, the sentence stays that prefix
        # plus the goal sentence. Order stays chronological.

        def _as_goal_sentence(summary_line: str) -> str | None:
            mark = summary_line.find("GOAL:")
            if mark < 0:
                return None
            tail = _goal_sentence(summary_line[mark:])
            head, sep, _body = summary_line.partition(": ")
            if sep and head.startswith("- ") and mark > len(head) + len(sep):
                return f"{head}{sep}{tail}"
            return f"{summary_line[:mark]}{tail}"

        reserved_at = None
        for index, line in enumerate(candidates):
            if "GOAL:" not in line:
                continue
            if used + estimate_tokens(line) <= summary_budget:
                reserved_at = index
                break
        reserved = 0
        if reserved_at is not None:
            reserved = estimate_tokens(candidates[reserved_at])
        for index, line in enumerate(candidates):
            cost = estimate_tokens(line)
            blocks_goal = (
                reserved_at is not None
                and index < reserved_at
                and "GOAL:" not in line
                and used + cost + reserved > summary_budget
            )
            if blocks_goal or used + cost > summary_budget:
                mark = line.find("GOAL:")
                if mark >= 0 and not blocks_goal:
                    shrunk = _as_goal_sentence(line)
                    shrunk_cost = estimate_tokens(shrunk) if shrunk is not None else cost
                    if shrunk is not None and used + shrunk_cost <= summary_budget:
                        lines.append(shrunk)
                        used += shrunk_cost
                        continue
                    head, sep, body = line.partition(": ")
                    if sep and head.startswith("- "):
                        fitted = _fitting_goal_prefix(head[2:], body, summary_budget - used)
                        if fitted and "GOAL:" in fitted:
                            kept = f"{head}: {fitted}"
                            kept_cost = estimate_tokens(kept)
                            if used + kept_cost <= summary_budget:
                                lines.append(kept)
                                used += kept_cost
                                continue
                omitted += 1
                continue
            kept_line = line
            kept_cost = cost
            sentence = _as_goal_sentence(line)
            if sentence is not None:
                sentence_cost = estimate_tokens(sentence)
                if sentence_cost < cost:
                    for later in candidates[index + 1 :]:
                        later_sentence = _as_goal_sentence(later)
                        if later_sentence is None:
                            continue
                        later_cost = estimate_tokens(later_sentence)
                        beside_full = used + kept_cost + later_cost <= summary_budget
                        beside_sentence = used + sentence_cost + later_cost <= summary_budget
                        if not beside_full and beside_sentence:
                            kept_line = sentence
                            kept_cost = sentence_cost
                        elif not beside_full:
                            head, sep, body = later.partition(": ")
                            if sep and head.startswith("- "):
                                fitted = _fitting_goal_prefix(
                                    head[2:],
                                    body,
                                    summary_budget - used - sentence_cost,
                                )
                                if fitted and "GOAL:" in fitted:
                                    fitted_cost = estimate_tokens(f"{head}: {fitted}")
                                    if fitted_cost > summary_budget - used - kept_cost:
                                        kept_line = sentence
                                        kept_cost = sentence_cost
                        break
                else:
                    head, sep, body = kept_line.partition(": ")
                    if (
                        sep
                        and head.startswith("- ")
                        and body.startswith("GOAL:")
                        and len(body) >= 180
                    ):
                        role = head[2:]
                        for later_index, later in enumerate(
                            candidates[index + 1 :], start=index + 1
                        ):
                            if "GOAL:" not in later:
                                continue
                            if used + kept_cost + estimate_tokens(later) <= summary_budget:
                                break
                            later_head, later_sep, _later_body = later.partition(": ")
                            if not later_sep or not later_head.startswith("- "):
                                break
                            later_sentence = _goal_sentence(later[later.find("GOAL:") :])
                            later_role = later_head[2:]
                            remain = summary_budget - used - kept_cost
                            fitted_later = _longest_opening_end_clip(
                                later_sentence, remain, later_role
                            )
                            later_last = _last_word(later_sentence)
                            if (
                                fitted_later is not None
                                and later_last
                                and fitted_later.endswith(later_last)
                            ):
                                break
                            shrunk = _shorten_end_clip_for_later_goal(
                                role,
                                body,
                                used=used,
                                summary_budget=summary_budget,
                                later_sentence=later_sentence,
                                later_role=later_role,
                            )
                            if shrunk is not None:
                                kept_line, kept_cost, later_line = shrunk
                                candidates[later_index] = later_line
                            break
            lines.append(kept_line)
            used += kept_cost
    if omitted:
        lines.append(f"- … {omitted} older lines omitted")
    summary = "\n".join(lines)
    packed = [{"role": "system", "content": summary}] + recent
    stats["compacted"] = True
    stats["kept_recent"] = len(recent)
    stats["compacted_tokens"] = estimate_tokens(summary) + recent_tokens
    if lead is not None:
        packed = [lead] + packed
        stats["checkpoint"] = True
    return _finish_compact(packed, stats, brief)
