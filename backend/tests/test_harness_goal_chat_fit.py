"""Ordinary chat history on a small local window keeps the original request."""
from __future__ import annotations

import unittest

from memory.compaction import (
    _clip_goal_sentence_ends,
    _goal_opening_text,
    _older_summary_line,
    compact_history,
)
from memory.prompt_assembly import context_budgets_for
from memory.tokens import clip_tail_to_tokens, estimate_tokens

GOAL = "GOAL: keep the login bug fixed"
ASSERTION = "AssertionError: 2 != 5"
DECISION = "Decision: do not retry the same edit"
_MIDDLE = "filler user 4"
_PREAMBLE_WORD = "PREAMBLEWORD"
_CROWD_WORD = "CROWDWORD"
_LOGOUT = "GOAL: keep the logout bug fixed."
_LOGOUT_OPEN = "GOAL: keep the logout bug fixed"
_PAD_WORD = "PADWORD"
_LONG_WORD = "LONGWORD"
_SECOND_WORD = "SECONDWORD"
_SIGNUP = "GOAL: keep the signup bug fixed"
_FILL_WORD = "FILLWORD"
_BEFORE_WORD = "BEFOREWORD"
_EXTRA_WORD = "EXTRAWORD"
_MID_WORD = "MIDWORD"
_END_WORD = "ENDWORD"
_LAST_WORD = "LASTWORD"
_MID_MARK = "MIDMARK"
_HEAD_WORD = "HEADWORD"
_TAIL_WORD = "TAILWORD"


def _transcript(latest: dict) -> list[dict]:
    rows = [{"role": "user", "content": GOAL}]
    for index in range(8):
        rows.append({"role": "user", "content": f"filler user {index} " + ("noise " * 80)})
        rows.append({"role": "assistant", "content": f"filler assistant {index} " + ("pad " * 80)})
    rows.append(latest)
    return rows


class ChatHistoryFitTests(unittest.TestCase):
    def test_a_small_local_history_keeps_the_goal_and_the_latest_result(self):
        """The 2048-token local window's history budget cannot hold this transcript."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        latest_rows = (
            {"role": "tool", "content": ASSERTION},
            {"role": "assistant", "content": DECISION},
        )
        for latest in latest_rows:
            with self.subTest(latest=latest["content"]):
                messages = _transcript(latest)
                full = sum(estimate_tokens(str(row["content"])) for row in messages)
                self.assertGreater(full, budget)
                packed, _stats = compact_history(messages, token_budget=budget)
                text = "\n".join(str(row.get("content") or "") for row in packed)
                self.assertLess(estimate_tokens(text), full)
                self.assertIn(GOAL, text)
                self.assertIn(latest["content"], text)
                self.assertNotIn(_MIDDLE, text)

    def test_a_long_latest_tool_keeps_the_opening_assertion_and_decision(self):
        """A 40-token tail keeps the end, so the opening lines of a long tool row must be kept on purpose."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        filler = "AFTER-DECISION-FILLER " * 40
        body = f"{ASSERTION}\n{DECISION}\n{filler}"
        tail = clip_tail_to_tokens(body, 40)
        self.assertNotIn(ASSERTION, tail)
        self.assertNotIn(DECISION, tail)
        self.assertIn("AFTER-DECISION-FILLER", tail)
        messages = _transcript({"role": "tool", "content": body})
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertIn(GOAL, text)
        self.assertNotIn(_MIDDLE, text)
        for needle in (ASSERTION, DECISION):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertNotIn("AFTER-DECISION-FILLER", text)

    def test_a_goal_after_the_summary_cut_stays_with_the_latest_assertion(self):
        """The first 180 characters of the opening user turn hide the goal, and the summary must not."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertGreater(len(preamble), 180)
        self.assertNotIn(GOAL, preamble)
        self.assertNotIn("GOAL:", preamble)
        first = f"{preamble} {GOAL}"
        flat = first.replace("\n", " ").strip()
        self.assertNotIn(GOAL, flat[:180])
        self.assertNotIn("GOAL:", flat[:180])
        self.assertTrue(first.endswith(GOAL))
        messages = _transcript({"role": "tool", "content": ASSERTION})
        messages[0] = {"role": "user", "content": first}
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertIn(GOAL, text)
        self.assertNotIn(_PREAMBLE_WORD, text)
        self.assertNotIn(_MIDDLE, text)
        self.assertIn(ASSERTION, text)
        self.assertIn("older lines omitted", text)

    def test_a_later_goal_stays_when_an_earlier_line_fills_the_summary(self):
        """A 180-character older line that fits leaves no room for a later goal line."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        crowd = (f"{_CROWD_WORD} " * 40).strip()
        self.assertGreater(len(crowd), 180)
        self.assertNotIn("GOAL:", crowd)
        self.assertNotIn(GOAL, crowd)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        messages[0] = {"role": "user", "content": crowd}
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": GOAL}
        self.assertEqual(messages[goal_at]["content"], GOAL)
        self.assertIn("GOAL:", messages[goal_at]["content"][:180])
        flat = crowd.replace("\n", " ").strip()
        self.assertEqual(len(flat[:180]), 180)
        self.assertIn(_CROWD_WORD, flat[:180])
        self.assertNotIn("GOAL:", flat[:180])
        older_count = len(messages) - 2
        header = f"Earlier conversation ({older_count} messages, compacted):"
        crowd_line = f"- user: {flat[:180]}"
        goal_line = f"- user: {GOAL[:180]}"
        self.assertEqual(goal_line, f"- user: {GOAL}")
        header_tokens = estimate_tokens(header)
        crowd_tokens = estimate_tokens(crowd_line)
        goal_tokens = estimate_tokens(goal_line)
        latest_tokens = estimate_tokens(ASSERTION)
        self.assertLessEqual(latest_tokens, 40)
        summary_budget = max(80, budget - latest_tokens - 40)
        self.assertLessEqual(
            header_tokens + crowd_tokens,
            summary_budget,
            f"header={header_tokens} crowd={crowd_tokens} budget={summary_budget}",
        )
        self.assertGreater(
            header_tokens + crowd_tokens + goal_tokens,
            summary_budget,
            f"header={header_tokens} crowd={crowd_tokens} goal={goal_tokens} budget={summary_budget}",
        )
        self.assertLessEqual(
            header_tokens + goal_tokens,
            summary_budget,
            f"header={header_tokens} goal={goal_tokens} budget={summary_budget}",
        )
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertNotIn(_CROWD_WORD, text)
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)

    def test_a_later_goal_sentence_stays_when_the_summary_line_does_not_fit(self):
        """A later older line starts with a goal sentence; the 180-character cut does not fit."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        long_goal = f"{_LOGOUT} " + " ".join([_SECOND_WORD] * 40)
        self.assertGreater(len(long_goal), 180)
        self.assertTrue(long_goal.startswith(f"{_LOGOUT} "))
        flat = long_goal.replace("\n", " ").strip()
        self.assertEqual(len(flat[:180]), 180)
        self.assertIn("GOAL:", flat[:180])
        self.assertIn(_LOGOUT, flat[:180])
        self.assertIn(_SECOND_WORD, flat[:180])
        messages[goal_at] = {"role": "user", "content": long_goal}
        self.assertEqual(messages[0]["content"], GOAL)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        login_line = f"- user: {GOAL}"
        sentence_line = f"- user: {_LOGOUT}"
        wide_line = f"- user: {flat[:180]}"
        self.assertEqual(len(wide_line), 188)
        header_tokens = estimate_tokens(header)
        login_tokens = estimate_tokens(login_line)
        sentence_tokens = estimate_tokens(sentence_line)
        wide_tokens = estimate_tokens(wide_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        room = summary_budget - header_tokens - login_tokens
        counts = (
            f"header={header_tokens} login={login_tokens} sentence={sentence_tokens} "
            f"wide={wide_tokens} latest={latest_tokens} budget={summary_budget} room={room}"
        )
        self.assertEqual(
            (header_tokens, login_tokens, sentence_tokens, wide_tokens, latest_tokens, summary_budget, room),
            (16, 13, 14, 63, 8, 80, 51),
            counts,
        )
        self.assertLessEqual(sentence_tokens, room, counts)
        self.assertGreater(wide_tokens, room, counts)
        self.assertLessEqual(header_tokens + login_tokens + sentence_tokens, summary_budget, counts)
        self.assertGreater(header_tokens + login_tokens + wide_tokens, summary_budget, counts)
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(
            _LOGOUT,
            text,
            f"logout goal absent before the sentence fits; login={GOAL in text} assertion={ASSERTION in text}",
        )
        self.assertLess(text.find(GOAL), text.find(_LOGOUT))
        self.assertNotIn(_SECOND_WORD, text)
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [login_line, sentence_line])

    def test_a_later_goal_stays_when_an_earlier_goal_line_fills_the_summary(self):
        """An earlier goal line that fits at 180 characters leaves no room for a later goal."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        long_goal = f"{_LOGOUT} " + " ".join([_SECOND_WORD] * 40)
        self.assertGreater(len(long_goal), 180)
        self.assertTrue(long_goal.startswith(f"{_LOGOUT} "))
        flat = long_goal.replace("\n", " ").strip()
        self.assertEqual(len(flat[:180]), 180)
        self.assertIn("GOAL:", flat[:180])
        self.assertIn(_LOGOUT, flat[:180])
        self.assertIn(_SECOND_WORD, flat[:180])
        messages = _transcript({"role": "tool", "content": ASSERTION})
        messages[0] = {"role": "user", "content": long_goal}
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": GOAL}
        self.assertEqual(messages[goal_at]["content"], GOAL)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        wide_line = f"- user: {flat[:180]}"
        sentence_line = f"- user: {_LOGOUT}"
        login_line = f"- user: {GOAL}"
        self.assertEqual(len(wide_line), 188)
        self.assertIn(_SECOND_WORD, wide_line)
        self.assertNotIn(_SECOND_WORD, sentence_line)
        header_tokens = estimate_tokens(header)
        wide_tokens = estimate_tokens(wide_line)
        sentence_tokens = estimate_tokens(sentence_line)
        login_tokens = estimate_tokens(login_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        counts = (
            f"header={header_tokens} wide={wide_tokens} sentence={sentence_tokens} "
            f"login={login_tokens} latest={latest_tokens} budget={summary_budget}"
        )
        self.assertEqual(
            (header_tokens, wide_tokens, sentence_tokens, login_tokens, latest_tokens, summary_budget),
            (16, 63, 14, 13, 8, 80),
            counts,
        )
        self.assertLessEqual(header_tokens + wide_tokens, summary_budget, counts)
        self.assertGreater(header_tokens + wide_tokens + login_tokens, summary_budget, counts)
        self.assertLessEqual(
            header_tokens + sentence_tokens + login_tokens,
            summary_budget,
            counts,
        )
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(
            GOAL,
            text,
            f"login absent before the wide goal line shrinks; secondword={_SECOND_WORD in text}",
        )
        self.assertNotIn(_SECOND_WORD, text)
        self.assertIn(_LOGOUT, text)
        self.assertIn(ASSERTION, text)
        self.assertLess(text.find(_LOGOUT), text.find(GOAL))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [sentence_line, login_line])

    def test_a_later_goal_prefix_stays_when_the_sentence_does_not_fit(self):
        """A later goal with no sentence end keeps its last word when the 180-character cut does not fit."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(_LOGOUT_OPEN, "GOAL: keep the logout bug fixed")
        self.assertFalse(_LOGOUT_OPEN.endswith("."))
        self.assertNotEqual(_PAD_WORD, _LONG_WORD)
        self.assertNotIn(_LONG_WORD, _LOGOUT_OPEN)
        core = f"{_LOGOUT_OPEN} " + " ".join([_PAD_WORD] * 50)
        self.assertGreater(len(core), 180)
        cut = core[:171] + " " + _LONG_WORD
        full = cut + core[180:]
        self.assertEqual(len(cut), 180)
        self.assertGreater(len(full), 180)
        self.assertEqual(full[:180], cut)
        self.assertTrue(full.startswith(f"{_LOGOUT_OPEN} {_PAD_WORD}"))
        self.assertTrue(cut.endswith(_LONG_WORD))
        self.assertEqual(cut[-len(_LONG_WORD) - 1], " ")
        for ch in ".!?":
            self.assertNotIn(ch, full)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": full}
        self.assertEqual(messages[0]["content"], GOAL)
        flat = full.replace("\n", " ").strip()
        self.assertEqual(flat[:180], cut)
        self.assertIn(_LOGOUT_OPEN, flat[:180])
        self.assertIn(_PAD_WORD, flat[:180])
        self.assertTrue(flat[:180].endswith(_LONG_WORD))
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        login_line = f"- user: {GOAL}"
        wide_line = f"- user: {cut}"
        self.assertEqual(len(wide_line), 188)
        header_tokens = estimate_tokens(header)
        login_tokens = estimate_tokens(login_line)
        wide_tokens = estimate_tokens(wide_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        room = summary_budget - header_tokens - login_tokens
        counts = (
            f"header={header_tokens} login={login_tokens} wide={wide_tokens} "
            f"latest={latest_tokens} budget={summary_budget} room={room}"
        )
        self.assertEqual(
            (header_tokens, login_tokens, wide_tokens, latest_tokens, summary_budget, room),
            (16, 13, 63, 8, 80, 51),
            counts,
        )
        self.assertGreater(wide_tokens, room, counts)
        prefix = "- user: "
        lo, hi = 0, len(cut)
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if estimate_tokens(prefix + cut[:mid]) <= room:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        chunk = cut[:best].rstrip()
        prefix_line = prefix + chunk
        prefix_tokens = estimate_tokens(prefix_line)
        self.assertEqual(len(chunk), 145)
        self.assertEqual(prefix_tokens, 51)
        self.assertLessEqual(prefix_tokens, room)
        self.assertGreater(estimate_tokens(prefix + cut[: len(chunk) + 1]), room)
        self.assertIn(_LOGOUT_OPEN, chunk)
        self.assertIn(_PAD_WORD, chunk)
        self.assertLess(chunk.find(_LOGOUT_OPEN), chunk.find(_PAD_WORD))
        self.assertNotIn(_LONG_WORD, chunk)
        self.assertGreater(cut.rfind(_LONG_WORD), len(chunk))
        self.assertFalse(chunk.endswith(_PAD_WORD))
        self.assertEqual(header_tokens + login_tokens + prefix_tokens, summary_budget)
        last_word = flat.rstrip()[flat.rstrip().rfind(" ") + 1 :]
        self.assertEqual(last_word, _PAD_WORD)
        self.assertNotEqual(last_word, _LONG_WORD)
        best_limit = None
        best_clip = None
        for limit in range(179, 0, -1):
            shorter = _clip_goal_sentence_ends(flat, limit)
            if (
                shorter.startswith("GOAL:")
                and shorter.endswith(last_word)
                and estimate_tokens(f"- user: {shorter}") <= room
            ):
                best_limit = limit
                best_clip = shorter
                break
        self.assertEqual(best_limit, 145)
        self.assertEqual(len(best_clip), 145)
        self.assertEqual(best_clip.count(_PAD_WORD), 14)
        self.assertLess(best_clip.count(_PAD_WORD), flat.count(_PAD_WORD))
        self.assertNotIn(_LONG_WORD, best_clip)
        self.assertIn(_LOGOUT_OPEN, best_clip)
        self.assertTrue(best_clip.startswith("GOAL:"))
        self.assertTrue(best_clip.endswith(_PAD_WORD))
        self.assertNotEqual(best_clip, chunk)
        fitted_line = f"- user: {best_clip}"
        self.assertEqual(estimate_tokens(fitted_line), room)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(
            _LOGOUT_OPEN,
            text,
            f"logout goal absent before the end-keeping clip; login={GOAL in text} "
            f"assertion={ASSERTION in text} longword={_LONG_WORD in text}",
        )
        self.assertNotIn(_LONG_WORD, text)
        self.assertLess(text.find(GOAL), text.find(_LOGOUT_OPEN))
        self.assertLess(text.find(_LOGOUT_OPEN), text.rfind(_PAD_WORD))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [login_line, fitted_line])
        body = kept[1][len("- user: ") :]
        self.assertEqual(body, best_clip)
        self.assertLess(len(body), 180)
        self.assertTrue(body.startswith("GOAL:"))
        self.assertTrue(body.endswith(_PAD_WORD))
        self.assertNotIn(_LONG_WORD, body)
        self.assertLessEqual(estimate_tokens(kept[1]), room)

    def test_a_later_goal_prefix_stays_when_the_sentence_fits_beside_neither(self):
        """An earlier wide goal fits; a later sentence fits beside neither width."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(_SIGNUP, "GOAL: keep the signup bug fixed")
        self.assertFalse(_SIGNUP.endswith("."))
        self.assertNotEqual(_FILL_WORD, _SECOND_WORD)
        self.assertNotEqual(_FILL_WORD, _LONG_WORD)
        self.assertNotIn(_LONG_WORD, _SIGNUP)
        self.assertNotIn(_SECOND_WORD, _SIGNUP)
        long_goal = f"{_LOGOUT} " + " ".join([_SECOND_WORD] * 40)
        self.assertGreater(len(long_goal), 180)
        self.assertTrue(long_goal.startswith(f"{_LOGOUT} "))
        flat = long_goal.replace("\n", " ").strip()
        self.assertEqual(len(flat[:180]), 180)
        self.assertIn("GOAL:", flat[:180])
        self.assertIn(_LOGOUT, flat[:180])
        self.assertIn(_SECOND_WORD, flat[:180])
        core = f"{_SIGNUP} " + " ".join([_FILL_WORD] * 50)
        self.assertGreater(len(core), 180)
        cut = core[:171] + " " + _LONG_WORD
        signup = cut + core[180:]
        self.assertEqual(len(cut), 180)
        self.assertGreater(len(signup), 180)
        self.assertEqual(signup[:180], cut)
        self.assertTrue(signup.startswith(f"{_SIGNUP} {_FILL_WORD}"))
        self.assertTrue(cut.endswith(_LONG_WORD))
        self.assertEqual(cut[-len(_LONG_WORD) - 1], " ")
        for ch in ".!?":
            self.assertNotIn(ch, signup)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        messages[0] = {"role": "user", "content": long_goal}
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": signup}
        self.assertEqual(messages[0]["content"], long_goal)
        flat_signup = signup.replace("\n", " ").strip()
        self.assertEqual(flat_signup[:180], cut)
        self.assertIn(_SIGNUP, flat_signup[:180])
        self.assertIn(_FILL_WORD, flat_signup[:180])
        self.assertTrue(flat_signup[:180].endswith(_LONG_WORD))
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        wide_line = f"- user: {flat[:180]}"
        sentence_line = f"- user: {_LOGOUT}"
        later_line = f"- user: {cut}"
        self.assertEqual(len(wide_line), 188)
        self.assertEqual(len(later_line), 188)
        self.assertIn(_SECOND_WORD, wide_line)
        self.assertNotIn(_SECOND_WORD, sentence_line)
        header_tokens = estimate_tokens(header)
        wide_tokens = estimate_tokens(wide_line)
        sentence_tokens = estimate_tokens(sentence_line)
        later_tokens = estimate_tokens(later_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        sentence_room = summary_budget - header_tokens - sentence_tokens
        wide_room = summary_budget - header_tokens - wide_tokens
        counts = (
            f"header={header_tokens} wide={wide_tokens} sentence={sentence_tokens} "
            f"later={later_tokens} latest={latest_tokens} budget={summary_budget} "
            f"sentence_room={sentence_room} wide_room={wide_room}"
        )
        self.assertEqual(
            (
                header_tokens,
                wide_tokens,
                sentence_tokens,
                later_tokens,
                latest_tokens,
                summary_budget,
                sentence_room,
                wide_room,
            ),
            (16, 63, 14, 63, 8, 80, 50, 1),
            counts,
        )
        self.assertLessEqual(header_tokens + wide_tokens, summary_budget, counts)
        self.assertGreater(header_tokens + wide_tokens + later_tokens, summary_budget, counts)
        self.assertGreater(header_tokens + sentence_tokens + later_tokens, summary_budget, counts)
        self.assertEqual(header_tokens + wide_tokens, 79, counts)
        self.assertEqual(header_tokens + sentence_tokens + later_tokens, 93, counts)
        self.assertEqual(estimate_tokens("- user: "), 3)
        self.assertGreater(estimate_tokens("- user: "), wide_room, counts)
        prefix = "- user: "
        lo, hi = 0, len(cut)
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if estimate_tokens(prefix + cut[:mid]) <= sentence_room:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        chunk = cut[:best].rstrip()
        prefix_line = prefix + chunk
        prefix_tokens = estimate_tokens(prefix_line)
        self.assertEqual(len(chunk), 142)
        self.assertEqual(prefix_tokens, 50)
        self.assertLessEqual(prefix_tokens, sentence_room)
        self.assertGreater(prefix_tokens, wide_room)
        self.assertGreater(estimate_tokens(prefix + cut[: len(chunk) + 1]), sentence_room)
        self.assertIn(_SIGNUP, chunk)
        self.assertIn(_FILL_WORD, chunk)
        self.assertLess(chunk.find(_SIGNUP), chunk.find(_FILL_WORD))
        self.assertNotIn(_LONG_WORD, chunk)
        self.assertNotIn(_SECOND_WORD, chunk)
        self.assertGreater(cut.rfind(_LONG_WORD), len(chunk))
        self.assertEqual(header_tokens + sentence_tokens + prefix_tokens, summary_budget)
        lo, hi = 0, len(cut)
        best_wide = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if estimate_tokens(prefix + cut[:mid]) <= wide_room:
                best_wide = mid
                lo = mid + 1
            else:
                hi = mid - 1
        self.assertEqual(cut[:best_wide].rstrip(), "")
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(
            _SIGNUP,
            text,
            f"signup absent before the wide goal line shrinks for a later prefix; "
            f"secondword={_SECOND_WORD in text} longword={_LONG_WORD in text}",
        )
        self.assertNotIn(_SECOND_WORD, text)
        self.assertNotIn(_LONG_WORD, text)
        self.assertIn(_LOGOUT, text)
        self.assertIn(ASSERTION, text)
        self.assertLess(text.find(_LOGOUT), text.find(_SIGNUP))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [sentence_line, prefix_line])

    def test_a_later_goal_tail_stays_when_filler_precedes_the_marker(self):
        """Filler before GOAL: is not part of the sentence that has to fit."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(_SIGNUP, "GOAL: keep the signup bug fixed")
        self.assertFalse(_SIGNUP.endswith("."))
        self.assertNotEqual(_BEFORE_WORD, _SECOND_WORD)
        self.assertNotIn(_BEFORE_WORD, _SIGNUP)
        self.assertNotIn(_SECOND_WORD, _SIGNUP)
        long_goal = f"{_LOGOUT} " + " ".join([_SECOND_WORD] * 40)
        self.assertGreater(len(long_goal), 180)
        self.assertTrue(long_goal.startswith(f"{_LOGOUT} "))
        flat = long_goal.replace("\n", " ").strip()
        self.assertEqual(len(flat[:180]), 180)
        self.assertIn("GOAL:", flat[:180])
        self.assertIn(_LOGOUT, flat[:180])
        self.assertIn(_SECOND_WORD, flat[:180])
        filler = ("BEFOREWORD " * 13)[:-1]
        self.assertEqual(len(filler), 142)
        self.assertTrue(filler.endswith(_BEFORE_WORD))
        self.assertNotIn("GOAL:", filler)
        signup = filler + _SIGNUP
        self.assertEqual(len(_SIGNUP), 31)
        self.assertEqual(len(signup), 173)
        self.assertEqual(signup[:180], signup)
        self.assertEqual(signup.find("GOAL:"), 142)
        self.assertEqual(signup[142:], _SIGNUP)
        self.assertIn(_BEFORE_WORD, signup[:142])
        self.assertNotIn(_BEFORE_WORD, signup[142:])
        self.assertLess(signup.rfind(_BEFORE_WORD), 142)
        for ch in ".!?":
            self.assertNotIn(ch, signup)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        messages[0] = {"role": "user", "content": long_goal}
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": signup}
        self.assertEqual(messages[0]["content"], long_goal)
        flat_signup = signup.replace("\n", " ").strip()
        self.assertEqual(flat_signup[:180], signup)
        self.assertEqual(flat_signup.find("GOAL:"), 142)
        self.assertIn(_BEFORE_WORD, flat_signup[:180])
        self.assertEqual(flat_signup[142:], _SIGNUP)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        wide_line = f"- user: {flat[:180]}"
        sentence_line = f"- user: {_LOGOUT}"
        later_line = f"- user: {signup}"
        tail_line = f"- user: {_SIGNUP}"
        self.assertEqual(len(wide_line), 188)
        self.assertEqual(len(later_line), 181)
        self.assertEqual(tail_line, f"- user: {signup[signup.find('GOAL:'):]}")
        self.assertIn(_SECOND_WORD, wide_line)
        self.assertNotIn(_SECOND_WORD, sentence_line)
        self.assertNotIn(_BEFORE_WORD, tail_line)
        header_tokens = estimate_tokens(header)
        wide_tokens = estimate_tokens(wide_line)
        sentence_tokens = estimate_tokens(sentence_line)
        later_tokens = estimate_tokens(later_line)
        tail_tokens = estimate_tokens(tail_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        sentence_room = summary_budget - header_tokens - sentence_tokens
        wide_room = summary_budget - header_tokens - wide_tokens
        counts = (
            f"header={header_tokens} wide={wide_tokens} sentence={sentence_tokens} "
            f"later={later_tokens} tail={tail_tokens} latest={latest_tokens} "
            f"budget={summary_budget} sentence_room={sentence_room} wide_room={wide_room}"
        )
        self.assertEqual(
            (
                header_tokens,
                wide_tokens,
                sentence_tokens,
                later_tokens,
                tail_tokens,
                latest_tokens,
                summary_budget,
                sentence_room,
                wide_room,
            ),
            (16, 63, 14, 61, 13, 8, 80, 50, 1),
            counts,
        )
        self.assertEqual(header_tokens + wide_tokens, 79, counts)
        self.assertLessEqual(tail_tokens, sentence_room, counts)
        self.assertGreater(tail_tokens, wide_room, counts)
        self.assertGreater(header_tokens + wide_tokens + tail_tokens, summary_budget, counts)
        self.assertLessEqual(
            header_tokens + sentence_tokens + tail_tokens,
            summary_budget,
            counts,
        )
        self.assertEqual(header_tokens + sentence_tokens + tail_tokens, 43, counts)
        marker_line = f"- user: {signup[:147]}"
        self.assertTrue(marker_line.endswith("GOAL:"))
        self.assertEqual(estimate_tokens(marker_line), 52, counts)
        self.assertGreater(estimate_tokens(marker_line), sentence_room, counts)
        prefix = "- user: "
        lo, hi = 0, len(signup)
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if estimate_tokens(prefix + signup[:mid]) <= sentence_room:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        chunk = signup[:best].rstrip()
        self.assertEqual(len(chunk), 142)
        self.assertEqual(estimate_tokens(prefix + chunk), 50)
        self.assertLessEqual(estimate_tokens(prefix + chunk), sentence_room)
        self.assertGreater(estimate_tokens(prefix + signup[: len(chunk) + 1]), sentence_room)
        self.assertNotIn("GOAL:", chunk)
        self.assertIn(_BEFORE_WORD, chunk)
        self.assertNotIn(_SIGNUP, chunk)
        self.assertEqual(estimate_tokens(prefix), 3)
        self.assertGreater(estimate_tokens(prefix), wide_room, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(
            _SIGNUP,
            text,
            f"signup absent before the wide goal line shrinks for the tail; "
            f"secondword={_SECOND_WORD in text} beforeword={_BEFORE_WORD in text}",
        )
        self.assertNotIn(_SECOND_WORD, text)
        self.assertNotIn(_BEFORE_WORD, text)
        self.assertIn(_LOGOUT, text)
        self.assertIn(ASSERTION, text)
        self.assertLess(text.find(_LOGOUT), text.find(_SIGNUP))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [sentence_line, tail_line])

    def test_a_later_goal_word_past_the_early_cut_stays(self):
        """A goal word at index 180 is outside the early cut, so the line starts at GOAL:."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(_SIGNUP, "GOAL: keep the signup bug fixed")
        self.assertFalse(_SIGNUP.endswith("."))
        self.assertNotIn(_EXTRA_WORD, _SIGNUP)
        self.assertNotIn(_BEFORE_WORD, _SIGNUP)
        self.assertNotEqual(_EXTRA_WORD, _BEFORE_WORD)
        filler = ("BEFOREWORD " * 13)[:-1]
        self.assertEqual(len(filler), 142)
        self.assertTrue(filler.endswith(_BEFORE_WORD))
        self.assertNotIn("GOAL:", filler)
        phrase = f"{_SIGNUP} "
        self.assertEqual(len(phrase), 32)
        self.assertTrue(phrase.endswith(" "))
        gap = 180 - (len(filler) + len(phrase))
        self.assertEqual(gap, 6)
        pad = ("x" * (gap - 1)) + " "
        self.assertEqual(len(pad), gap)
        self.assertNotIn(".", pad)
        signup = filler + phrase + pad + _EXTRA_WORD
        self.assertEqual(len(signup), 189)
        self.assertTrue(signup.endswith(_EXTRA_WORD))
        self.assertEqual(signup.find("GOAL:"), 142)
        self.assertEqual(signup.find(_EXTRA_WORD), 180)
        self.assertNotIn(_EXTRA_WORD, signup[:180])
        self.assertEqual(signup[142:174], phrase)
        self.assertEqual(signup[174:180], pad)
        self.assertEqual(signup[180:], _EXTRA_WORD)
        self.assertIn(_BEFORE_WORD, signup[:142])
        self.assertNotIn(_BEFORE_WORD, signup[142:])
        self.assertLess(signup.rfind(_BEFORE_WORD), 142)
        for ch in ".!?":
            self.assertNotIn(ch, signup)
        tail = signup[142:]
        self.assertEqual(tail, phrase + pad + _EXTRA_WORD)
        self.assertIn(_EXTRA_WORD, tail)
        self.assertEqual(len(tail), 47)
        self.assertLess(len(tail), 180)
        self.assertGreater(142 + len(tail), 180)
        self.assertEqual(signup[:180][142:], phrase + pad)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": signup}
        self.assertEqual(messages[0]["content"], GOAL)
        flat = signup.replace("\n", " ").strip()
        self.assertEqual(flat, signup)
        self.assertEqual(flat.find("GOAL:"), 142)
        self.assertEqual(flat.find(_EXTRA_WORD), 180)
        self.assertNotIn(_EXTRA_WORD, flat[:180])
        self.assertIn(_EXTRA_WORD, flat[flat.find("GOAL:") :])
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        login_line = f"- user: {GOAL}"
        cut_line = f"- user: {flat[:180]}"
        sentence_line = f"- user: {flat[flat.find('GOAL:') :]}"
        self.assertEqual(len(cut_line), 188)
        self.assertEqual(len(sentence_line), 55)
        self.assertNotIn(_EXTRA_WORD, cut_line)
        self.assertIn(_BEFORE_WORD, cut_line)
        self.assertIn(_SIGNUP, cut_line)
        self.assertIn(_EXTRA_WORD, sentence_line)
        self.assertNotIn(_BEFORE_WORD, sentence_line)
        self.assertTrue(sentence_line.endswith(_EXTRA_WORD))
        header_tokens = estimate_tokens(header)
        login_tokens = estimate_tokens(login_line)
        cut_tokens = estimate_tokens(cut_line)
        sentence_tokens = estimate_tokens(sentence_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        room = summary_budget - header_tokens - login_tokens
        counts = (
            f"header={header_tokens} login={login_tokens} cut={cut_tokens} "
            f"sentence={sentence_tokens} latest={latest_tokens} "
            f"budget={summary_budget} room={room}"
        )
        self.assertEqual(
            (
                header_tokens,
                login_tokens,
                cut_tokens,
                sentence_tokens,
                latest_tokens,
                summary_budget,
                room,
            ),
            (16, 13, 63, 19, 8, 80, 51),
            counts,
        )
        self.assertGreater(cut_tokens, room, counts)
        self.assertLessEqual(sentence_tokens, room, counts)
        self.assertGreater(header_tokens + login_tokens + cut_tokens, summary_budget, counts)
        self.assertLessEqual(
            header_tokens + login_tokens + sentence_tokens,
            summary_budget,
            counts,
        )
        self.assertEqual(header_tokens + login_tokens + sentence_tokens, 48, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(
            _EXTRA_WORD,
            text,
            f"extraword absent before the early cut starts at the marker; "
            f"login={GOAL in text} assertion={ASSERTION in text} "
            f"beforeword={_BEFORE_WORD in text}",
        )
        self.assertNotIn(_BEFORE_WORD, text)
        self.assertLess(text.find(GOAL), text.find(_SIGNUP))
        self.assertLess(text.find(_EXTRA_WORD), text.find("older lines omitted"))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [login_line, sentence_line])

    def test_a_goal_word_at_the_end_of_a_long_sentence_stays(self):
        """A goal sentence longer than 180 characters keeps its last word inside that cut."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(GOAL, "GOAL: keep the login bug fixed")
        self.assertNotIn(_MID_WORD, GOAL)
        self.assertNotIn(_END_WORD, GOAL)
        self.assertNotEqual(_MID_WORD, _END_WORD)
        opening = f"{GOAL} "
        self.assertEqual(opening, "GOAL: keep the login bug fixed ")
        self.assertEqual(len(opening), 31)
        self.assertTrue(opening.endswith(" "))
        mids = f"{_MID_WORD} " * 19
        self.assertEqual(len(mids), 152)
        self.assertEqual(mids.count(_MID_WORD), 19)
        message = opening + mids + _END_WORD
        self.assertEqual(len(message), 190)
        self.assertGreater(len(message), 180)
        self.assertTrue(message.startswith(opening))
        self.assertEqual(message.find("GOAL:"), 0)
        self.assertEqual(message.find(_END_WORD), 183)
        self.assertTrue(message.endswith(_END_WORD))
        self.assertEqual(message[message.rfind(" ") + 1 :], _END_WORD)
        self.assertNotIn(_END_WORD, message[:180])
        self.assertIn(_END_WORD, message)
        self.assertIn(GOAL, message[:180])
        self.assertEqual(message.count(_MID_WORD), 19)
        self.assertEqual(message[:180].count(_MID_WORD), 18)
        for ch in ".!?":
            self.assertNotIn(ch, message)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        messages[0] = {"role": "user", "content": message}
        self.assertEqual(messages[0]["role"], "user")
        flat = message.replace("\n", " ").strip()
        self.assertEqual(flat, message)
        self.assertEqual(flat.find("GOAL:"), 0)
        self.assertNotIn(_END_WORD, flat[:180])
        self.assertIn(_END_WORD, flat)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        head_line = f"- user: {flat[:180]}"
        whole_line = f"- user: {flat}"
        self.assertEqual(len(head_line), 188)
        self.assertEqual(len(whole_line), 198)
        self.assertNotIn(_END_WORD, head_line)
        self.assertIn(GOAL, head_line)
        self.assertIn(_END_WORD, whole_line)
        header_tokens = estimate_tokens(header)
        head_tokens = estimate_tokens(head_line)
        whole_tokens = estimate_tokens(whole_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        room = summary_budget - header_tokens
        counts = (
            f"header={header_tokens} head={head_tokens} whole={whole_tokens} "
            f"latest={latest_tokens} budget={summary_budget} room={room}"
        )
        self.assertEqual(
            (header_tokens, head_tokens, whole_tokens, latest_tokens, summary_budget, room),
            (16, 63, 66, 8, 80, 64),
            counts,
        )
        self.assertEqual(header_tokens + head_tokens, 79, counts)
        self.assertLessEqual(header_tokens + head_tokens, summary_budget, counts)
        self.assertGreater(whole_tokens, room, counts)
        self.assertGreater(header_tokens + whole_tokens, summary_budget, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(ASSERTION, text)
        self.assertIn(
            _END_WORD,
            text,
            f"endword absent before the long sentence keeps its end; "
            f"login={GOAL in text} assertion={ASSERTION in text}",
        )
        self.assertIn(GOAL, text)
        self.assertLess(text.count(_MID_WORD), message.count(_MID_WORD))
        self.assertLess(text.find(GOAL), text.find(_END_WORD))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(len(kept), 1)
        body = kept[0][len("- user: ") :]
        self.assertLessEqual(len(body), 180)
        self.assertLess(len(body), len(message))
        self.assertTrue(body.startswith("GOAL:"))
        self.assertTrue(body.endswith(_END_WORD))
        self.assertIn(GOAL, body)
        self.assertIn(_END_WORD, body)
        self.assertLess(body.count(_MID_WORD), message.count(_MID_WORD))
        self.assertLessEqual(header_tokens + estimate_tokens(kept[0]), summary_budget)

    def test_a_goal_word_at_the_end_of_a_long_sentence_past_the_cut_stays(self):
        """A long goal sentence that starts past the 180-character cut keeps its last word."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(GOAL, "GOAL: keep the login bug fixed")
        self.assertNotIn(_PREAMBLE_WORD, GOAL)
        self.assertNotIn(_MID_WORD, GOAL)
        self.assertNotIn(_END_WORD, GOAL)
        self.assertNotEqual(_MID_WORD, _END_WORD)
        self.assertNotEqual(_PREAMBLE_WORD, _MID_WORD)
        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertEqual(len(preamble), 207)
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        self.assertNotIn(GOAL, preamble)
        opening = f"{GOAL} "
        self.assertEqual(opening, "GOAL: keep the login bug fixed ")
        self.assertEqual(len(opening), 31)
        self.assertTrue(opening.endswith(" "))
        mids = f"{_MID_WORD} " * 19
        self.assertEqual(len(mids), 152)
        self.assertEqual(mids.count(_MID_WORD), 19)
        sentence = opening + mids + _END_WORD
        self.assertEqual(len(sentence), 190)
        self.assertGreater(len(sentence), 180)
        message = f"{preamble} {sentence}"
        self.assertTrue(message.startswith(_PREAMBLE_WORD))
        self.assertGreater(message.count(_PREAMBLE_WORD), 1)
        self.assertEqual(len(message), 398)
        self.assertEqual(message.find("GOAL:"), 208)
        self.assertNotIn("GOAL:", message[:180])
        self.assertNotIn(GOAL, message[:180])
        self.assertIn(_PREAMBLE_WORD, message[:180])
        self.assertTrue(message.endswith(_END_WORD))
        self.assertEqual(message[message.rfind(" ") + 1 :], _END_WORD)
        for ch in ".!?":
            self.assertNotIn(ch, message)
        tail = message[message.find("GOAL:") :]
        self.assertEqual(tail, sentence)
        self.assertEqual(len(tail), 190)
        self.assertEqual(tail.find(_END_WORD), 183)
        self.assertNotIn(_END_WORD, tail[:180])
        self.assertIn(_END_WORD, sentence)
        self.assertIn(GOAL, tail[:180])
        self.assertNotIn(_PREAMBLE_WORD, tail)
        self.assertEqual(tail[:180].count(_MID_WORD), 18)
        self.assertEqual(sentence.count(_MID_WORD), 19)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        messages[0] = {"role": "user", "content": message}
        self.assertEqual(messages[0]["role"], "user")
        flat = message.replace("\n", " ").strip()
        self.assertEqual(flat, message)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        wide_line = f"- user: {tail[:180]}"
        self.assertEqual(len(wide_line), 188)
        self.assertNotIn(_END_WORD, wide_line)
        self.assertIn(GOAL, wide_line)
        self.assertNotIn(_PREAMBLE_WORD, wide_line)
        clipped = _clip_goal_sentence_ends(sentence, 180)
        clip_line = f"- user: {clipped}"
        self.assertEqual(len(clipped), 180)
        self.assertLess(len(clipped), len(sentence))
        self.assertTrue(clipped.startswith("GOAL:"))
        self.assertTrue(clipped.endswith(_END_WORD))
        self.assertIn(GOAL, clipped)
        self.assertNotIn(_PREAMBLE_WORD, clipped)
        self.assertEqual(clipped.count(_MID_WORD), 17)
        self.assertLess(clipped.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertEqual(len(clip_line), 188)
        header_tokens = estimate_tokens(header)
        wide_tokens = estimate_tokens(wide_line)
        clip_tokens = estimate_tokens(clip_line)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        room = summary_budget - header_tokens
        counts = (
            f"header={header_tokens} wide={wide_tokens} clip={clip_tokens} "
            f"latest={latest_tokens} budget={summary_budget} room={room}"
        )
        self.assertEqual(
            (header_tokens, wide_tokens, clip_tokens, latest_tokens, summary_budget, room),
            (16, 63, 63, 8, 80, 64),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertEqual(header_tokens + wide_tokens, 79, counts)
        self.assertEqual(header_tokens + clip_tokens, 79, counts)
        self.assertLessEqual(wide_tokens, room, counts)
        self.assertLessEqual(clip_tokens, room, counts)
        self.assertLessEqual(header_tokens + clip_tokens, summary_budget, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(
            _END_WORD,
            text,
            f"endword absent before the long sentence past the cut keeps its end; "
            f"login={GOAL in text} assertion={ASSERTION in text} "
            f"preamble={_PREAMBLE_WORD in text}",
        )
        self.assertNotIn(_PREAMBLE_WORD, text)
        self.assertLess(text.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(text.find(GOAL), text.find(_END_WORD))
        self.assertLess(text.find(_END_WORD), text.find("older lines omitted"))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [clip_line])
        body = kept[0][len("- user: ") :]
        self.assertLessEqual(len(body), 180)
        self.assertLess(len(body), len(sentence))
        self.assertTrue(body.startswith("GOAL:"))
        self.assertTrue(body.endswith(_END_WORD))
        self.assertIn(GOAL, body)
        self.assertIn(_END_WORD, body)
        self.assertNotIn(_PREAMBLE_WORD, body)
        self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLessEqual(header_tokens + estimate_tokens(kept[0]), summary_budget)

    def test_a_later_goal_word_stays_when_the_long_clip_does_not_fit(self):
        """A later long goal sentence keeps its last word when the 180-character clip does not fit."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(GOAL, "GOAL: keep the login bug fixed")
        self.assertEqual(_SIGNUP, "GOAL: keep the signup bug fixed")
        self.assertNotIn(_PREAMBLE_WORD, GOAL)
        self.assertNotIn(_MID_WORD, _SIGNUP)
        self.assertNotIn(_END_WORD, _SIGNUP)
        self.assertNotEqual(_MID_WORD, _END_WORD)
        self.assertNotEqual(_PREAMBLE_WORD, _MID_WORD)
        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertEqual(len(preamble), 207)
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        opening = f"{_SIGNUP} "
        self.assertEqual(opening, "GOAL: keep the signup bug fixed ")
        self.assertEqual(len(opening), 32)
        self.assertTrue(opening.endswith(" "))
        mids = f"{_MID_WORD} " * 19
        self.assertEqual(len(mids), 152)
        self.assertEqual(mids.count(_MID_WORD), 19)
        sentence = opening + mids + _END_WORD
        self.assertEqual(len(sentence), 191)
        self.assertGreater(len(sentence), 180)
        message = f"{preamble} {sentence}"
        self.assertEqual(len(message), 399)
        self.assertEqual(message.find("GOAL:"), 208)
        self.assertNotIn("GOAL:", message[:180])
        self.assertNotIn(_SIGNUP, message[:180])
        self.assertIn(_PREAMBLE_WORD, message[:180])
        self.assertGreater(message.count(_PREAMBLE_WORD), 1)
        self.assertTrue(message.endswith(_END_WORD))
        self.assertEqual(message[message.rfind(" ") + 1 :], _END_WORD)
        for ch in ".!?":
            self.assertNotIn(ch, message)
        tail = message[message.find("GOAL:") :]
        self.assertEqual(tail, sentence)
        self.assertEqual(tail.find(_END_WORD), 184)
        self.assertNotIn(_END_WORD, tail[:180])
        self.assertEqual(tail[:180].count(_MID_WORD), 18)
        self.assertEqual(sentence.count(_MID_WORD), 19)
        self.assertNotIn(_PREAMBLE_WORD, tail)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": message}
        self.assertEqual(messages[0]["content"], GOAL)
        self.assertEqual(messages[0]["role"], "user")
        flat = message.replace("\n", " ").strip()
        self.assertEqual(flat, message)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        self.assertLess(goal_at, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        spent = header_tokens
        accepted = []
        skipped = []
        room = None
        for index, row in enumerate(messages[:older_count]):
            role = row.get("role") or "user"
            raw = str(row.get("content") or "").replace("\n", " ").strip()
            if not raw:
                continue
            if index == goal_at:
                room = summary_budget - spent
                break
            line = _older_summary_line(role, raw, room=summary_budget - spent)
            cost = estimate_tokens(line)
            if spent + cost <= summary_budget:
                spent += cost
                accepted.append((index, cost, line))
            else:
                skipped.append((index, cost))
        self.assertIsNotNone(room)
        self.assertEqual([item[0] for item in accepted], [0])
        login_line = accepted[0][2]
        login_tokens = accepted[0][1]
        self.assertEqual(login_line, f"- user: {GOAL}")
        self.assertEqual(spent, header_tokens + login_tokens)
        self.assertEqual(room, summary_budget - spent)
        self.assertEqual(len(skipped), goal_at - 1)
        self.assertEqual(sorted(cost for _index, cost in skipped), [63, 63, 63, 63, 65, 65, 65, 65])
        self.assertTrue(all(cost > room for _index, cost in skipped))
        clipped = _clip_goal_sentence_ends(sentence, 180)
        clip_line = f"- user: {clipped}"
        wide_line = f"- user: {tail[:180]}"
        whole_line = f"- user: {sentence}"
        self.assertEqual(len(clipped), 180)
        self.assertEqual(clipped.count(_MID_WORD), 17)
        self.assertTrue(clipped.startswith("GOAL:"))
        self.assertTrue(clipped.endswith(_END_WORD))
        self.assertNotIn(_END_WORD, wide_line)
        self.assertIn(_SIGNUP, clipped)
        clip_tokens = estimate_tokens(clip_line)
        wide_tokens = estimate_tokens(wide_line)
        whole_tokens = estimate_tokens(whole_line)
        counts = (
            f"header={header_tokens} login={login_tokens} clip={clip_tokens} "
            f"wide={wide_tokens} whole={whole_tokens} latest={latest_tokens} "
            f"budget={summary_budget} room={room} skipped={len(skipped)}"
        )
        self.assertEqual(
            (
                header_tokens,
                login_tokens,
                clip_tokens,
                wide_tokens,
                whole_tokens,
                latest_tokens,
                summary_budget,
                room,
            ),
            (16, 13, 63, 63, 67, 8, 80, 51),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertGreater(clip_tokens, room, counts)
        self.assertGreater(wide_tokens, room, counts)
        self.assertGreater(whole_tokens, room, counts)
        self.assertEqual(header_tokens + login_tokens + room, summary_budget, counts)
        core = sentence.rstrip()
        space = core.rfind(" ")
        self.assertGreater(space, 0)
        last_word = core[space + 1 :]
        self.assertEqual(last_word, _END_WORD)
        best_limit = None
        best_clip = None
        for limit in range(179, 0, -1):
            shorter = _clip_goal_sentence_ends(sentence, limit)
            if (
                shorter.startswith("GOAL:")
                and shorter.endswith(last_word)
                and estimate_tokens(f"- user: {shorter}") <= room
            ):
                best_limit = limit
                best_clip = shorter
                break
        self.assertEqual(best_limit, 145, counts)
        self.assertEqual(len(best_clip), 145)
        self.assertEqual(best_clip.count(_MID_WORD), 13)
        self.assertLess(best_clip.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(len(best_clip), 180)
        self.assertLess(len(best_clip), len(sentence))
        self.assertLess(len(best_clip), len(clipped))
        self.assertTrue(best_clip.startswith("GOAL:"))
        self.assertTrue(best_clip.endswith(_END_WORD))
        self.assertIn(_SIGNUP, best_clip)
        self.assertNotIn(_PREAMBLE_WORD, best_clip)
        fitted_line = f"- user: {best_clip}"
        fitted_tokens = estimate_tokens(fitted_line)
        self.assertEqual(fitted_tokens, 51, counts)
        self.assertLessEqual(fitted_tokens, room, counts)
        self.assertEqual(header_tokens + login_tokens + fitted_tokens, summary_budget, counts)
        next_clip = _clip_goal_sentence_ends(sentence, best_limit + 1)
        self.assertGreater(estimate_tokens(f"- user: {next_clip}"), room, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(
            _END_WORD,
            text,
            f"endword absent before a shorter clip keeps the end; "
            f"login={GOAL in text} assertion={ASSERTION in text} "
            f"signup={_SIGNUP in text} preamble={_PREAMBLE_WORD in text}",
        )
        self.assertIn(_SIGNUP, text)
        self.assertNotIn(_PREAMBLE_WORD, text)
        self.assertLess(text.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(text.find(GOAL), text.find(_SIGNUP))
        self.assertLess(text.find(_SIGNUP), text.find(_END_WORD))
        self.assertLess(text.find(_END_WORD), text.find("older lines omitted"))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [login_line, fitted_line])
        body = kept[1][len("- user: ") :]
        self.assertEqual(body, best_clip)
        self.assertLess(len(body), 180)
        self.assertLess(len(body), len(clipped))
        self.assertLess(len(body), len(sentence))
        self.assertTrue(body.startswith("GOAL:"))
        self.assertTrue(body.endswith(_END_WORD))
        self.assertIn(_SIGNUP, body)
        self.assertIn(_END_WORD, body)
        self.assertNotIn(_PREAMBLE_WORD, body)
        self.assertEqual(body.count(_MID_WORD), 13)
        self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLessEqual(estimate_tokens(kept[1]), room)
        self.assertLessEqual(
            header_tokens + login_tokens + estimate_tokens(kept[1]),
            summary_budget,
        )

    def test_a_later_goal_word_stays_when_the_earlier_clip_leaves_no_room(self):
        """An earlier end-keeping clip that fills the budget still leaves the next last word."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(GOAL, "GOAL: keep the login bug fixed")
        self.assertEqual(_SIGNUP, "GOAL: keep the signup bug fixed")
        self.assertNotEqual(_END_WORD, _LAST_WORD)
        self.assertNotEqual(_MID_WORD, _END_WORD)
        self.assertNotEqual(_MID_WORD, _LAST_WORD)
        self.assertNotIn(_LAST_WORD, _END_WORD)
        self.assertNotIn(_END_WORD, _LAST_WORD)
        self.assertNotIn(_PREAMBLE_WORD, GOAL)
        self.assertNotIn(_PREAMBLE_WORD, _SIGNUP)
        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertEqual(len(preamble), 207)
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        login_opening = f"{GOAL} "
        self.assertEqual(login_opening, "GOAL: keep the login bug fixed ")
        self.assertEqual(len(login_opening), 31)
        signup_opening = f"{_SIGNUP} "
        self.assertEqual(signup_opening, "GOAL: keep the signup bug fixed ")
        self.assertEqual(len(signup_opening), 32)
        mids = f"{_MID_WORD} " * 19
        self.assertEqual(len(mids), 152)
        self.assertEqual(mids.count(_MID_WORD), 19)
        login_sentence = login_opening + mids + _END_WORD
        signup_sentence = signup_opening + mids + _LAST_WORD
        self.assertEqual(len(login_sentence), 190)
        self.assertEqual(len(signup_sentence), 192)
        self.assertGreater(len(login_sentence), 180)
        self.assertGreater(len(signup_sentence), 180)
        self.assertEqual(login_sentence.count(_MID_WORD), 19)
        self.assertEqual(signup_sentence.count(_MID_WORD), 19)
        login_message = f"{preamble} {login_sentence}"
        signup_message = f"{preamble} {signup_sentence}"
        self.assertEqual(len(login_message), 398)
        self.assertEqual(len(signup_message), 400)
        self.assertEqual(login_message.find("GOAL:"), 208)
        self.assertEqual(signup_message.find("GOAL:"), 208)
        self.assertNotIn("GOAL:", login_message[:180])
        self.assertNotIn("GOAL:", signup_message[:180])
        self.assertNotIn(GOAL, login_message[:180])
        self.assertNotIn(_SIGNUP, signup_message[:180])
        self.assertIn(_PREAMBLE_WORD, login_message[:180])
        self.assertIn(_PREAMBLE_WORD, signup_message[:180])
        self.assertGreater(login_message.count(_PREAMBLE_WORD), 1)
        self.assertGreater(signup_message.count(_PREAMBLE_WORD), 1)
        self.assertTrue(login_message.endswith(_END_WORD))
        self.assertTrue(signup_message.endswith(_LAST_WORD))
        self.assertEqual(login_message[login_message.rfind(" ") + 1 :], _END_WORD)
        self.assertEqual(signup_message[signup_message.rfind(" ") + 1 :], _LAST_WORD)
        for message in (login_message, signup_message):
            for ch in ".!?":
                self.assertNotIn(ch, message)
        login_tail = login_message[login_message.find("GOAL:") :]
        signup_tail = signup_message[signup_message.find("GOAL:") :]
        self.assertEqual(login_tail, login_sentence)
        self.assertEqual(signup_tail, signup_sentence)
        self.assertEqual(login_tail.find(_END_WORD), 183)
        self.assertEqual(signup_tail.find(_LAST_WORD), 184)
        self.assertNotIn(_END_WORD, login_tail[:180])
        self.assertNotIn(_LAST_WORD, signup_tail[:180])
        self.assertNotIn(_PREAMBLE_WORD, login_tail)
        self.assertNotIn(_PREAMBLE_WORD, signup_tail)
        self.assertEqual(login_tail[:180].count(_MID_WORD), 18)
        self.assertEqual(signup_tail[:180].count(_MID_WORD), 18)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[0] = {"role": "user", "content": login_message}
        messages[goal_at] = {"role": "user", "content": signup_message}
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[goal_at]["role"], "user")
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        self.assertLess(goal_at, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        login_clip = _clip_goal_sentence_ends(login_sentence, 180)
        login_clip_line = f"- user: {login_clip}"
        self.assertEqual(len(login_clip), 180)
        self.assertEqual(login_clip.count(_MID_WORD), 17)
        self.assertLess(login_clip.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertTrue(login_clip.startswith("GOAL:"))
        self.assertTrue(login_clip.endswith(_END_WORD))
        self.assertIn(GOAL, login_clip)
        spent = header_tokens
        accepted = []
        skipped = []
        room = None
        for index, row in enumerate(messages[:older_count]):
            role = row.get("role") or "user"
            raw = str(row.get("content") or "").replace("\n", " ").strip()
            if not raw:
                continue
            if index == goal_at:
                room = summary_budget - spent
                break
            line = _older_summary_line(role, raw, room=summary_budget - spent)
            cost = estimate_tokens(line)
            if spent + cost <= summary_budget:
                spent += cost
                accepted.append((index, cost, line))
            else:
                skipped.append((index, cost))
        self.assertIsNotNone(room)
        self.assertEqual([item[0] for item in accepted], [0])
        self.assertEqual(accepted[0][2], login_clip_line)
        self.assertEqual(accepted[0][1], estimate_tokens(login_clip_line))
        self.assertEqual(spent, header_tokens + accepted[0][1])
        self.assertEqual(room, summary_budget - spent)
        self.assertEqual(len(skipped), goal_at - 1)
        self.assertEqual(sorted(cost for _index, cost in skipped), [63, 63, 63, 63, 65, 65, 65, 65])
        self.assertTrue(all(cost > room for _index, cost in skipped))
        wide_signup = f"- user: {signup_tail[:180]}"
        whole_signup = f"- user: {signup_sentence}"
        room_line = _older_summary_line("user", signup_message, room=room)
        counts = (
            f"header={header_tokens} clip={accepted[0][1]} latest={latest_tokens} "
            f"budget={summary_budget} room={room} whole={estimate_tokens(whole_signup)} "
            f"wide={estimate_tokens(wide_signup)}"
        )
        self.assertEqual(
            (header_tokens, accepted[0][1], latest_tokens, summary_budget, room),
            (16, 63, 8, 80, 1),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertEqual(header_tokens + accepted[0][1], 79, counts)
        self.assertEqual(estimate_tokens("- user: "), 3, counts)
        self.assertGreater(estimate_tokens("- user: "), room, counts)
        self.assertEqual(estimate_tokens("- user: GOAL:"), 5, counts)
        self.assertGreater(estimate_tokens("- user: GOAL:"), room, counts)
        self.assertEqual(estimate_tokens(f"- user: GOAL: {_LAST_WORD}"), 8, counts)
        self.assertGreater(estimate_tokens(f"- user: GOAL: {_LAST_WORD}"), room, counts)
        self.assertGreater(estimate_tokens(login_clip_line), room, counts)
        self.assertGreater(estimate_tokens(wide_signup), room, counts)
        self.assertGreater(estimate_tokens(whole_signup), room, counts)
        self.assertEqual(room_line, whole_signup, counts)
        self.assertIn(_LAST_WORD, room_line)
        self.assertIn(_SIGNUP, room_line)
        self.assertGreater(len(signup_sentence), 180)
        self.assertNotIn(_PREAMBLE_WORD, room_line)
        best_earlier = None
        best_later = None
        for limit in range(len(login_clip) - 1, 0, -1):
            shorter = _clip_goal_sentence_ends(login_clip, limit)
            if not (
                shorter.startswith("GOAL:")
                and shorter.endswith(_END_WORD)
                and len(shorter) < len(login_clip)
            ):
                continue
            cost = estimate_tokens(f"- user: {shorter}")
            if header_tokens + cost > summary_budget:
                continue
            remain = summary_budget - header_tokens - cost
            later_clip = None
            for later_limit in range(len(signup_sentence), 0, -1):
                clipped = (
                    signup_sentence
                    if len(signup_sentence) <= later_limit
                    else _clip_goal_sentence_ends(signup_sentence, later_limit)
                )
                if (
                    clipped.startswith("GOAL:")
                    and clipped.endswith(_LAST_WORD)
                    and _SIGNUP in clipped
                    and estimate_tokens(f"- user: {clipped}") <= remain
                ):
                    later_clip = clipped
                    break
            if later_clip is not None:
                best_earlier = shorter
                best_later = later_clip
                break
        self.assertIsNotNone(best_earlier, counts)
        self.assertIsNotNone(best_later, counts)
        self.assertEqual(len(best_earlier), 136, counts)
        self.assertEqual(len(best_later), 40, counts)
        self.assertEqual(estimate_tokens(f"- user: {best_earlier}"), 48, counts)
        self.assertEqual(estimate_tokens(f"- user: {best_later}"), 16, counts)
        self.assertEqual(best_earlier.count(_MID_WORD), 12, counts)
        self.assertEqual(best_later.count(_MID_WORD), 0, counts)
        self.assertLess(best_earlier.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertLess(best_later.count(_MID_WORD), signup_sentence.count(_MID_WORD))
        self.assertLess(len(best_earlier), 180)
        self.assertLess(len(best_later), 180)
        self.assertTrue(best_earlier.startswith("GOAL:"))
        self.assertTrue(best_earlier.endswith(_END_WORD))
        self.assertTrue(best_later.startswith("GOAL:"))
        self.assertTrue(best_later.endswith(_LAST_WORD))
        self.assertIn(GOAL, best_earlier)
        self.assertIn(_SIGNUP, best_later)
        self.assertNotIn(_PREAMBLE_WORD, best_earlier)
        self.assertNotIn(_PREAMBLE_WORD, best_later)
        self.assertNotIn(_LAST_WORD, best_earlier)
        self.assertNotIn(_END_WORD, best_later)
        self.assertEqual(
            header_tokens
            + estimate_tokens(f"- user: {best_earlier}")
            + estimate_tokens(f"- user: {best_later}"),
            summary_budget,
            counts,
        )
        next_earlier = _clip_goal_sentence_ends(login_clip, 137)
        self.assertGreater(estimate_tokens(f"- user: {next_earlier}"), 48, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(_END_WORD, text)
        self.assertIn(
            _LAST_WORD,
            text,
            f"lastword absent before the earlier end clip shrinks; "
            f"endword={_END_WORD in text} login={GOAL in text} "
            f"signup={_SIGNUP in text} preamble={_PREAMBLE_WORD in text}",
        )
        self.assertIn(_SIGNUP, text)
        self.assertNotIn(_PREAMBLE_WORD, text)
        self.assertNotIn(_MIDDLE, text)
        self.assertLess(text.find(GOAL), text.find(_SIGNUP))
        self.assertLess(text.find(_END_WORD), text.find(_LAST_WORD))
        self.assertLess(text.find(_LAST_WORD), text.find("older lines omitted"))
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [f"- user: {best_earlier}", f"- user: {best_later}"])
        earlier_body = kept[0][len("- user: ") :]
        later_body = kept[1][len("- user: ") :]
        self.assertEqual(earlier_body, best_earlier)
        self.assertEqual(later_body, best_later)
        self.assertTrue(earlier_body.startswith("GOAL:"))
        self.assertTrue(earlier_body.endswith(_END_WORD))
        self.assertTrue(later_body.startswith("GOAL:"))
        self.assertTrue(later_body.endswith(_LAST_WORD))
        self.assertIn(GOAL, earlier_body)
        self.assertIn(_SIGNUP, later_body)
        self.assertNotIn(_PREAMBLE_WORD, earlier_body)
        self.assertNotIn(_PREAMBLE_WORD, later_body)
        self.assertLess(earlier_body.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertLess(later_body.count(_MID_WORD), signup_sentence.count(_MID_WORD))
        self.assertLess(len(earlier_body), len(login_clip))
        self.assertLessEqual(
            header_tokens + estimate_tokens(kept[0]) + estimate_tokens(kept[1]),
            summary_budget,
        )

    def test_a_later_goal_word_stays_when_its_opening_does_not_fit_beside_the_shortest_body(self):
        """A distinct later opening that cannot fit beside the shortest earlier body still keeps its last word."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(GOAL, "GOAL: keep the login bug fixed")
        self.assertNotEqual(_END_WORD, _LAST_WORD)
        self.assertNotEqual(_MID_WORD, _END_WORD)
        self.assertNotEqual(_MID_WORD, _LAST_WORD)
        self.assertNotEqual(_MID_MARK, _LAST_WORD)
        self.assertNotEqual(_MID_MARK, _END_WORD)
        self.assertNotIn(_LAST_WORD, _END_WORD)
        self.assertNotIn(_END_WORD, _LAST_WORD)
        self.assertNotIn(_MID_MARK, GOAL)
        self.assertNotIn(_PREAMBLE_WORD, GOAL)
        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertEqual(len(preamble), 207)
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        login_opening = f"{GOAL} "
        self.assertEqual(login_opening, "GOAL: keep the login bug fixed ")
        self.assertEqual(len(login_opening), 31)
        mids = f"{_MID_WORD} " * 19
        self.assertEqual(len(mids), 152)
        self.assertEqual(mids.count(_MID_WORD), 19)
        login_sentence = login_opening + mids + _END_WORD
        self.assertEqual(len(login_sentence), 190)
        self.assertGreater(len(login_sentence), 180)
        front = [f"W{index:03d}" for index in range(16)]
        back = [f"W{index:03d}" for index in range(16, 34)]
        later_words = ["GOAL:", *front, _MID_MARK, *back, _LAST_WORD]
        self.assertEqual(len(later_words), len(set(later_words)))
        self.assertEqual(later_words[0], "GOAL:")
        self.assertEqual(later_words[-1], _LAST_WORD)
        self.assertIn(_MID_MARK, later_words)
        self.assertNotEqual(later_words[0], _MID_MARK)
        self.assertNotEqual(later_words[-1], _MID_MARK)
        self.assertGreater(later_words.index(_MID_MARK), 1)
        self.assertLess(later_words.index(_MID_MARK), len(later_words) - 2)
        sentence = " ".join(later_words)
        self.assertEqual(len(sentence), 192)
        self.assertGreater(len(sentence), 180)
        self.assertTrue(sentence.startswith("GOAL:"))
        self.assertTrue(sentence.endswith(_LAST_WORD))
        for ch in ".!?":
            self.assertNotIn(ch, sentence)
        opening = _goal_opening_text(sentence)
        self.assertEqual(opening, " ".join(later_words[:-1]))
        self.assertEqual(len(opening), 183)
        self.assertNotEqual(opening.split(" ")[0], _MID_MARK)
        self.assertNotEqual(opening.split(" ")[-1], _MID_MARK)
        self.assertIn(_MID_MARK, opening)
        self.assertNotIn(_LAST_WORD, opening)
        login_message = f"{preamble} {login_sentence}"
        later_message = f"{preamble} {sentence}"
        self.assertEqual(len(login_message), 398)
        self.assertEqual(len(later_message), 400)
        self.assertEqual(login_message.find("GOAL:"), 208)
        self.assertEqual(later_message.find("GOAL:"), 208)
        self.assertNotIn("GOAL:", login_message[:180])
        self.assertNotIn("GOAL:", later_message[:180])
        self.assertNotIn(GOAL, login_message[:180])
        self.assertIn(_PREAMBLE_WORD, login_message[:180])
        self.assertIn(_PREAMBLE_WORD, later_message[:180])
        self.assertGreater(login_message.count(_PREAMBLE_WORD), 1)
        self.assertGreater(later_message.count(_PREAMBLE_WORD), 1)
        self.assertTrue(login_message.endswith(_END_WORD))
        self.assertTrue(later_message.endswith(_LAST_WORD))
        for message in (login_message, later_message):
            for ch in ".!?":
                self.assertNotIn(ch, message)
        login_tail = login_message[login_message.find("GOAL:") :]
        later_tail = later_message[later_message.find("GOAL:") :]
        self.assertEqual(login_tail, login_sentence)
        self.assertEqual(later_tail, sentence)
        self.assertEqual(login_tail.find(_END_WORD), 183)
        self.assertEqual(later_tail.find(_LAST_WORD), 184)
        self.assertNotIn(_END_WORD, login_tail[:180])
        self.assertNotIn(_LAST_WORD, later_tail[:180])
        self.assertNotIn(_PREAMBLE_WORD, login_tail)
        self.assertNotIn(_PREAMBLE_WORD, later_tail)
        self.assertIn(_MID_MARK, later_tail[:180])
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[0] = {"role": "user", "content": login_message}
        messages[goal_at] = {"role": "user", "content": later_message}
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[goal_at]["role"], "user")
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        self.assertLess(goal_at, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        login_clip = _clip_goal_sentence_ends(login_sentence, 180)
        login_clip_line = f"- user: {login_clip}"
        self.assertEqual(len(login_clip), 180)
        self.assertEqual(login_clip.count(_MID_WORD), 17)
        self.assertLess(login_clip.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertTrue(login_clip.startswith("GOAL:"))
        self.assertTrue(login_clip.endswith(_END_WORD))
        self.assertIn(GOAL, login_clip)
        spent = header_tokens
        accepted = []
        skipped = []
        room = None
        for index, row in enumerate(messages[:older_count]):
            role = row.get("role") or "user"
            raw = str(row.get("content") or "").replace("\n", " ").strip()
            if not raw:
                continue
            if index == goal_at:
                room = summary_budget - spent
                break
            line = _older_summary_line(role, raw, room=summary_budget - spent)
            cost = estimate_tokens(line)
            if spent + cost <= summary_budget:
                spent += cost
                accepted.append((index, cost, line))
            else:
                skipped.append((index, cost))
        self.assertIsNotNone(room)
        self.assertEqual([item[0] for item in accepted], [0])
        self.assertEqual(accepted[0][2], login_clip_line)
        self.assertEqual(accepted[0][1], estimate_tokens(login_clip_line))
        self.assertEqual(spent, header_tokens + accepted[0][1])
        self.assertEqual(room, summary_budget - spent)
        self.assertEqual(len(skipped), goal_at - 1)
        self.assertEqual(sorted(cost for _index, cost in skipped), [63, 63, 63, 63, 65, 65, 65, 65])
        self.assertTrue(all(cost > room for _index, cost in skipped))
        room_line = _older_summary_line("user", later_message, room=room)
        counts = (
            f"header={header_tokens} clip={accepted[0][1]} latest={latest_tokens} "
            f"budget={summary_budget} room={room}"
        )
        self.assertEqual(
            (header_tokens, accepted[0][1], latest_tokens, summary_budget, room),
            (16, 63, 8, 80, 1),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertEqual(header_tokens + accepted[0][1], 79, counts)
        self.assertEqual(estimate_tokens("- user: "), 3, counts)
        self.assertGreater(estimate_tokens("- user: "), room, counts)
        self.assertEqual(estimate_tokens("- user: GOAL:"), 5, counts)
        self.assertGreater(estimate_tokens("- user: GOAL:"), room, counts)
        self.assertEqual(estimate_tokens(f"- user: GOAL: {_LAST_WORD}"), 8, counts)
        self.assertGreater(estimate_tokens(f"- user: GOAL: {_LAST_WORD}"), room, counts)
        self.assertEqual(room_line, f"- user: {sentence}", counts)
        self.assertIn(_LAST_WORD, room_line)
        self.assertIn(_MID_MARK, room_line)
        self.assertGreater(estimate_tokens(room_line), room, counts)
        shortest = None
        for limit in range(1, len(login_clip)):
            shorter = _clip_goal_sentence_ends(login_clip, limit)
            if (
                shorter.startswith("GOAL:")
                and shorter.endswith(_END_WORD)
                and len(shorter) < len(login_clip)
                and (shortest is None or len(shorter) < len(shortest))
            ):
                shortest = shorter
        self.assertEqual(shortest, f"GOAL: {_END_WORD}")
        self.assertEqual(len(shortest), 13)
        shortest_tokens = estimate_tokens(f"- user: {shortest}")
        beside = summary_budget - header_tokens - shortest_tokens
        opening_tokens = estimate_tokens(opening)
        opening_line_tokens = estimate_tokens(f"- user: {opening}")
        counts = (
            f"shortest={shortest_tokens} beside={beside} opening={opening_tokens} "
            f"opening_line={opening_line_tokens} budget={summary_budget}"
        )
        self.assertEqual(shortest_tokens, 7, counts)
        self.assertEqual(beside, 57, counts)
        self.assertEqual(opening_tokens, 61, counts)
        self.assertEqual(opening_line_tokens, 64, counts)
        self.assertGreater(opening_tokens, beside, counts)
        self.assertGreater(opening_line_tokens, beside, counts)
        wide_later = _clip_goal_sentence_ends(sentence, 180)
        self.assertEqual(len(wide_later), 180)
        self.assertIn(_MID_MARK, wide_later)
        self.assertGreater(estimate_tokens(f"- user: {wide_later}"), beside, counts)
        best_earlier = None
        best_later = None
        for limit in range(len(login_clip) - 1, 0, -1):
            shorter = _clip_goal_sentence_ends(login_clip, limit)
            if not (
                shorter.startswith("GOAL:")
                and shorter.endswith(_END_WORD)
                and len(shorter) < len(login_clip)
            ):
                continue
            cost = estimate_tokens(f"- user: {shorter}")
            if header_tokens + cost > summary_budget:
                continue
            remain = summary_budget - header_tokens - cost
            later_clip = None
            for later_limit in range(len(sentence), 0, -1):
                clipped = (
                    sentence
                    if len(sentence) <= later_limit
                    else _clip_goal_sentence_ends(sentence, later_limit)
                )
                if (
                    clipped.startswith("GOAL:")
                    and clipped.endswith(_LAST_WORD)
                    and estimate_tokens(f"- user: {clipped}") <= remain
                ):
                    later_clip = clipped
                    break
            if later_clip is not None:
                best_earlier = shorter
                best_later = later_clip
                break
        self.assertIsNotNone(best_earlier, counts)
        self.assertIsNotNone(best_later, counts)
        self.assertEqual(len(best_earlier), 160, counts)
        self.assertEqual(best_earlier.count(_MID_WORD), 15, counts)
        self.assertLess(best_earlier.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertEqual(estimate_tokens(f"- user: {best_earlier}"), 56, counts)
        self.assertEqual(best_later, f"GOAL: W {_LAST_WORD}", counts)
        self.assertEqual(len(best_later), 16, counts)
        self.assertEqual(estimate_tokens(f"- user: {best_later}"), 8, counts)
        self.assertNotIn(opening, best_later)
        self.assertNotIn(_MID_MARK, best_later)
        self.assertNotIn(_PREAMBLE_WORD, best_earlier)
        self.assertNotIn(_PREAMBLE_WORD, best_later)
        self.assertLess(len(best_earlier), 180)
        self.assertTrue(best_earlier.startswith("GOAL:"))
        self.assertTrue(best_earlier.endswith(_END_WORD))
        self.assertTrue(best_later.startswith("GOAL:"))
        self.assertTrue(best_later.endswith(_LAST_WORD))
        self.assertIn(GOAL, best_earlier)
        self.assertNotIn(_LAST_WORD, best_earlier)
        self.assertNotIn(_END_WORD, best_later)
        self.assertEqual(
            header_tokens
            + estimate_tokens(f"- user: {best_earlier}")
            + estimate_tokens(f"- user: {best_later}"),
            summary_budget,
            counts,
        )
        longer_earlier = _clip_goal_sentence_ends(login_clip, 161)
        self.assertEqual(estimate_tokens(f"- user: {longer_earlier}"), 57, counts)
        self.assertLess(summary_budget - header_tokens - 57, 8, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(_END_WORD, text)
        self.assertIn(
            _LAST_WORD,
            text,
            f"lastword absent before a distinct opening can drop its middle; "
            f"endword={_END_WORD in text} login={GOAL in text} "
            f"midmark={_MID_MARK in text} preamble={_PREAMBLE_WORD in text}",
        )
        self.assertNotIn(_MID_MARK, text)
        self.assertNotIn(_PREAMBLE_WORD, text)
        self.assertNotIn(_MIDDLE, text)
        self.assertLess(text.find(GOAL), text.find(_LAST_WORD))
        self.assertLess(text.find(_END_WORD), text.find(_LAST_WORD))
        self.assertLess(text.find(_LAST_WORD), text.find("older lines omitted"))
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [f"- user: {best_earlier}", f"- user: {best_later}"])
        earlier_body = kept[0][len("- user: ") :]
        later_body = kept[1][len("- user: ") :]
        self.assertEqual(earlier_body, best_earlier)
        self.assertEqual(later_body, best_later)
        self.assertLess(len(earlier_body), 180)
        self.assertTrue(earlier_body.startswith("GOAL:"))
        self.assertTrue(earlier_body.endswith(_END_WORD))
        self.assertTrue(later_body.startswith("GOAL:"))
        self.assertTrue(later_body.endswith(_LAST_WORD))
        self.assertIn(GOAL, earlier_body)
        self.assertNotIn(_MID_MARK, earlier_body)
        self.assertNotIn(_MID_MARK, later_body)
        self.assertNotIn(_PREAMBLE_WORD, earlier_body)
        self.assertNotIn(_PREAMBLE_WORD, later_body)
        self.assertLess(earlier_body.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertLessEqual(
            header_tokens + estimate_tokens(kept[0]) + estimate_tokens(kept[1]),
            summary_budget,
        )

    def test_a_later_long_last_word_keeps_a_tail_when_the_whole_word_does_not_fit(self):
        """A last word longer than the room beside the shortest earlier body keeps a tail."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(GOAL, "GOAL: keep the login bug fixed")
        self.assertNotEqual(_END_WORD, _TAIL_WORD)
        self.assertNotEqual(_HEAD_WORD, _TAIL_WORD)
        self.assertNotEqual(_HEAD_WORD, _END_WORD)
        self.assertNotEqual(_MID_WORD, _END_WORD)
        self.assertNotIn(_TAIL_WORD, _END_WORD)
        self.assertNotIn(_END_WORD, _TAIL_WORD)
        self.assertNotIn(_HEAD_WORD, _TAIL_WORD)
        self.assertNotIn(_TAIL_WORD, _HEAD_WORD)
        self.assertNotIn(_HEAD_WORD, GOAL)
        self.assertNotIn(_TAIL_WORD, GOAL)
        self.assertNotIn(_PREAMBLE_WORD, GOAL)
        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertEqual(len(preamble), 207)
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        login_opening = f"{GOAL} "
        self.assertEqual(login_opening, "GOAL: keep the login bug fixed ")
        self.assertEqual(len(login_opening), 31)
        mids = f"{_MID_WORD} " * 19
        self.assertEqual(len(mids), 152)
        self.assertEqual(mids.count(_MID_WORD), 19)
        login_sentence = login_opening + mids + _END_WORD
        self.assertEqual(len(login_sentence), 190)
        self.assertGreater(len(login_sentence), 180)
        login_message = f"{preamble} {login_sentence}"
        self.assertEqual(len(login_message), 398)
        self.assertEqual(login_message.find("GOAL:"), 208)
        self.assertNotIn("GOAL:", login_message[:180])
        self.assertNotIn(GOAL, login_message[:180])
        self.assertIn(_PREAMBLE_WORD, login_message[:180])
        self.assertGreater(login_message.count(_PREAMBLE_WORD), 1)
        self.assertTrue(login_message.endswith(_END_WORD))
        self.assertEqual(login_message[login_message.rfind(" ") + 1 :], _END_WORD)
        for ch in ".!?":
            self.assertNotIn(ch, login_message)
        login_tail = login_message[login_message.find("GOAL:") :]
        self.assertEqual(login_tail, login_sentence)
        self.assertEqual(login_tail.find(_END_WORD), 183)
        self.assertNotIn(_END_WORD, login_tail[:180])
        self.assertNotIn(_PREAMBLE_WORD, login_tail)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        self.assertLess(goal_at, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        login_clip = _clip_goal_sentence_ends(login_sentence, 180)
        login_clip_line = f"- user: {login_clip}"
        self.assertEqual(len(login_clip), 180)
        self.assertEqual(login_clip.count(_MID_WORD), 17)
        self.assertLess(login_clip.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertTrue(login_clip.startswith("GOAL:"))
        self.assertTrue(login_clip.endswith(_END_WORD))
        self.assertIn(GOAL, login_clip)
        messages[0] = {"role": "user", "content": login_message}
        spent = header_tokens
        accepted = []
        skipped = []
        room = None
        for index, row in enumerate(messages[:older_count]):
            role = row.get("role") or "user"
            raw = str(row.get("content") or "").replace("\n", " ").strip()
            if not raw:
                continue
            if index == goal_at:
                room = summary_budget - spent
                break
            line = _older_summary_line(role, raw, room=summary_budget - spent)
            cost = estimate_tokens(line)
            if spent + cost <= summary_budget:
                spent += cost
                accepted.append((index, cost, line))
            else:
                skipped.append((index, cost))
        self.assertIsNotNone(room)
        self.assertEqual([item[0] for item in accepted], [0])
        self.assertEqual(accepted[0][2], login_clip_line)
        self.assertEqual(accepted[0][1], estimate_tokens(login_clip_line))
        self.assertEqual(spent, header_tokens + accepted[0][1])
        self.assertEqual(room, summary_budget - spent)
        self.assertEqual(len(skipped), goal_at - 1)
        self.assertEqual(sorted(cost for _index, cost in skipped), [63, 63, 63, 63, 65, 65, 65, 65])
        self.assertTrue(all(cost > room for _index, cost in skipped))
        counts = (
            f"header={header_tokens} clip={accepted[0][1]} latest={latest_tokens} "
            f"budget={summary_budget} room={room}"
        )
        self.assertEqual(
            (header_tokens, accepted[0][1], latest_tokens, summary_budget, room),
            (16, 63, 8, 80, 1),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertEqual(header_tokens + accepted[0][1], 79, counts)
        self.assertEqual(estimate_tokens("- user: GOAL:"), 5, counts)
        self.assertGreater(estimate_tokens("- user: GOAL:"), room, counts)
        shortest = None
        for limit in range(1, len(login_clip)):
            shorter = _clip_goal_sentence_ends(login_clip, limit)
            if (
                shorter.startswith("GOAL:")
                and shorter.endswith(_END_WORD)
                and len(shorter) < len(login_clip)
                and (shortest is None or len(shorter) < len(shortest))
            ):
                shortest = shorter
        self.assertEqual(shortest, f"GOAL: {_END_WORD}")
        self.assertEqual(len(shortest), 13)
        shortest_tokens = estimate_tokens(f"- user: {shortest}")
        beside = summary_budget - header_tokens - shortest_tokens
        self.assertEqual(shortest_tokens, 7, f"shortest={shortest_tokens} beside={beside}")
        self.assertEqual(beside, 57, f"shortest={shortest_tokens} beside={beside}")
        fitted = 0
        for size in range(1, 400):
            if estimate_tokens("- user: GOAL: " + ("z" * size)) <= beside:
                fitted = size
            else:
                break
        self.assertGreater(fitted, len(_TAIL_WORD))
        word = _HEAD_WORD + ("z" * (fitted - len(_TAIL_WORD))) + _TAIL_WORD
        self.assertTrue(word.startswith(_HEAD_WORD))
        self.assertTrue(word.endswith(_TAIL_WORD))
        self.assertGreater(len(word), len(_HEAD_WORD) + len(_TAIL_WORD))
        self.assertNotIn(" ", word)
        self.assertEqual(len(word), fitted + len(_HEAD_WORD))
        sentence = f"GOAL: {word}"
        self.assertEqual(sentence.split(" "), ["GOAL:", word])
        self.assertEqual(_goal_opening_text(sentence), "GOAL:")
        for ch in ".!?":
            self.assertNotIn(ch, sentence)
        full_line = f"- user: {sentence}"
        full_tokens = estimate_tokens(full_line)
        self.assertGreater(full_tokens, beside, f"full={full_tokens} beside={beside}")
        longest_suffix = word[-fitted:]
        self.assertEqual(len(longest_suffix), fitted)
        self.assertTrue(longest_suffix.endswith(_TAIL_WORD))
        self.assertNotIn(_HEAD_WORD, longest_suffix)
        self.assertLessEqual(estimate_tokens(f"- user: GOAL: {longest_suffix}"), beside)
        self.assertGreater(
            estimate_tokens(f"- user: GOAL: {longest_suffix}z"),
            beside,
        )
        tail_only = f"GOAL: {_TAIL_WORD}"
        self.assertLessEqual(estimate_tokens(f"- user: {tail_only}"), beside)
        self.assertNotIn(_HEAD_WORD, _TAIL_WORD)
        later_message = f"{preamble} {sentence}"
        self.assertEqual(later_message.find("GOAL:"), 208)
        self.assertNotIn("GOAL:", later_message[:180])
        self.assertIn(_PREAMBLE_WORD, later_message[:180])
        self.assertGreater(later_message.count(_PREAMBLE_WORD), 1)
        self.assertTrue(later_message.endswith(_TAIL_WORD))
        self.assertEqual(later_message[later_message.rfind(" ") + 1 :], word)
        for ch in ".!?":
            self.assertNotIn(ch, later_message)
        later_tail = later_message[later_message.find("GOAL:") :]
        self.assertEqual(later_tail, sentence)
        self.assertNotIn(_HEAD_WORD, later_message[:180])
        self.assertNotIn(_TAIL_WORD, later_message[:180])
        self.assertNotIn(_PREAMBLE_WORD, later_tail)
        messages[goal_at] = {"role": "user", "content": later_message}
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[goal_at]["role"], "user")

        def _tail_clip(last: str, tail_room: int) -> str | None:
            if estimate_tokens("- user: GOAL:") > tail_room:
                return None
            for size in range(len(last) - 1, 7, -1):
                suffix = last[-size:]
                clip = f"GOAL: {suffix}"
                if estimate_tokens(f"- user: {clip}") <= tail_room:
                    return clip
            return None

        self.assertIsNone(_tail_clip(word, room), counts)
        best_earlier = None
        best_later = None
        for limit in range(len(login_clip) - 1, 0, -1):
            shorter = _clip_goal_sentence_ends(login_clip, limit)
            if not (
                shorter.startswith("GOAL:")
                and shorter.endswith(_END_WORD)
                and len(shorter) < len(login_clip)
            ):
                continue
            cost = estimate_tokens(f"- user: {shorter}")
            if header_tokens + cost > summary_budget:
                continue
            remain = summary_budget - header_tokens - cost
            later_clip = _tail_clip(word, remain)
            if later_clip is None:
                continue
            if header_tokens + cost + estimate_tokens(f"- user: {later_clip}") > summary_budget:
                continue
            best_earlier = shorter
            best_later = later_clip
            break
        self.assertIsNotNone(best_earlier)
        self.assertIsNotNone(best_later)
        self.assertEqual(len(best_earlier), 160)
        self.assertEqual(best_earlier.count(_MID_WORD), 15)
        self.assertLess(best_earlier.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertEqual(estimate_tokens(f"- user: {best_earlier}"), 56)
        self.assertEqual(best_later, f"GOAL: zz{_TAIL_WORD}")
        self.assertEqual(len(best_later), 16)
        self.assertEqual(estimate_tokens(f"- user: {best_later}"), 8)
        self.assertTrue(best_later.startswith("GOAL:"))
        self.assertTrue(best_later.endswith(_TAIL_WORD))
        self.assertNotIn(_HEAD_WORD, best_later)
        self.assertNotIn(_PREAMBLE_WORD, best_earlier)
        self.assertNotIn(_PREAMBLE_WORD, best_later)
        self.assertLess(len(best_earlier), 180)
        self.assertTrue(best_earlier.startswith("GOAL:"))
        self.assertTrue(best_earlier.endswith(_END_WORD))
        self.assertIn(GOAL, best_earlier)
        self.assertNotIn(_TAIL_WORD, best_earlier)
        self.assertNotIn(_END_WORD, best_later)
        self.assertEqual(
            header_tokens
            + estimate_tokens(f"- user: {best_earlier}")
            + estimate_tokens(f"- user: {best_later}"),
            summary_budget,
        )
        longer_earlier = _clip_goal_sentence_ends(login_clip, 161)
        self.assertEqual(estimate_tokens(f"- user: {longer_earlier}"), 57)
        self.assertIsNone(_tail_clip(word, summary_budget - header_tokens - 57))
        full_tokens_all = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens_all, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens_all)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(_END_WORD, text)
        self.assertIn(
            _TAIL_WORD,
            text,
            f"tailword absent before a long last word keeps its tail; "
            f"endword={_END_WORD in text} login={GOAL in text} "
            f"headword={_HEAD_WORD in text} preamble={_PREAMBLE_WORD in text}",
        )
        self.assertNotIn(_HEAD_WORD, text)
        self.assertNotIn(_PREAMBLE_WORD, text)
        self.assertNotIn(_MIDDLE, text)
        self.assertLess(text.find(GOAL), text.find(_TAIL_WORD))
        self.assertLess(text.find(_END_WORD), text.find(_TAIL_WORD))
        self.assertLess(text.find(_TAIL_WORD), text.find("older lines omitted"))
        self.assertIn("older lines omitted", text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [f"- user: {best_earlier}", f"- user: {best_later}"])
        earlier_body = kept[0][len("- user: ") :]
        later_body = kept[1][len("- user: ") :]
        self.assertEqual(earlier_body, best_earlier)
        self.assertEqual(later_body, best_later)
        self.assertLess(len(earlier_body), 180)
        self.assertTrue(earlier_body.startswith("GOAL:"))
        self.assertTrue(earlier_body.endswith(_END_WORD))
        self.assertTrue(later_body.startswith("GOAL:"))
        self.assertTrue(later_body.endswith(_TAIL_WORD))
        self.assertIn(GOAL, earlier_body)
        self.assertNotIn(_HEAD_WORD, earlier_body)
        self.assertNotIn(_HEAD_WORD, later_body)
        self.assertNotIn(_PREAMBLE_WORD, earlier_body)
        self.assertNotIn(_PREAMBLE_WORD, later_body)
        self.assertLess(earlier_body.count(_MID_WORD), login_sentence.count(_MID_WORD))
        self.assertLessEqual(
            header_tokens + estimate_tokens(kept[0]) + estimate_tokens(kept[1]),
            summary_budget,
        )

    def test_a_later_goal_word_inside_the_cut_stays_when_the_long_clip_does_not_fit(self):
        """A later long goal that starts inside the cut keeps its last word when 180 characters do not fit."""
        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        self.assertEqual(GOAL, "GOAL: keep the login bug fixed")
        self.assertEqual(_SIGNUP, "GOAL: keep the signup bug fixed")
        self.assertNotIn(_MID_WORD, GOAL)
        self.assertNotIn(_END_WORD, GOAL)
        self.assertNotIn(_MID_WORD, _SIGNUP)
        self.assertNotIn(_END_WORD, _SIGNUP)
        self.assertNotEqual(_MID_WORD, _END_WORD)
        opening = f"{_SIGNUP} "
        self.assertEqual(opening, "GOAL: keep the signup bug fixed ")
        self.assertEqual(len(opening), 32)
        self.assertTrue(opening.endswith(" "))
        mids = f"{_MID_WORD} " * 19
        self.assertEqual(len(mids), 152)
        self.assertEqual(mids.count(_MID_WORD), 19)
        sentence = opening + mids + _END_WORD
        self.assertEqual(len(sentence), 191)
        self.assertGreater(len(sentence), 180)
        self.assertEqual(sentence.find("GOAL:"), 0)
        self.assertIn("GOAL:", sentence[:180])
        self.assertIn(_SIGNUP, sentence[:180])
        self.assertEqual(sentence.find(_END_WORD), 184)
        self.assertNotIn(_END_WORD, sentence[:180])
        self.assertEqual(sentence[:180].count(_MID_WORD), 18)
        self.assertEqual(sentence.count(_MID_WORD), 19)
        self.assertTrue(sentence.endswith(_END_WORD))
        self.assertEqual(sentence[sentence.rfind(" ") + 1 :], _END_WORD)
        for ch in ".!?":
            self.assertNotIn(ch, sentence)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        messages[goal_at] = {"role": "user", "content": sentence}
        self.assertEqual(messages[0]["content"], GOAL)
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[goal_at]["role"], "user")
        flat = sentence.replace("\n", " ").strip()
        self.assertEqual(flat, sentence)
        self.assertEqual(flat.find("GOAL:"), 0)
        self.assertNotIn(_END_WORD, flat[:180])
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        self.assertLess(goal_at, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        spent = header_tokens
        accepted = []
        skipped = []
        room = None
        for index, row in enumerate(messages[:older_count]):
            role = row.get("role") or "user"
            raw = str(row.get("content") or "").replace("\n", " ").strip()
            if not raw:
                continue
            if index == goal_at:
                room = summary_budget - spent
                break
            line = _older_summary_line(role, raw, room=summary_budget - spent)
            cost = estimate_tokens(line)
            if spent + cost <= summary_budget:
                spent += cost
                accepted.append((index, cost, line))
            else:
                skipped.append((index, cost))
        self.assertIsNotNone(room)
        self.assertEqual([item[0] for item in accepted], [0])
        login_line = accepted[0][2]
        login_tokens = accepted[0][1]
        self.assertEqual(login_line, f"- user: {GOAL}")
        self.assertEqual(spent, header_tokens + login_tokens)
        self.assertEqual(room, summary_budget - spent)
        self.assertEqual(len(skipped), goal_at - 1)
        self.assertEqual(sorted(cost for _index, cost in skipped), [63, 63, 63, 63, 65, 65, 65, 65])
        self.assertTrue(all(cost > room for _index, cost in skipped))
        clipped = _clip_goal_sentence_ends(sentence, 180)
        clip_line = f"- user: {clipped}"
        wide_line = f"- user: {sentence[:180]}"
        whole_line = f"- user: {sentence}"
        self.assertEqual(len(clipped), 180)
        self.assertEqual(clipped.count(_MID_WORD), 17)
        self.assertLess(clipped.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertTrue(clipped.startswith("GOAL:"))
        self.assertTrue(clipped.endswith(_END_WORD))
        self.assertIn(_SIGNUP, clipped)
        self.assertNotIn(_END_WORD, wide_line)
        self.assertIn(_SIGNUP, wide_line)
        clip_tokens = estimate_tokens(clip_line)
        wide_tokens = estimate_tokens(wide_line)
        whole_tokens = estimate_tokens(whole_line)
        counts = (
            f"header={header_tokens} login={login_tokens} clip={clip_tokens} "
            f"wide={wide_tokens} whole={whole_tokens} latest={latest_tokens} "
            f"budget={summary_budget} room={room} skipped={len(skipped)}"
        )
        self.assertEqual(
            (
                header_tokens,
                login_tokens,
                clip_tokens,
                wide_tokens,
                whole_tokens,
                latest_tokens,
                summary_budget,
                room,
            ),
            (16, 13, 63, 63, 67, 8, 80, 51),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertGreater(clip_tokens, room, counts)
        self.assertGreater(wide_tokens, room, counts)
        self.assertGreater(whole_tokens, room, counts)
        self.assertEqual(header_tokens + login_tokens + room, summary_budget, counts)
        core = sentence.rstrip()
        space = core.rfind(" ")
        self.assertGreater(space, 0)
        last_word = core[space + 1 :]
        self.assertEqual(last_word, _END_WORD)
        best_limit = None
        best_clip = None
        for limit in range(179, 0, -1):
            shorter = _clip_goal_sentence_ends(sentence, limit)
            if (
                shorter.startswith("GOAL:")
                and shorter.endswith(last_word)
                and estimate_tokens(f"- user: {shorter}") <= room
            ):
                best_limit = limit
                best_clip = shorter
                break
        self.assertEqual(best_limit, 145, counts)
        self.assertEqual(len(best_clip), 145)
        self.assertEqual(best_clip.count(_MID_WORD), 13)
        self.assertLess(best_clip.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(best_clip.count(_MID_WORD), clipped.count(_MID_WORD))
        self.assertLess(len(best_clip), 180)
        self.assertLess(len(best_clip), len(sentence))
        self.assertLess(len(best_clip), len(clipped))
        self.assertTrue(best_clip.startswith("GOAL:"))
        self.assertTrue(best_clip.endswith(_END_WORD))
        self.assertIn(_SIGNUP, best_clip)
        fitted_line = f"- user: {best_clip}"
        fitted_tokens = estimate_tokens(fitted_line)
        self.assertEqual(fitted_tokens, 51, counts)
        self.assertLessEqual(fitted_tokens, room, counts)
        self.assertEqual(header_tokens + login_tokens + fitted_tokens, summary_budget, counts)
        next_clip = _clip_goal_sentence_ends(sentence, best_limit + 1)
        self.assertGreater(estimate_tokens(f"- user: {next_clip}"), room, counts)
        full_tokens = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full_tokens, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full_tokens)
        self.assertIn(header, text)
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertIn(GOAL, text)
        self.assertIn(ASSERTION, text)
        self.assertIn(
            _END_WORD,
            text,
            f"endword absent before the inside cut checks the room; "
            f"login={GOAL in text} assertion={ASSERTION in text} "
            f"signup={_SIGNUP in text}",
        )
        self.assertIn(_SIGNUP, text)
        self.assertLess(text.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(text.find(GOAL), text.find(_SIGNUP))
        self.assertLess(text.find(_SIGNUP), text.find(_END_WORD))
        self.assertLess(text.find(_END_WORD), text.find("older lines omitted"))
        self.assertNotIn(_MIDDLE, text)
        self.assertIn("older lines omitted", text)
        produced = _older_summary_line("user", sentence, room=room)
        self.assertEqual(produced, fitted_line, counts)
        self.assertLessEqual(estimate_tokens(produced), room, counts)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("content") or "").startswith("Earlier conversation")
        )
        kept = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept, [login_line, fitted_line])
        body = kept[1][len("- user: ") :]
        self.assertEqual(body, best_clip)
        self.assertLess(len(body), 180)
        self.assertLess(len(body), len(clipped))
        self.assertLess(len(body), len(sentence))
        self.assertTrue(body.startswith("GOAL:"))
        self.assertTrue(body.endswith(_END_WORD))
        self.assertIn(_SIGNUP, body)
        self.assertIn(_END_WORD, body)
        self.assertEqual(body.count(_MID_WORD), 13)
        self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(body.count(_MID_WORD), clipped.count(_MID_WORD))
        self.assertLessEqual(estimate_tokens(kept[1]), room)
        self.assertLessEqual(
            header_tokens + login_tokens + estimate_tokens(kept[1]),
            summary_budget,
        )

    def test_a_goal_hidden_past_the_prefix_cut_stays_in_the_checkpoint_summary(self):
        """An older line whose first 180 characters hide GOAL: must start at that marker."""
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _clip_goal_sentence_ends, dialogue_prefix_summary

        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        self.assertNotIn(GOAL, preamble)
        first = f"{preamble} {GOAL}"
        flat = first.replace("\n", " ").strip()
        self.assertNotIn("GOAL:", flat[:180])
        self.assertNotIn(GOAL, flat[:180])
        self.assertGreater(flat.find("GOAL:"), 180)
        self.assertTrue(flat.endswith(GOAL))
        visible = "GOAL: already in the opening " + ("VISIBLEWORD " * 30) + "PASTCAP"
        self.assertIn("GOAL:", visible[:180])
        self.assertNotIn(GOAL, visible)
        self.assertNotIn("PASTCAP", visible[:180])
        self.assertGreater(len(visible), 180)
        self.assertTrue(visible.endswith("PASTCAP"))
        pairs = 25
        self.assertGreater(pairs * 2, 20)
        self.assertGreaterEqual(pairs - 1, 8)
        recent_word = "RECENTWORD"

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                for i in range(10):
                    user = first if i == 0 else f"short-user-{i}"
                    cl.append_chat_log("user", user, chat_id="short")
                    cl.append_chat_log("assistant", f"short-assistant-{i}", chat_id="short")
                short_loaded = cl.read_chat_log("short")
                short_dialogue = [
                    row
                    for row in short_loaded
                    if (row.get("role") or "") in ("user", "assistant")
                ]
                empty_summary = dialogue_prefix_summary(short_loaded)
                empty_checkpoint = cl.dialogue_prefix_for_checkpoint("short")
                for i in range(pairs):
                    if i == 0:
                        user = first
                    elif i == 1:
                        user = visible
                    else:
                        user = f"filler-{i}"
                    assistant = recent_word if i == pairs - 1 else f"assistant-{i}"
                    cl.append_chat_log("user", user, chat_id="hidden")
                    cl.append_chat_log("assistant", assistant, chat_id="hidden")
                loaded = cl.read_chat_log("hidden")
                summary = dialogue_prefix_summary(loaded)
                checkpoint = cl.dialogue_prefix_for_checkpoint("hidden")
                cl._CHAT_DATA_CACHE.clear()
                cold = cl.dialogue_prefix_for_checkpoint("hidden")
                cold_cached = len(cl._CHAT_DATA_CACHE)
            cl._CHAT_DATA_CACHE.clear()

        dialogue = [row for row in loaded if (row.get("role") or "") in ("user", "assistant")]
        self.assertEqual(len(short_dialogue), 20)
        self.assertEqual(short_dialogue[0]["content"], first)
        self.assertNotIn(GOAL, "".join(str(row.get("content") or "") for row in short_dialogue[-12:]))
        self.assertEqual(empty_summary, (0, ""))
        self.assertEqual(empty_checkpoint, (0, ""))
        self.assertEqual(len(dialogue), pairs * 2)
        self.assertGreater(len(dialogue), 20)
        self.assertEqual(dialogue[0]["role"], "user")
        self.assertEqual(dialogue[0]["content"], first)
        self.assertEqual(dialogue[2]["content"], visible)
        self.assertEqual(dialogue[-1]["role"], "assistant")
        self.assertEqual(dialogue[-1]["content"], recent_word)
        recent = dialogue[-12:]
        self.assertEqual(len(recent), 12)
        self.assertNotIn(GOAL, "".join(str(row.get("content") or "") for row in recent))
        self.assertEqual(summary[0], len(dialogue) - 12)
        self.assertEqual(summary, checkpoint)
        self.assertEqual(cold, summary)
        self.assertEqual(cold_cached, 0)
        self.assertGreater(summary[0], 0)
        self.assertNotIn(recent_word, summary[1])
        self.assertNotIn(recent_word, checkpoint[1])
        kept_visible = _clip_goal_sentence_ends(visible, 180)
        self.assertLessEqual(len(kept_visible), 180)
        self.assertTrue(kept_visible.endswith("PASTCAP"))
        self.assertIn("GOAL: already in the opening", kept_visible)
        self.assertLess(kept_visible.count("VISIBLEWORD"), visible.count("VISIBLEWORD"))
        self.assertNotEqual(kept_visible, visible[:180])
        self.assertIn(kept_visible, summary[1])
        self.assertIn("PASTCAP", summary[1])
        self.assertNotIn(visible[:180], summary[1])
        self.assertIn(
            GOAL,
            summary[1],
            f"goal absent before the prefix slice starts at GOAL:; "
            f"preamble={_PREAMBLE_WORD in summary[1]} checkpoint={GOAL in checkpoint[1]}",
        )
        self.assertIn(GOAL, checkpoint[1])
        self.assertNotIn(_PREAMBLE_WORD, summary[1])
        self.assertNotIn(_PREAMBLE_WORD, checkpoint[1])
        first_line = summary[1].splitlines()[0]
        self.assertEqual(first_line, f"- user: {GOAL}")
        self.assertLessEqual(len(GOAL), 180)
        self.assertTrue(first_line.startswith("- user: GOAL:"))

    def test_a_goal_hidden_past_the_compact_excerpt_cut_stays_in_older_lines(self):
        """An older /compact line whose first 180 characters hide GOAL: must start at that marker."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _clip_goal_sentence_ends, _goal_sentence

        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        self.assertNotIn(GOAL, preamble)
        first = f"{preamble} {GOAL}"
        flat = first.replace("\n", " ").strip()
        self.assertNotIn("GOAL:", flat[:180])
        self.assertNotIn(GOAL, flat[:180])
        self.assertGreater(flat.find("GOAL:"), 180)
        self.assertTrue(flat.endswith(GOAL))
        lead = "LEADWORD "
        visible = lead + "GOAL: already in the opening " + ("VISIBLEWORD " * 30) + "PASTCAP"
        kept_visible = _clip_goal_sentence_ends(_goal_sentence(visible[visible.find("GOAL:") :]), 180)
        self.assertLessEqual(len(kept_visible), 180)
        self.assertTrue(kept_visible.startswith("GOAL:"))
        self.assertTrue(kept_visible.endswith("PASTCAP"))
        self.assertNotIn(lead.strip(), kept_visible)
        self.assertLess(kept_visible.count("VISIBLEWORD"), visible.count("VISIBLEWORD"))
        self.assertNotEqual(kept_visible, visible[:180])
        self.assertIn("GOAL:", visible[:180])
        self.assertIn(lead.strip(), visible[:180])
        self.assertNotIn(GOAL, visible)
        self.assertNotIn("PASTCAP", visible[:180])
        self.assertGreater(visible.find("PASTCAP"), 180)
        self.assertGreater(len(visible), 180)
        recent_word = "RECENTWORD"
        rows = [("user", first), ("user", visible)]
        for index in range(2, 11):
            role = "assistant" if index % 2 else "user"
            rows.append((role, f"filler-{index}"))
        rows.append(("assistant", recent_word))
        self.assertEqual(len(rows), 12)
        self.assertGreater(len(rows), 8)
        self.assertEqual(rows[0], ("user", first))
        self.assertEqual(rows[1][1], visible)
        self.assertEqual(rows[-1], ("assistant", recent_word))
        self.assertNotIn(recent_word, first)
        self.assertNotIn(GOAL, recent_word)

        def expect(parts, label):
            older = "\n".join(parts["older_lines"])
            recent_text = "\n".join(text for _role, text in parts["recent"])
            self.assertFalse(parts["empty"], label)
            self.assertEqual(parts["older_count"], len(rows) - 8, label)
            self.assertEqual(parts["omitted"], 0, label)
            self.assertEqual(len(parts["older_lines"]), len(rows) - 8, label)
            self.assertEqual(parts["recent_count"], 8, label)
            self.assertEqual(parts["recent"][-1], ("assistant", recent_word), label)
            self.assertNotIn(recent_word, older, label)
            self.assertIn(recent_word, recent_text, label)
            self.assertNotIn(GOAL, recent_text, label)
            self.assertIn(kept_visible, older, label)
            self.assertNotIn(lead.strip(), older, label)
            self.assertIn("PASTCAP", older, label)
            self.assertNotIn(visible[:180], older, label)
            self.assertIn(
                GOAL,
                older,
                f"goal absent before the compact excerpt starts at GOAL:; "
                f"preamble={_PREAMBLE_WORD in older} recent={recent_word in older} path={label}",
            )
            self.assertNotIn(_PREAMBLE_WORD, older, label)
            self.assertEqual(parts["older_lines"][0], f"- **user:** {GOAL}", label)
            self.assertLessEqual(len(GOAL), 180, label)
            self.assertTrue(parts["older_lines"][0].startswith("- **user:** GOAL:"), label)

        chat_id = "excerpt"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": chat_id, "title": "Excerpt"})]
            for role, text in rows:
                lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{chat_id}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold = cl.compact_sections(chat_id)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    expect(cold, "cold")
                    loaded = cl.read_chat_log(chat_id)
                    self.assertEqual(loaded[0]["content"], first)
                    self.assertEqual(loaded[-1]["content"], recent_word)
                    self.assertGreater(len(cl._CHAT_DATA_CACHE), 0)
                    warm = cl.compact_sections(chat_id)
                    expect(warm, "warm")
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

    def test_a_goal_hidden_past_the_recent_tail_cut_starts_at_goal(self):
        """A recent /compact row whose first 400 characters hide GOAL: must start at that marker."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _clip_goal_sentence_ends, _goal_sentence

        preamble = (f"{_PREAMBLE_WORD} " * 31).strip()
        self.assertGreater(len(preamble), 400)
        self.assertNotIn("GOAL:", preamble)
        self.assertNotIn(GOAL, preamble)
        hidden = f"{preamble} {GOAL}"
        self.assertNotIn("\n", hidden)
        self.assertNotIn("\r", hidden)
        self.assertEqual(hidden.splitlines(), [hidden])
        self.assertNotIn("GOAL:", hidden[:400])
        self.assertNotIn(GOAL, hidden[:400])
        self.assertGreaterEqual(hidden.find("GOAL:"), 400)
        self.assertTrue(hidden.endswith(GOAL))
        self.assertIn(_PREAMBLE_WORD, hidden[:400])
        self.assertLessEqual(len(GOAL), 400)
        lead = "LEADWORD "
        visible = lead + "GOAL: already in the opening " + ("VISIBLEWORD " * 40) + "PASTCAP"
        self.assertIn("GOAL:", visible[:400])
        self.assertIn(lead.strip(), visible[:400])
        self.assertTrue(visible.startswith(lead.strip()))
        self.assertNotIn(GOAL, visible)
        self.assertNotIn(_PREAMBLE_WORD, visible)
        self.assertNotIn("PASTCAP", visible[:400])
        self.assertGreater(visible.find("PASTCAP"), 400)
        self.assertGreater(len(visible), 400)
        kept_visible = _clip_goal_sentence_ends(_goal_sentence(visible[visible.find("GOAL:") :]), 400)
        self.assertLessEqual(len(kept_visible), 400)
        self.assertTrue(kept_visible.startswith("GOAL:"))
        self.assertTrue(kept_visible.endswith("PASTCAP"))
        self.assertNotIn(lead.strip(), kept_visible)
        self.assertNotEqual(kept_visible, visible[:400])
        self.assertLess(kept_visible.count("VISIBLEWORD"), visible.count("VISIBLEWORD"))
        rows = []
        for index in range(4):
            role = "user" if index % 2 == 0 else "assistant"
            rows.append((role, f"older-{index}"))
        rows.append(("user", visible))
        for index in range(5, 11):
            role = "assistant" if index % 2 else "user"
            rows.append((role, f"filler-{index}"))
        rows.append(("user", hidden))
        self.assertEqual(len(rows), 12)
        self.assertGreater(len(rows), 8)
        self.assertEqual(rows[-8], ("user", visible))
        self.assertEqual(rows[-1], ("user", hidden))
        older_source = "\n".join(text for _role, text in rows[:-8])
        self.assertNotIn(GOAL, older_source)
        self.assertNotIn("GOAL:", older_source)
        self.assertNotIn(_PREAMBLE_WORD, older_source)
        earlier_recent = "\n".join(text for _role, text in rows[-8:-1])
        self.assertNotIn(GOAL, earlier_recent)
        self.assertNotIn(_PREAMBLE_WORD, earlier_recent)

        def expect(parts, label):
            older = "\n".join(parts["older_lines"])
            self.assertFalse(parts["empty"], label)
            self.assertEqual(parts["older_count"], len(rows) - 8, label)
            self.assertEqual(parts["omitted"], 0, label)
            self.assertEqual(len(parts["older_lines"]), len(rows) - 8, label)
            self.assertEqual(parts["recent_count"], 8, label)
            self.assertEqual(len(parts["recent"]), 8, label)
            self.assertNotIn(GOAL, older, label)
            self.assertNotIn(_PREAMBLE_WORD, older, label)
            self.assertNotIn("PASTCAP", older, label)
            self.assertNotIn(lead.strip(), older, label)
            shown = parts["recent"][0]
            self.assertEqual(shown[0], "user", label)
            self.assertEqual(shown[1], kept_visible, label)
            self.assertLessEqual(len(shown[1]), 400, label)
            self.assertTrue(shown[1].startswith("GOAL:"), label)
            self.assertNotIn(lead.strip(), shown[1], label)
            self.assertIn("GOAL:", shown[1], label)
            self.assertNotIn(GOAL, shown[1], label)
            self.assertIn("PASTCAP", shown[1], label)
            self.assertNotEqual(shown[1], visible[:400], label)
            earlier = "\n".join(text for _role, text in parts["recent"][:-1])
            self.assertNotIn(GOAL, earlier, label)
            self.assertEqual(parts["recent"][-1][0], "user", label)
            goal_text = parts["recent"][-1][1]
            self.assertIn(
                GOAL,
                goal_text,
                f"goal absent before the recent tail starts at GOAL:; "
                f"preamble={_PREAMBLE_WORD in goal_text} older={GOAL in older} path={label}",
            )
            self.assertNotIn(_PREAMBLE_WORD, goal_text, label)
            self.assertEqual(goal_text, GOAL, label)
            self.assertLessEqual(len(goal_text), 400, label)
            self.assertTrue(goal_text.startswith("GOAL:"), label)

        chat_id = "tailcut"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": chat_id, "title": "Tail"})]
            for role, text in rows:
                lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{chat_id}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold = cl.compact_sections(chat_id)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    expect(cold, "cold")
                    loaded = cl.read_chat_log(chat_id)
                    self.assertEqual(loaded[-1]["role"], "user")
                    self.assertEqual(loaded[-1]["content"], hidden)
                    self.assertNotIn("\n", loaded[-1]["content"])
                    self.assertNotIn("GOAL:", loaded[-1]["content"][:400])
                    self.assertGreater(len(cl._CHAT_DATA_CACHE), 0)
                    warm = cl.compact_sections(chat_id)
                    expect(warm, "warm")
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

    def test_a_long_goal_sentence_past_the_recent_tail_cut_keeps_its_end(self):
        """A recent goal sentence longer than 400 characters keeps its last word inside that cap."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _clip_goal_sentence_ends, _goal_sentence

        preamble = (f"{_PREAMBLE_WORD} " * 31).strip()
        self.assertGreaterEqual(len(preamble), 400)
        self.assertNotIn("GOAL:", preamble)
        self.assertNotIn("GOAL:", preamble[:400])
        opening = "GOAL: keep the login bug fixed "
        sentence = f"{opening}{(_MID_WORD + ' ') * 50}{_END_WORD}"
        self.assertGreater(len(sentence), 400)
        self.assertNotIn(".!?", sentence)
        self.assertTrue(sentence.endswith(_END_WORD))
        self.assertGreater(sentence.count(_MID_WORD), 0)
        hidden = f"{preamble} {sentence}"
        self.assertNotIn("\n", hidden)
        self.assertNotIn("\r", hidden)
        self.assertEqual(hidden.splitlines(), [hidden])
        mark = hidden.find("GOAL:")
        self.assertGreaterEqual(mark, 400)
        self.assertNotIn("GOAL:", hidden[:400])
        self.assertIn(_PREAMBLE_WORD, hidden[:400])
        self.assertNotIn(_END_WORD, hidden[mark : mark + 400])
        self.assertEqual(hidden[mark:], sentence)

        fits = f"{preamble} {GOAL}"
        fits_mark = fits.find("GOAL:")
        self.assertGreaterEqual(fits_mark, 400)
        self.assertLessEqual(len(GOAL), 400)
        self.assertEqual(cl._prefix_clip(fits, 400), fits[fits_mark : fits_mark + 400])
        self.assertEqual(cl._prefix_clip(fits, 400), GOAL)
        pre180 = (f"{_PREAMBLE_WORD} " * 16).strip()
        fits180 = f"{pre180} {GOAL}"
        mark180 = fits180.find("GOAL:")
        self.assertGreaterEqual(mark180, 180)
        self.assertLessEqual(len(GOAL), 180)
        self.assertEqual(cl._prefix_clip(fits180), fits180[mark180 : mark180 + 180])
        self.assertEqual(cl._prefix_clip(fits180), cl._prefix_clip(fits180, 180))
        inside = "LEADWORD " + GOAL + " " + ((_MID_WORD + " ") * 40)
        self.assertIn("GOAL:", inside[:180])
        self.assertGreater(len(inside), 180)
        inside_kept = _clip_goal_sentence_ends(_goal_sentence(inside[inside.find("GOAL:") :]), 180)
        self.assertNotEqual(inside_kept, inside[:180])
        self.assertTrue(inside_kept.startswith("GOAL:"))
        self.assertTrue(inside_kept.endswith(_MID_WORD))
        self.assertLessEqual(len(inside_kept), 180)
        self.assertNotIn("LEADWORD", inside_kept)
        self.assertLess(inside_kept.count(_MID_WORD), inside.count(_MID_WORD))
        self.assertEqual(cl._prefix_clip(inside), inside_kept)
        self.assertEqual(cl._prefix_clip(inside), cl._prefix_clip(inside, 180))
        self.assertEqual(cl._prefix_clip(hidden), cl._prefix_clip(hidden, 180))
        self.assertLessEqual(len(cl._prefix_clip(hidden)), 180)
        self.assertLess(len(cl._prefix_clip(hidden)), len(cl._prefix_clip(hidden, 400)))

        rows = []
        for index in range(4):
            role = "user" if index % 2 == 0 else "assistant"
            rows.append((role, f"older-{index}"))
        for index in range(4, 11):
            role = "assistant" if index % 2 else "user"
            rows.append((role, f"filler-{index}"))
        rows.append(("user", hidden))
        self.assertEqual(len(rows), 12)
        self.assertGreater(len(rows), 8)
        self.assertEqual(rows[-1], ("user", hidden))
        earlier = "\n".join(text for _role, text in rows[:-1])
        self.assertNotIn(_END_WORD, earlier)
        self.assertNotIn("GOAL:", earlier)

        def expect(parts, label):
            older = "\n".join(parts["older_lines"])
            self.assertFalse(parts["empty"], label)
            self.assertEqual(parts["older_count"], len(rows) - 8, label)
            self.assertEqual(parts["recent_count"], 8, label)
            self.assertEqual(parts["recent"][-1][0], "user", label)
            goal_text = parts["recent"][-1][1]
            self.assertNotIn(_END_WORD, older, label)
            self.assertIn(
                _END_WORD,
                goal_text,
                f"recent tuple lacks {_END_WORD}; path={label}",
            )
            self.assertTrue(goal_text.startswith("GOAL:"), label)
            self.assertLessEqual(len(goal_text), 400, label)
            self.assertLess(goal_text.count(_MID_WORD), sentence.count(_MID_WORD), label)
            self.assertNotIn(_PREAMBLE_WORD, goal_text, label)

        chat_id = "longtail"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": chat_id, "title": "Long tail"})]
            for role, text in rows:
                lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{chat_id}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold = cl.compact_sections(chat_id)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    expect(cold, "cold")
                    loaded = cl.read_chat_log(chat_id)
                    self.assertEqual(loaded[-1]["role"], "user")
                    self.assertEqual(loaded[-1]["content"], hidden)
                    self.assertEqual(loaded[-1]["content"].splitlines(), [hidden])
                    self.assertGreater(len(cl._CHAT_DATA_CACHE), 0)
                    warm = cl.compact_sections(chat_id)
                    expect(warm, "warm")
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

    def test_a_long_goal_sentence_past_the_compact_excerpt_cut_keeps_its_end(self):
        """An older /compact line keeps the last word of a goal sentence longer than 180 characters."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl

        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        self.assertNotIn("GOAL:", preamble[:180])
        self.assertIn(_PREAMBLE_WORD, preamble[:180])
        opening = "GOAL: keep the login bug fixed "
        sentence = f"{opening}{(_MID_WORD + ' ') * 50}{_END_WORD}"
        self.assertGreater(len(sentence), 180)
        self.assertNotIn(".!?", sentence)
        self.assertFalse(any(ch in sentence for ch in ".!?"))
        self.assertTrue(sentence.endswith(_END_WORD))
        self.assertGreater(sentence.count(_MID_WORD), 0)
        hidden = f"{preamble} {sentence}"
        self.assertNotIn("\n", hidden)
        self.assertNotIn("\r", hidden)
        self.assertEqual(hidden.splitlines(), [hidden])
        mark = hidden.find("GOAL:")
        self.assertGreaterEqual(mark, 180)
        self.assertNotIn("GOAL:", hidden[:180])
        self.assertIn(_PREAMBLE_WORD, hidden[:180])
        naive = hidden[mark : mark + 180]
        self.assertEqual(len(naive), 180)
        self.assertNotIn(_END_WORD, naive)
        self.assertEqual(hidden[mark:], sentence)

        fits = f"{preamble} {GOAL}"
        fits_mark = fits.find("GOAL:")
        self.assertGreaterEqual(fits_mark, 180)
        self.assertLessEqual(len(GOAL), 180)
        self.assertEqual(cl._prefix_clip(fits), fits[fits_mark : fits_mark + 180])
        self.assertEqual(cl._prefix_clip(fits), GOAL)
        self.assertEqual(cl._prefix_clip(fits), cl._prefix_clip(fits, 180))

        recent_word = "RECENTWORD"
        rows = [("user", hidden)]
        for index in range(1, 11):
            role = "assistant" if index % 2 else "user"
            rows.append((role, f"filler-{index}"))
        rows.append(("assistant", recent_word))
        self.assertEqual(len(rows), 12)
        self.assertGreater(len(rows), 8)
        self.assertEqual(rows[0], ("user", hidden))
        self.assertEqual(rows[-1], ("assistant", recent_word))
        recent_source = "\n".join(text for _role, text in rows[-8:])
        self.assertNotIn(_END_WORD, recent_source)
        self.assertNotIn("GOAL:", recent_source)
        self.assertNotIn(hidden, recent_source)

        pairs = 25
        checkpoint_rows = []
        for index in range(pairs):
            user = hidden if index == 0 else f"filler-{index}"
            assistant = recent_word if index == pairs - 1 else f"assistant-{index}"
            checkpoint_rows.append(("user", user))
            checkpoint_rows.append(("assistant", assistant))
        self.assertEqual(len(checkpoint_rows), pairs * 2)
        self.assertGreater(len(checkpoint_rows), 20)
        self.assertEqual(checkpoint_rows[0], ("user", hidden))
        self.assertEqual(checkpoint_rows[-1], ("assistant", recent_word))

        def expect_compact(parts, label):
            older = "\n".join(parts["older_lines"])
            recent_text = "\n".join(text for _role, text in parts["recent"])
            self.assertFalse(parts["empty"], label)
            self.assertEqual(parts["older_count"], len(rows) - 8, label)
            self.assertEqual(parts["omitted"], 0, label)
            self.assertEqual(len(parts["older_lines"]), len(rows) - 8, label)
            self.assertEqual(parts["recent_count"], 8, label)
            self.assertEqual(len(parts["recent"]), 8, label)
            self.assertEqual(parts["recent"][-1], ("assistant", recent_word), label)
            self.assertNotIn(recent_word, older, label)
            self.assertNotIn(_END_WORD, recent_text, label)
            self.assertNotIn("GOAL:", recent_text, label)
            self.assertNotIn(_PREAMBLE_WORD, recent_text, label)
            shown = parts["older_lines"][0]
            prefix = "- **user:** "
            self.assertTrue(shown.startswith(prefix), label)
            body = shown[len(prefix) :]
            self.assertEqual(body, cl._prefix_clip(hidden), label)
            self.assertEqual(body, cl._prefix_clip(hidden, 180), label)
            self.assertNotEqual(body, naive, label)
            self.assertTrue(body.startswith("GOAL:"), label)
            self.assertTrue(body.endswith(_END_WORD), label)
            self.assertLessEqual(len(body), 180, label)
            self.assertIn(
                _END_WORD,
                body,
                f"older line lacks {_END_WORD}; path={label}",
            )
            self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD), label)
            self.assertNotIn(_PREAMBLE_WORD, body, label)
            self.assertNotIn(_PREAMBLE_WORD, older, label)

        def expect_checkpoint(found, label):
            self.assertEqual(found[0], len(checkpoint_rows) - 12, label)
            self.assertNotIn(recent_word, found[1], label)
            first = found[1].splitlines()[0]
            prefix = "- user: "
            self.assertTrue(first.startswith(prefix), label)
            body = first[len(prefix) :]
            self.assertEqual(body, cl._prefix_clip(hidden), label)
            self.assertTrue(body.startswith("GOAL:"), label)
            self.assertTrue(body.endswith(_END_WORD), label)
            self.assertLessEqual(len(body), 180, label)
            self.assertIn(
                _END_WORD,
                body,
                f"checkpoint lacks {_END_WORD}; path={label}",
            )
            self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD), label)
            self.assertNotIn(_PREAMBLE_WORD, found[1], label)

        compact_id = "longolder"
        checkpoint_id = "check180"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            compact_lines = [json.dumps({"id": compact_id, "title": "Older"})]
            for role, text in rows:
                compact_lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{compact_id}.json").write_text(
                "\n".join(compact_lines) + "\n", encoding="utf-8"
            )
            checkpoint_lines = [json.dumps({"id": checkpoint_id, "title": "Checkpoint"})]
            for role, text in checkpoint_rows:
                checkpoint_lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{checkpoint_id}.json").write_text(
                "\n".join(checkpoint_lines) + "\n", encoding="utf-8"
            )
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold = cl.compact_sections(compact_id)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    expect_compact(cold, "cold")
                    cold_checkpoint = cl.dialogue_prefix_for_checkpoint(checkpoint_id)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    expect_checkpoint(cold_checkpoint, "cold-checkpoint")
                    loaded = cl.read_chat_log(compact_id)
                    self.assertEqual(loaded[0]["role"], "user")
                    self.assertEqual(loaded[0]["content"], hidden)
                    self.assertEqual(loaded[0]["content"].splitlines(), [hidden])
                    self.assertNotIn("GOAL:", loaded[0]["content"][:180])
                    self.assertGreater(len(cl._CHAT_DATA_CACHE), 0)
                    warm = cl.compact_sections(compact_id)
                    expect_compact(warm, "warm")
                    loaded_checkpoint = cl.read_chat_log(checkpoint_id)
                    self.assertEqual(loaded_checkpoint[0]["content"], hidden)
                    warm_checkpoint = cl.dialogue_prefix_for_checkpoint(checkpoint_id)
                    expect_checkpoint(warm_checkpoint, "warm-checkpoint")
                    self.assertEqual(warm_checkpoint, cold_checkpoint)
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

    def test_a_long_goal_sentence_past_the_dialogue_prefix_cut_keeps_its_end(self):
        """An older dialogue_prefix_summary line keeps the last word of a goal sentence longer than 180 characters."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _prefix_clip as summary_clip
        from memory.compaction import dialogue_prefix_summary

        preamble = (f"{_PREAMBLE_WORD} " * 16).strip()
        self.assertGreater(len(preamble), 180)
        self.assertNotIn("GOAL:", preamble)
        self.assertNotIn("GOAL:", preamble[:180])
        self.assertIn(_PREAMBLE_WORD, preamble[:180])
        opening = "GOAL: keep the login bug fixed "
        sentence = f"{opening}{(_MID_WORD + ' ') * 50}{_END_WORD}"
        self.assertGreater(len(sentence), 180)
        self.assertNotIn(".!?", sentence)
        self.assertFalse(any(ch in sentence for ch in ".!?"))
        self.assertTrue(sentence.endswith(_END_WORD))
        self.assertGreater(sentence.count(_MID_WORD), 0)
        hidden = f"{preamble} {sentence}"
        self.assertNotIn("\n", hidden)
        self.assertNotIn("\r", hidden)
        self.assertEqual(hidden.splitlines(), [hidden])
        mark = hidden.find("GOAL:")
        self.assertGreaterEqual(mark, 180)
        self.assertNotIn("GOAL:", hidden[:180])
        self.assertIn(_PREAMBLE_WORD, hidden[:180])
        naive = hidden[mark : mark + 180]
        self.assertEqual(len(naive), 180)
        self.assertNotIn(_END_WORD, naive)
        self.assertEqual(hidden[mark:], sentence)

        fits = f"{preamble} {GOAL}"
        fits_mark = fits.find("GOAL:")
        self.assertGreaterEqual(fits_mark, 180)
        self.assertLessEqual(len(GOAL), 180)
        self.assertEqual(summary_clip(fits), fits[fits_mark : fits_mark + 180])
        self.assertEqual(summary_clip(fits), GOAL)

        recent_word = "RECENTWORD"
        pairs = 25
        rows = []
        for index in range(pairs):
            user = hidden if index == 0 else f"filler-{index}"
            assistant = recent_word if index == pairs - 1 else f"assistant-{index}"
            rows.append(("user", user))
            rows.append(("assistant", assistant))
        self.assertEqual(len(rows), pairs * 2)
        self.assertGreater(len(rows), 20)
        self.assertEqual(rows[0], ("user", hidden))
        self.assertEqual(rows[-1], ("assistant", recent_word))
        recent_source = "\n".join(text for _role, text in rows[-12:])
        self.assertNotIn(_END_WORD, recent_source)
        self.assertNotIn("GOAL:", recent_source)
        self.assertNotIn(hidden, recent_source)
        self.assertIn(recent_word, recent_source)

        def checkpoint_body(found, label):
            self.assertEqual(found[0], len(rows) - 12, label)
            self.assertNotIn(recent_word, found[1], label)
            first = found[1].splitlines()[0]
            prefix = "- user: "
            self.assertTrue(first.startswith(prefix), label)
            body = first[len(prefix) :]
            self.assertEqual(body, cl._prefix_clip(hidden), label)
            self.assertTrue(body.startswith("GOAL:"), label)
            self.assertTrue(body.endswith(_END_WORD), label)
            self.assertLessEqual(len(body), 180, label)
            self.assertIn(
                _END_WORD,
                body,
                f"checkpoint lacks {_END_WORD}; path={label}",
            )
            self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD), label)
            self.assertNotIn(_PREAMBLE_WORD, body, label)
            return body

        chat_id = "sumclip"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": chat_id, "title": "Summary"})]
            for role, text in rows:
                lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{chat_id}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold = cl.dialogue_prefix_for_checkpoint(chat_id)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    checkpoint_body(cold, "cold-checkpoint")
                    loaded = cl.read_chat_log(chat_id)
                    summary = dialogue_prefix_summary(loaded, keep_recent=12)
                    warm = cl.dialogue_prefix_for_checkpoint(chat_id)
                    checkpoint_body(warm, "warm-checkpoint")
                    self.assertEqual(warm, cold)
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

        dialogue = [row for row in loaded if (row.get("role") or "") in ("user", "assistant")]
        self.assertEqual(len(dialogue), pairs * 2)
        self.assertGreater(len(dialogue), 20)
        self.assertEqual(dialogue[0]["role"], "user")
        self.assertEqual(dialogue[0]["content"], hidden)
        self.assertEqual(dialogue[-1]["role"], "assistant")
        self.assertEqual(dialogue[-1]["content"], recent_word)
        recent = dialogue[-12:]
        self.assertEqual(len(recent), 12)
        self.assertNotIn(_END_WORD, "".join(str(row.get("content") or "") for row in recent))
        self.assertNotIn(hidden, "".join(str(row.get("content") or "") for row in recent))
        self.assertEqual(summary[0], len(dialogue) - 12)
        self.assertGreater(summary[0], 0)
        self.assertTrue(summary[1])
        self.assertNotIn(recent_word, summary[1])
        self.assertNotIn(_PREAMBLE_WORD, summary[1])
        self.assertIn("GOAL:", summary[1])
        first = summary[1].splitlines()[0]
        prefix = "- user: "
        self.assertTrue(first.startswith(prefix))
        body = first[len(prefix) :]
        self.assertEqual(len(body), len(naive))
        self.assertTrue(body.startswith("GOAL:"))
        self.assertIn(
            _END_WORD,
            body,
            f"summary lacks {_END_WORD}; goal={'GOAL:' in body} naive_has_end={_END_WORD in naive}",
        )
        self.assertNotEqual(body, naive)
        self.assertTrue(body.endswith(_END_WORD))
        self.assertLessEqual(len(body), 180)
        self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(body.count(_MID_WORD), naive.count(_MID_WORD))
        self.assertEqual(body, summary_clip(hidden))
        self.assertEqual(body, summary_clip(hidden, 180))
        self.assertEqual(summary_clip(hidden), summary_clip(hidden, 180))
        self.assertEqual(summary_clip(fits), summary_clip(fits, 180))
        self.assertEqual(body, cl._prefix_clip(hidden))
        self.assertEqual(summary, cold)
        self.assertEqual(summary, warm)

    def test_a_long_goal_sentence_inside_the_head_keeps_its_end(self):
        """A goal sentence that starts inside the first 180 characters keeps its last word."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _clip_goal_sentence_ends
        from memory.compaction import _prefix_clip as summary_clip
        from memory.compaction import dialogue_prefix_summary

        opening = "GOAL: keep the login bug fixed "
        sentence = f"{opening}{(_MID_WORD + ' ') * 50}{_END_WORD}"
        self.assertGreater(len(sentence), 180)
        self.assertNotIn("\n", sentence)
        self.assertNotIn("\r", sentence)
        self.assertEqual(sentence.splitlines(), [sentence])
        self.assertFalse(any(ch in sentence for ch in ".!?"))
        self.assertEqual(sentence.find("GOAL:"), 0)
        self.assertTrue(sentence.startswith(opening))
        self.assertTrue(sentence.endswith(_END_WORD))
        self.assertIn("GOAL:", sentence[:180])
        self.assertIn(opening.strip(), sentence[:180])
        self.assertNotIn(_END_WORD, sentence[:180])
        self.assertGreater(sentence.count(_MID_WORD), 0)
        self.assertLess(sentence[:180].count(_MID_WORD), sentence.count(_MID_WORD))

        closed = "GOAL: keep the login bug fixed. " + ("TAILWORD " * 40)
        self.assertGreater(len(closed), 180)
        self.assertIn("GOAL:", closed[:180])
        self.assertLess(closed.find("."), 180)
        self.assertEqual(summary_clip(closed), closed[:180])
        self.assertEqual(cl._prefix_clip(closed), closed[:180])
        self.assertEqual(summary_clip(closed), summary_clip(closed, 180))
        self.assertEqual(cl._prefix_clip(closed), cl._prefix_clip(closed, 180))
        self.assertEqual(summary_clip(GOAL), GOAL)
        self.assertEqual(cl._prefix_clip(GOAL), GOAL)

        recent_word = "RECENTWORD"
        pairs = 25
        rows = []
        for index in range(pairs):
            user = sentence if index == 0 else f"filler-{index}"
            assistant = recent_word if index == pairs - 1 else f"assistant-{index}"
            rows.append(("user", user))
            rows.append(("assistant", assistant))
        self.assertEqual(len(rows), pairs * 2)
        self.assertGreater(len(rows), 20)
        self.assertEqual(rows[0], ("user", sentence))
        self.assertEqual(rows[-1], ("assistant", recent_word))
        recent_source = "\n".join(text for _role, text in rows[-12:])
        self.assertNotIn(_END_WORD, recent_source)
        self.assertNotIn(sentence, recent_source)
        self.assertIn(recent_word, recent_source)
        self.assertNotIn(_END_WORD, "\n".join(text for _role, text in rows[-8:]))

        kept = _clip_goal_sentence_ends(sentence, 180)
        self.assertLessEqual(len(kept), 180)
        self.assertTrue(kept.startswith("GOAL:"))
        self.assertTrue(kept.endswith(_END_WORD))
        self.assertIn(opening.strip(), kept)
        self.assertLess(kept.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertNotEqual(kept, sentence[:180])

        chat_id = "head180"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": chat_id, "title": "Head"})]
            for role, text in rows:
                lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{chat_id}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold_compact = cl.compact_sections(chat_id, keep_recent=8)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    cold_checkpoint = cl.dialogue_prefix_for_checkpoint(chat_id, keep_recent=12)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    loaded = cl.read_chat_log(chat_id)
                    summary = dialogue_prefix_summary(loaded, keep_recent=12)
                    warm_compact = cl.compact_sections(chat_id, keep_recent=8)
                    warm_checkpoint = cl.dialogue_prefix_for_checkpoint(chat_id, keep_recent=12)
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

        dialogue = [row for row in loaded if (row.get("role") or "") in ("user", "assistant")]
        self.assertEqual(len(dialogue), pairs * 2)
        self.assertGreater(len(dialogue), 20)
        self.assertEqual(dialogue[0]["role"], "user")
        self.assertEqual(dialogue[0]["content"], sentence)
        self.assertEqual(dialogue[-1]["role"], "assistant")
        self.assertEqual(dialogue[-1]["content"], recent_word)
        self.assertNotIn(_END_WORD, "".join(str(row.get("content") or "") for row in dialogue[-12:]))
        self.assertEqual(summary[0], len(dialogue) - 12)
        self.assertGreater(summary[0], 0)
        self.assertTrue(summary[1])
        self.assertNotIn(recent_word, summary[1])
        self.assertEqual(summary, cold_checkpoint)
        self.assertEqual(summary, warm_checkpoint)

        first = summary[1].splitlines()[0]
        prefix = "- user: "
        self.assertTrue(first.startswith(prefix))
        body = first[len(prefix) :]
        self.assertIn(opening.strip(), body)
        self.assertLessEqual(len(body), 180)
        self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD))

        def compact_body(parts, label):
            self.assertFalse(parts["empty"], label)
            self.assertEqual(parts["older_count"], len(rows) - 8, label)
            self.assertEqual(parts["recent_count"], 8, label)
            self.assertEqual(len(parts["recent"]), 8, label)
            self.assertEqual(parts["recent"][-1], ("assistant", recent_word), label)
            recent_text = "\n".join(text for _role, text in parts["recent"])
            self.assertNotIn(_END_WORD, recent_text, label)
            self.assertNotIn("GOAL:", recent_text, label)
            self.assertNotIn(sentence, recent_text, label)
            shown = parts["older_lines"][0]
            cprefix = "- **user:** "
            self.assertTrue(shown.startswith(cprefix), label)
            cbody = shown[len(cprefix) :]
            self.assertIn(opening.strip(), cbody, label)
            self.assertLessEqual(len(cbody), 180, label)
            self.assertLess(cbody.count(_MID_WORD), sentence.count(_MID_WORD), label)
            return cbody

        cold_body = compact_body(cold_compact, "cold")
        warm_body = compact_body(warm_compact, "warm")
        self.assertEqual(cold_body, warm_body)

        with self.subTest(path="summary"):
            self.assertIn(
                _END_WORD,
                body,
                f"summary lacks {_END_WORD}; goal={'GOAL:' in body} "
                f"head_has_end={_END_WORD in sentence[:180]}",
            )
            self.assertNotEqual(body, sentence[:180])
            self.assertTrue(body.startswith("GOAL:"))
            self.assertTrue(body.endswith(_END_WORD))
            self.assertEqual(body, kept)
            self.assertLess(body.count(_MID_WORD), sentence[:180].count(_MID_WORD))
            self.assertEqual(body, summary_clip(sentence))
            self.assertEqual(body, summary_clip(sentence, 180))
            self.assertEqual(summary_clip(sentence), summary_clip(sentence, 180))
        with self.subTest(path="compact"):
            self.assertIn(
                _END_WORD,
                cold_body,
                f"older line lacks {_END_WORD}; head_has_end={_END_WORD in sentence[:180]}",
            )
            self.assertNotEqual(cold_body, sentence[:180])
            self.assertTrue(cold_body.startswith("GOAL:"))
            self.assertTrue(cold_body.endswith(_END_WORD))
            self.assertEqual(cold_body, kept)
            self.assertLess(cold_body.count(_MID_WORD), sentence[:180].count(_MID_WORD))
            self.assertEqual(cold_body, cl._prefix_clip(sentence))
            self.assertEqual(cold_body, cl._prefix_clip(sentence, 180))
            self.assertEqual(cold_body, body)

    def test_a_goal_sentence_inside_the_head_keeps_a_later_last_word(self):
        """A goal sentence that ends inside the first 180 characters keeps a last word past that cut."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _clip_goal_sentence_ends, _goal_sentence
        from memory.compaction import _prefix_clip as summary_clip
        from memory.compaction import dialogue_prefix_summary

        sentence = "GOAL: keep the login bug fixed."
        self.assertEqual(sentence, f"{GOAL}.")
        self.assertTrue(sentence.endswith("."))
        message = f"{sentence} {(_MID_WORD + ' ') * 40}{_TAIL_WORD}"
        self.assertNotIn("\n", message)
        self.assertNotIn("\r", message)
        self.assertEqual(message.splitlines(), [message])
        self.assertEqual(message.find("GOAL:"), 0)
        self.assertTrue(message.startswith(sentence))
        self.assertEqual(message.count("."), 1)
        self.assertNotIn("!", message)
        self.assertNotIn("?", message)
        self.assertEqual(_goal_sentence(message), sentence)
        self.assertGreater(message.find(_TAIL_WORD), 180)
        self.assertEqual(message.find(_TAIL_WORD), message.rfind(" ") + 1)
        self.assertEqual(message[message.rfind(" ") + 1 :], _TAIL_WORD)
        self.assertIn(sentence, message[:180])
        self.assertIn("GOAL:", message[:180])
        self.assertNotIn(_TAIL_WORD, message[:180])
        self.assertGreater(len(message), 180)
        self.assertGreater(message.count(_MID_WORD), message[:180].count(_MID_WORD))
        self.assertGreater(message[:180].count(_MID_WORD), 0)

        kept = _clip_goal_sentence_ends(message, 180)
        self.assertLessEqual(len(kept), 180)
        self.assertTrue(kept.startswith(sentence))
        self.assertTrue(kept.endswith(_TAIL_WORD))
        self.assertIn(sentence, kept)
        self.assertIn(_TAIL_WORD, kept)
        self.assertNotEqual(kept, message[:180])
        self.assertLess(kept.count(_MID_WORD), message.count(_MID_WORD))
        self.assertLess(kept.count(_MID_WORD), message[:180].count(_MID_WORD))

        within = f"{sentence} done"
        self.assertLessEqual(len(within), 180)
        self.assertEqual(summary_clip(within), within[:180])
        self.assertEqual(cl._prefix_clip(within), within[:180])
        self.assertEqual(summary_clip(sentence), sentence)
        self.assertEqual(cl._prefix_clip(sentence), sentence)
        self.assertLess(len(message), 400)
        self.assertEqual(summary_clip(message, 400), message[:400])
        self.assertEqual(cl._prefix_clip(message, 400), message[:400])
        self.assertIn(_TAIL_WORD, cl._prefix_clip(message, 400))

        recent_word = "RECENTWORD"
        pairs = 25
        rows = []
        for index in range(pairs):
            user = message if index == 0 else f"filler-{index}"
            assistant = recent_word if index == pairs - 1 else f"assistant-{index}"
            rows.append(("user", user))
            rows.append(("assistant", assistant))
        self.assertEqual(len(rows), pairs * 2)
        self.assertGreater(len(rows), 20)
        self.assertEqual(rows[0], ("user", message))
        self.assertEqual(rows[-1], ("assistant", recent_word))
        recent_source = "\n".join(text for _role, text in rows[-12:])
        self.assertNotIn(_TAIL_WORD, recent_source)
        self.assertNotIn(message, recent_source)
        self.assertNotIn(sentence, recent_source)
        self.assertIn(recent_word, recent_source)
        self.assertNotIn(_TAIL_WORD, "\n".join(text for _role, text in rows[-8:]))

        chat_id = "laterword"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": chat_id, "title": "Later"})]
            for role, text in rows:
                lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{chat_id}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold_compact = cl.compact_sections(chat_id, keep_recent=8)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    loaded = cl.read_chat_log(chat_id)
                    summary = dialogue_prefix_summary(loaded, keep_recent=12)
                    warm_compact = cl.compact_sections(chat_id, keep_recent=8)
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

        dialogue = [row for row in loaded if (row.get("role") or "") in ("user", "assistant")]
        self.assertEqual(len(dialogue), pairs * 2)
        self.assertGreater(len(dialogue), 20)
        self.assertEqual(dialogue[0]["role"], "user")
        self.assertEqual(dialogue[0]["content"], message)
        self.assertEqual(dialogue[-1]["role"], "assistant")
        self.assertEqual(dialogue[-1]["content"], recent_word)
        self.assertNotIn(_TAIL_WORD, "".join(str(row.get("content") or "") for row in dialogue[-12:]))
        self.assertEqual(summary[0], len(dialogue) - 12)
        self.assertGreater(summary[0], 0)
        self.assertTrue(summary[1])
        self.assertNotIn(recent_word, summary[1])

        first = summary[1].splitlines()[0]
        prefix = "- user: "
        self.assertTrue(first.startswith(prefix))
        body = first[len(prefix) :]
        self.assertIn(sentence, body)
        self.assertLessEqual(len(body), 180)

        def compact_body(parts, label):
            self.assertFalse(parts["empty"], label)
            self.assertEqual(parts["older_count"], len(rows) - 8, label)
            self.assertEqual(parts["recent_count"], 8, label)
            self.assertEqual(len(parts["recent"]), 8, label)
            self.assertEqual(parts["recent"][-1], ("assistant", recent_word), label)
            recent_text = "\n".join(text for _role, text in parts["recent"])
            older = "\n".join(parts["older_lines"])
            self.assertNotIn(_TAIL_WORD, recent_text, label)
            self.assertNotIn(message, recent_text, label)
            self.assertNotIn(recent_word, older, label)
            self.assertGreater(len(parts["older_lines"]), 0, label)
            shown = parts["older_lines"][0]
            cprefix = "- **user:** "
            self.assertTrue(shown.startswith(cprefix), label)
            cbody = shown[len(cprefix) :]
            self.assertIn(sentence, cbody, label)
            self.assertLessEqual(len(cbody), 180, label)
            return cbody

        cold_body = compact_body(cold_compact, "cold")
        warm_body = compact_body(warm_compact, "warm")
        self.assertEqual(cold_body, warm_body)

        with self.subTest(path="summary"):
            self.assertIn(
                _TAIL_WORD,
                body,
                f"summary lacks {_TAIL_WORD}; goal={sentence in body} "
                f"head_has_tail={_TAIL_WORD in message[:180]}",
            )
            self.assertNotEqual(body, message[:180])
            self.assertTrue(body.startswith(sentence))
            self.assertTrue(body.endswith(_TAIL_WORD))
            self.assertLessEqual(len(body), 180)
            self.assertLess(body.count(_MID_WORD), message[:180].count(_MID_WORD))
            self.assertLess(body.count(_MID_WORD), message.count(_MID_WORD))
            self.assertEqual(body, kept)
            self.assertEqual(body, summary_clip(message))
            self.assertEqual(body, summary_clip(message, 180))
            self.assertEqual(summary_clip(message), summary_clip(message, 180))
        with self.subTest(path="compact"):
            self.assertIn(
                _TAIL_WORD,
                cold_body,
                f"older line lacks {_TAIL_WORD}; head_has_tail={_TAIL_WORD in message[:180]}",
            )
            self.assertNotEqual(cold_body, message[:180])
            self.assertTrue(cold_body.startswith(sentence))
            self.assertTrue(cold_body.endswith(_TAIL_WORD))
            self.assertLessEqual(len(cold_body), 180)
            self.assertLess(cold_body.count(_MID_WORD), message[:180].count(_MID_WORD))
            self.assertLess(cold_body.count(_MID_WORD), message.count(_MID_WORD))
            self.assertEqual(cold_body, kept)
            self.assertEqual(cold_body, cl._prefix_clip(message))
            self.assertEqual(cold_body, cl._prefix_clip(message, 180))
            self.assertEqual(cl._prefix_clip(message), cl._prefix_clip(message, 180))
            self.assertEqual(cold_body, body)

    def test_a_goal_sentence_too_long_to_sit_beside_its_last_word_keeps_the_opening(self):
        """A goal sentence inside the head that cannot sit beside its last word keeps the opening and that word."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import memory.chat_log as cl
        from memory.compaction import _clip_goal_sentence_ends, _goal_opening_text, _goal_sentence
        from memory.compaction import _prefix_clip as summary_clip
        from memory.compaction import dialogue_prefix_summary

        limit = 180
        opening = "GOAL: keep the login bug fixed "
        self.assertEqual(opening, f"{GOAL} ")
        raw = opening + (_MID_WORD + " ") * 18
        sentence = raw[:-1] + "."
        self.assertEqual(len(sentence), len(raw))
        self.assertTrue(sentence.endswith("."))
        self.assertEqual(sentence.find("."), len(sentence) - 1)
        self.assertNotIn("!", sentence)
        self.assertNotIn("?", sentence)
        self.assertLessEqual(len(sentence), limit)
        self.assertLessEqual(sentence.find(".") + 1, limit)
        self.assertGreater(len(sentence), limit - 1 - len(_TAIL_WORD))
        direct = f"{sentence} {_TAIL_WORD}"
        self.assertGreater(len(direct), limit)
        self.assertEqual(_goal_opening_text(sentence), GOAL)
        self.assertGreater(sentence.count(_MID_WORD), 1)

        message = f"{sentence} {(_MID_WORD + ' ') * 6}{_TAIL_WORD}"
        self.assertNotIn("\n", message)
        self.assertNotIn("\r", message)
        self.assertEqual(message.splitlines(), [message])
        self.assertEqual(message.find("GOAL:"), 0)
        self.assertTrue(message.startswith(sentence))
        self.assertEqual(message.count("."), 1)
        self.assertEqual(_goal_sentence(message), sentence)
        self.assertEqual(message[message.rfind(" ") + 1 :], _TAIL_WORD)
        self.assertGreater(message.find(_TAIL_WORD), limit)
        self.assertEqual(message.find(_TAIL_WORD), message.rfind(" ") + 1)
        self.assertGreater(len(message), limit)
        self.assertEqual(len(message[:limit]), limit)
        self.assertIn(sentence, message[:limit])
        self.assertTrue(message[:limit].startswith(sentence[: len("GOAL:")]))
        self.assertIn(GOAL, message[:limit])
        self.assertNotIn(_TAIL_WORD, message[:limit])
        self.assertGreater(message.count(_MID_WORD), message[:limit].count(_MID_WORD))

        kept = _clip_goal_sentence_ends(message, limit)
        self.assertLessEqual(len(kept), limit)
        self.assertTrue(kept.startswith("GOAL:"))
        self.assertTrue(kept.endswith(_TAIL_WORD))
        self.assertIn(GOAL, kept)
        self.assertNotIn(sentence, kept)
        self.assertNotEqual(kept, message[:limit])
        self.assertLess(kept.count(_MID_WORD), message[:limit].count(_MID_WORD))
        self.assertLess(kept.count(_MID_WORD), message.count(_MID_WORD))
        self.assertLess(len(kept), len(message))

        recent_word = "RECENTWORD"
        pairs = 25
        rows = []
        for index in range(pairs):
            user = message if index == 0 else f"filler-{index}"
            assistant = recent_word if index == pairs - 1 else f"assistant-{index}"
            rows.append(("user", user))
            rows.append(("assistant", assistant))
        self.assertEqual(len(rows), pairs * 2)
        self.assertGreater(len(rows), 20)
        self.assertEqual(rows[0], ("user", message))
        self.assertEqual(rows[-1], ("assistant", recent_word))
        recent_source = "\n".join(text for _role, text in rows[-12:])
        self.assertNotIn(_TAIL_WORD, recent_source)
        self.assertNotIn(message, recent_source)
        self.assertNotIn(sentence, recent_source)
        self.assertIn(recent_word, recent_source)
        self.assertNotIn(_TAIL_WORD, "\n".join(text for _role, text in rows[-8:]))

        chat_id = "wideopen"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": chat_id, "title": "Wide"})]
            for role, text in rows:
                lines.append(json.dumps({"role": role, "content": text}))
            (root / f"{chat_id}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            try:
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cold_compact = cl.compact_sections(chat_id, keep_recent=8)
                    self.assertEqual(len(cl._CHAT_DATA_CACHE), 0)
                    loaded = cl.read_chat_log(chat_id)
                    summary = dialogue_prefix_summary(loaded, keep_recent=12)
                    warm_compact = cl.compact_sections(chat_id, keep_recent=8)
            finally:
                cl._CHAT_DATA_CACHE.clear()
                cl._JSONL_SCAN.clear()

        dialogue = [row for row in loaded if (row.get("role") or "") in ("user", "assistant")]
        self.assertEqual(len(dialogue), pairs * 2)
        self.assertGreater(len(dialogue), 20)
        self.assertEqual(dialogue[0]["role"], "user")
        self.assertEqual(dialogue[0]["content"], message)
        self.assertEqual(dialogue[-1]["role"], "assistant")
        self.assertEqual(dialogue[-1]["content"], recent_word)
        self.assertNotIn(_TAIL_WORD, "".join(str(row.get("content") or "") for row in dialogue[-12:]))
        self.assertEqual(summary[0], len(dialogue) - 12)
        self.assertGreater(summary[0], 0)
        self.assertTrue(summary[1])
        self.assertNotIn(recent_word, summary[1])

        first = summary[1].splitlines()[0]
        prefix = "- user: "
        self.assertTrue(first.startswith(prefix))
        body = first[len(prefix) :]
        self.assertIn(GOAL, body)
        self.assertTrue(body.startswith("GOAL:"))
        self.assertLessEqual(len(body), limit)

        def compact_body(parts, label):
            self.assertFalse(parts["empty"], label)
            self.assertEqual(parts["older_count"], len(rows) - 8, label)
            self.assertEqual(parts["recent_count"], 8, label)
            self.assertEqual(len(parts["recent"]), 8, label)
            self.assertEqual(parts["recent"][-1], ("assistant", recent_word), label)
            recent_text = "\n".join(text for _role, text in parts["recent"])
            older = "\n".join(parts["older_lines"])
            self.assertNotIn(_TAIL_WORD, recent_text, label)
            self.assertNotIn(message, recent_text, label)
            self.assertNotIn(recent_word, older, label)
            self.assertGreater(len(parts["older_lines"]), 0, label)
            shown = parts["older_lines"][0]
            cprefix = "- **user:** "
            self.assertTrue(shown.startswith(cprefix), label)
            cbody = shown[len(cprefix) :]
            self.assertIn(GOAL, cbody, label)
            self.assertTrue(cbody.startswith("GOAL:"), label)
            self.assertLessEqual(len(cbody), limit, label)
            return cbody

        cold_body = compact_body(cold_compact, "cold")
        warm_body = compact_body(warm_compact, "warm")
        self.assertEqual(cold_body, warm_body)

        detail = (
            f"sentence_len={len(sentence)} direct_len={len(direct)} "
            f"sentence_end={len(sentence)} tail_at={message.find(_TAIL_WORD)} "
            f"head_len={len(message[:limit])} head_has_tail={_TAIL_WORD in message[:limit]}"
        )
        with self.subTest(path="summary"):
            self.assertIn(
                _TAIL_WORD,
                body,
                f"summary lacks {_TAIL_WORD}; goal={GOAL in body} {detail}",
            )
            self.assertNotEqual(body, message[:limit])
            self.assertTrue(body.startswith("GOAL:"))
            self.assertTrue(body.endswith(_TAIL_WORD))
            self.assertLessEqual(len(body), limit)
            self.assertIn(GOAL, body)
            self.assertNotIn(sentence, body)
            self.assertLess(body.count(_MID_WORD), message[:limit].count(_MID_WORD))
            self.assertLess(body.count(_MID_WORD), message.count(_MID_WORD))
            self.assertEqual(body, kept)
            self.assertEqual(body, summary_clip(message))
            self.assertEqual(body, summary_clip(message, limit))
            self.assertEqual(summary_clip(message), summary_clip(message, limit))
        with self.subTest(path="compact"):
            self.assertIn(
                _TAIL_WORD,
                cold_body,
                f"older line lacks {_TAIL_WORD}; {detail}",
            )
            self.assertNotEqual(cold_body, message[:limit])
            self.assertTrue(cold_body.startswith("GOAL:"))
            self.assertTrue(cold_body.endswith(_TAIL_WORD))
            self.assertLessEqual(len(cold_body), limit)
            self.assertIn(GOAL, cold_body)
            self.assertNotIn(sentence, cold_body)
            self.assertLess(cold_body.count(_MID_WORD), message[:limit].count(_MID_WORD))
            self.assertLess(cold_body.count(_MID_WORD), message.count(_MID_WORD))
            self.assertEqual(cold_body, kept)
            self.assertEqual(cold_body, cl._prefix_clip(message))
            self.assertEqual(cold_body, cl._prefix_clip(message, limit))
            self.assertEqual(cl._prefix_clip(message), cl._prefix_clip(message, limit))
            self.assertEqual(cold_body, body)

    def test_a_wide_goal_sentence_inside_the_head_keeps_its_last_word_in_the_older_summary(self):
        """A goal sentence that ends inside the chat-history head keeps its opening and a later last word."""
        from memory.compaction import _clip_goal_sentence_and_later_word, _goal_sentence

        limit = 180
        opening = "GOAL: keep the login bug fixed "
        self.assertEqual(opening, f"{GOAL} ")
        raw = opening + (_MID_WORD + " ") * 18
        sentence = raw[:-1] + "."
        self.assertEqual(len(sentence), len(raw))
        self.assertEqual(len(sentence), 175)
        self.assertTrue(sentence.endswith("."))
        self.assertEqual(sentence.find("."), len(sentence) - 1)
        self.assertNotIn("!", sentence)
        self.assertNotIn("?", sentence)
        self.assertLessEqual(len(sentence), limit)
        self.assertLessEqual(sentence.find(".") + 1, limit)
        self.assertGreater(len(sentence), limit - 1 - len(_TAIL_WORD))
        direct = f"{sentence} {_TAIL_WORD}"
        self.assertEqual(len(direct), 184)
        self.assertGreater(len(direct), limit)
        self.assertEqual(_goal_opening_text(sentence), GOAL)
        self.assertEqual(sentence.count(_MID_WORD), 18)

        message = f"{sentence} {(_MID_WORD + ' ') * 6}{_TAIL_WORD}"
        self.assertEqual(len(message), 232)
        self.assertNotIn("\n", message)
        self.assertNotIn("\r", message)
        self.assertEqual(message.splitlines(), [message])
        self.assertEqual(message.find("GOAL:"), 0)
        self.assertTrue(message.startswith(sentence))
        self.assertEqual(message.count("."), 1)
        self.assertEqual(_goal_sentence(message), sentence)
        self.assertEqual(message[message.rfind(" ") + 1 :], _TAIL_WORD)
        self.assertEqual(message.find(_TAIL_WORD), 224)
        self.assertEqual(message.find(_TAIL_WORD), message.rfind(" ") + 1)
        self.assertGreater(message.find(_TAIL_WORD), limit)
        self.assertGreater(len(message), limit)
        self.assertEqual(len(message[:limit]), limit)
        self.assertIn(sentence, message[:limit])
        self.assertIn(GOAL, message[:limit])
        self.assertTrue(message[:limit].startswith(sentence[: len("GOAL:")]))
        self.assertNotIn(_TAIL_WORD, message[:limit])
        self.assertEqual(message[:limit].count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertEqual(message.count(_MID_WORD), 24)
        self.assertGreater(message.count(_MID_WORD), message[:limit].count(_MID_WORD))

        kept = _clip_goal_sentence_and_later_word(message, sentence, limit)
        self.assertIsNotNone(kept)
        self.assertLessEqual(len(kept), limit)
        self.assertIn(GOAL, kept)
        self.assertIn(_TAIL_WORD, kept)
        self.assertTrue(kept.startswith(GOAL))
        self.assertTrue(kept.endswith(_TAIL_WORD))
        self.assertLess(kept.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertNotEqual(kept, message[:limit])

        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        messages[0] = {"role": "user", "content": message}
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[0]["content"], message)
        self.assertEqual(messages[-1], {"role": "tool", "content": ASSERTION})
        older_count = len(messages) - 2
        self.assertEqual(len(messages), 18)
        self.assertEqual(older_count, 16)
        self.assertLess(0, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        head_line = f"- user: {message[:limit]}"
        self.assertEqual(len(head_line), 188)
        self.assertEqual(estimate_tokens(head_line), 63)
        self.assertEqual(
            (header_tokens, latest_tokens, summary_budget, len(header), len(ASSERTION)),
            (16, 8, 80, 46, 22),
        )
        self.assertLessEqual(header_tokens + estimate_tokens(head_line), summary_budget)
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertTrue(_stats["compacted"])
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertNotIn(_TAIL_WORD, ASSERTION)
        self.assertNotIn(message, recent)
        self.assertIn(ASSERTION, text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("role") or "") == "system"
            and str(row.get("content") or "").startswith("Earlier conversation")
        )
        self.assertIn(header, summary)
        self.assertNotIn(ASSERTION, summary)
        self.assertIn("older lines omitted", summary)
        first = summary.splitlines()[1]
        prefix = "- user: "
        self.assertTrue(first.startswith(prefix))
        body = first[len(prefix) :]
        self.assertIn(GOAL, body)
        self.assertTrue(body.startswith(GOAL))
        self.assertLessEqual(len(body), limit)
        detail = (
            f"older summary lacks {_TAIL_WORD}; goal={GOAL in body} "
            f"sentence_len={len(sentence)} direct_len={len(direct)} "
            f"sentence_end={len(sentence)} tail_at={message.find(_TAIL_WORD)} "
            f"head_len={len(message[:limit])} head_has_tail={_TAIL_WORD in message[:limit]} "
            f"body_mids={body.count(_MID_WORD)} sentence_mids={sentence.count(_MID_WORD)}"
        )
        self.assertIn(_TAIL_WORD, summary, detail)
        self.assertIn(_TAIL_WORD, body, detail)
        self.assertTrue(body.endswith(_TAIL_WORD), detail)
        self.assertLessEqual(len(body), limit, detail)
        self.assertIn(GOAL, body, detail)
        self.assertTrue(body.startswith(GOAL), detail)
        self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD), detail)
        self.assertLess(body.count(_MID_WORD), message.count(_MID_WORD), detail)
        self.assertNotEqual(body, message[:limit], detail)
        self.assertEqual(body, kept, detail)
        self.assertLessEqual(header_tokens + estimate_tokens(first), summary_budget)
        self.assertLess(summary.find(GOAL), summary.find(_TAIL_WORD))

    def test_a_later_wide_goal_sentence_shortens_so_its_last_word_fits_the_room(self):
        """A later older row shortens the 180-character later-word clip so TAILWORD fits the room."""
        from memory.compaction import _clip_goal_sentence_and_later_word, _goal_sentence

        limit = 180
        opening = "GOAL: keep the login bug fixed "
        self.assertEqual(opening, f"{GOAL} ")
        raw = opening + (_MID_WORD + " ") * 18
        sentence = raw[:-1] + "."
        self.assertEqual(len(sentence), len(raw))
        self.assertEqual(len(sentence), 175)
        self.assertTrue(sentence.endswith("."))
        self.assertEqual(sentence.find("."), len(sentence) - 1)
        self.assertNotIn("!", sentence)
        self.assertNotIn("?", sentence)
        self.assertLessEqual(len(sentence), limit)
        self.assertLessEqual(sentence.find(".") + 1, limit)
        self.assertGreater(len(sentence), limit - 1 - len(_TAIL_WORD))
        direct = f"{sentence} {_TAIL_WORD}"
        self.assertEqual(len(direct), 184)
        self.assertGreater(len(direct), limit)
        self.assertEqual(_goal_opening_text(sentence), GOAL)
        self.assertEqual(sentence.count(_MID_WORD), 18)

        message = f"{sentence} {(_MID_WORD + ' ') * 6}{_TAIL_WORD}"
        self.assertEqual(len(message), 232)
        self.assertNotIn("\n", message)
        self.assertNotIn("\r", message)
        self.assertEqual(message.splitlines(), [message])
        self.assertEqual(message.find("GOAL:"), 0)
        self.assertTrue(message.startswith(sentence))
        self.assertEqual(message.count("."), 1)
        self.assertEqual(_goal_sentence(message), sentence)
        self.assertEqual(message[message.rfind(" ") + 1 :], _TAIL_WORD)
        self.assertEqual(message.find(_TAIL_WORD), 224)
        self.assertEqual(message.find(_TAIL_WORD), message.rfind(" ") + 1)
        self.assertGreater(message.find(_TAIL_WORD), limit)
        self.assertGreater(len(message), limit)
        self.assertEqual(len(message[:limit]), limit)
        self.assertIn(sentence, message[:limit])
        self.assertIn(GOAL, message[:limit])
        self.assertNotIn(_TAIL_WORD, message[:limit])
        self.assertEqual(message[:limit].count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertEqual(message.count(_MID_WORD), 24)
        self.assertGreater(message.count(_MID_WORD), message[:limit].count(_MID_WORD))

        kept = _clip_goal_sentence_and_later_word(message, sentence, limit)
        self.assertIsNotNone(kept)
        self.assertEqual(len(kept), limit)
        self.assertEqual(kept.count(_MID_WORD), 17)
        self.assertLess(kept.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertTrue(kept.startswith(GOAL))
        self.assertTrue(kept.endswith(_TAIL_WORD))
        self.assertNotEqual(kept, message[:limit])
        clip_line = f"- user: {kept}"
        self.assertEqual(len(clip_line), 188)
        clip_tokens = estimate_tokens(clip_line)
        self.assertEqual(clip_tokens, 63)

        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        self.assertEqual(messages[0]["content"], GOAL)
        self.assertEqual(len(messages), 18)
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertEqual(goal_at, 9)
        self.assertGreater(goal_at, 0)
        self.assertLess(goal_at, len(messages) - 2)
        self.assertNotIn(goal_at, (len(messages) - 1, len(messages) - 2))
        messages[goal_at] = {"role": "user", "content": message}
        self.assertEqual(messages[0], {"role": "user", "content": GOAL})
        self.assertEqual(messages[goal_at], {"role": "user", "content": message})
        self.assertEqual(messages[-1], {"role": "tool", "content": ASSERTION})
        self.assertNotIn(_TAIL_WORD, str(messages[-2].get("content") or ""))
        self.assertNotIn(_TAIL_WORD, ASSERTION)
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        self.assertLess(goal_at, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        spent = header_tokens
        accepted = []
        skipped = []
        room = None
        for index, row in enumerate(messages[:older_count]):
            role = row.get("role") or "user"
            raw = str(row.get("content") or "").replace("\n", " ").strip()
            if not raw:
                continue
            if index == goal_at:
                room = summary_budget - spent
                break
            line = _older_summary_line(role, raw, room=summary_budget - spent)
            cost = estimate_tokens(line)
            if spent + cost <= summary_budget:
                spent += cost
                accepted.append((index, cost, line))
            else:
                skipped.append((index, cost))
        self.assertIsNotNone(room)
        self.assertEqual([item[0] for item in accepted], [0])
        login_line = accepted[0][2]
        login_tokens = accepted[0][1]
        self.assertEqual(login_line, f"- user: {GOAL}")
        self.assertEqual(login_tokens, 13)
        self.assertEqual(spent, header_tokens + login_tokens)
        self.assertEqual(spent, 29)
        self.assertEqual(room, summary_budget - spent)
        self.assertEqual(len(skipped), goal_at - 1)
        self.assertEqual(sorted(cost for _index, cost in skipped), [63, 63, 63, 63, 65, 65, 65, 65])
        self.assertTrue(all(cost > room for _index, cost in skipped))
        counts = (
            f"header={header_tokens} login={login_tokens} clip={clip_tokens} "
            f"latest={latest_tokens} budget={summary_budget} room={room} "
            f"spent={spent} skipped={len(skipped)}"
        )
        self.assertEqual(
            (header_tokens, login_tokens, latest_tokens, summary_budget, spent, room, clip_tokens),
            (16, 13, 8, 80, 29, 51, 63),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertEqual(header_tokens + login_tokens + room, summary_budget, counts)
        self.assertGreater(clip_tokens, room, counts)
        self.assertEqual(summary_budget - spent, room, counts)
        best_limit = None
        best_clip = None
        for shorter_limit in range(179, 0, -1):
            shorter = _clip_goal_sentence_and_later_word(message, sentence, shorter_limit)
            if (
                shorter
                and shorter.startswith(GOAL)
                and shorter.endswith(_TAIL_WORD)
                and estimate_tokens(f"- user: {shorter}") <= room
            ):
                best_limit = shorter_limit
                best_clip = shorter
                break
        self.assertEqual(best_limit, 145, counts)
        self.assertEqual(len(best_clip), 145)
        self.assertLess(len(best_clip), limit)
        self.assertLess(len(best_clip), len(kept))
        self.assertEqual(best_clip.count(_MID_WORD), 13)
        self.assertLess(best_clip.count(_MID_WORD), kept.count(_MID_WORD))
        self.assertLess(best_clip.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(best_clip.count(_MID_WORD), message.count(_MID_WORD))
        self.assertTrue(best_clip.startswith(GOAL))
        self.assertTrue(best_clip.endswith(_TAIL_WORD))
        self.assertNotEqual(best_clip, kept)
        self.assertNotEqual(best_clip, message[:limit])
        fitted_line = f"- user: {best_clip}"
        fitted_tokens = estimate_tokens(fitted_line)
        self.assertEqual(fitted_tokens, 51, counts)
        self.assertLessEqual(fitted_tokens, room, counts)
        self.assertEqual(fitted_tokens, room, counts)
        self.assertEqual(header_tokens + login_tokens + fitted_tokens, summary_budget, counts)
        longer = _clip_goal_sentence_and_later_word(message, sentence, best_limit + 1)
        self.assertIsNotNone(longer)
        self.assertTrue(longer.startswith(GOAL))
        self.assertTrue(longer.endswith(_TAIL_WORD))
        self.assertGreater(estimate_tokens(f"- user: {longer}"), room, counts)
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertTrue(_stats["compacted"])
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        self.assertNotIn(_TAIL_WORD, ASSERTION)
        self.assertNotIn(message, recent)
        self.assertIn(ASSERTION, text)
        self.assertIn(GOAL, text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("role") or "") == "system"
            and str(row.get("content") or "").startswith("Earlier conversation")
        )
        self.assertIn(header, summary)
        self.assertNotIn(ASSERTION, summary)
        self.assertIn("older lines omitted", summary)
        self.assertNotIn(_MIDDLE, summary)
        lines = summary.splitlines()
        self.assertEqual(lines[1], login_line)
        detail = (
            f"older summary lacks {_TAIL_WORD}; goal={GOAL in summary} "
            f"room={room} clip_tokens={clip_tokens} shorter_tokens={fitted_tokens} "
            f"shorter_len={len(best_clip)} sentence_len={len(sentence)} "
            f"direct_len={len(direct)} tail_at={message.find(_TAIL_WORD)} "
            f"head_has_tail={_TAIL_WORD in message[:limit]}"
        )
        self.assertIn(_TAIL_WORD, summary, detail)
        self.assertIn(_TAIL_WORD, text, detail)
        self.assertEqual(summary.count(GOAL), 2)
        self.assertEqual(summary.count(_TAIL_WORD), 1)
        self.assertLess(summary.find(GOAL), summary.find(_TAIL_WORD))
        self.assertLess(text.find(GOAL), text.find(_TAIL_WORD))
        self.assertLess(text.find(_TAIL_WORD), text.find(ASSERTION))
        kept_lines = [line for line in lines if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept_lines, [login_line, fitted_line])
        body = kept_lines[1][len("- user: ") :]
        self.assertEqual(body, best_clip, detail)
        self.assertLess(len(body), limit)
        self.assertLess(len(body), len(kept))
        self.assertTrue(body.startswith(GOAL))
        self.assertTrue(body.endswith(_TAIL_WORD))
        self.assertLessEqual(estimate_tokens(kept_lines[1]), room)
        self.assertEqual(estimate_tokens(kept_lines[1]), fitted_tokens)
        self.assertLess(body.count(_MID_WORD), kept.count(_MID_WORD))
        self.assertLess(body.count(_MID_WORD), sentence.count(_MID_WORD))
        self.assertLess(body.count(_MID_WORD), message.count(_MID_WORD))
        self.assertNotEqual(body, message[:limit])
        self.assertNotEqual(body, kept)
        produced = _older_summary_line("user", message, room=room)
        self.assertEqual(produced, fitted_line, counts)
        self.assertLessEqual(estimate_tokens(produced), room, counts)
        self.assertLessEqual(
            header_tokens + login_tokens + estimate_tokens(kept_lines[1]),
            summary_budget,
        )

    def test_a_later_wide_goal_keeps_its_opening_when_the_room_is_one_token(self):
        """A 63-token first clip leaves one token, so it shrinks until the later opening and TAILWORD fit."""
        from memory.compaction import _clip_goal_sentence_and_later_word, _clip_goal_sentence_ends, _goal_sentence

        limit = 180
        opening = f"{GOAL} "
        raw = opening + (_MID_WORD + " ") * 18
        sentence = raw[:-1] + "."
        self.assertEqual(len(sentence), 175)
        self.assertLessEqual(sentence.find(".") + 1, limit)
        self.assertGreater(len(sentence), limit - 1 - len(_END_WORD))
        login_direct = f"{sentence} {_END_WORD}"
        self.assertEqual(len(login_direct), 183)
        self.assertGreater(len(login_direct), limit)
        login_message = f"{sentence} {(_MID_WORD + ' ') * 6}{_END_WORD}"
        self.assertEqual(len(login_message), 231)
        self.assertEqual(_goal_sentence(login_message), sentence)
        self.assertEqual(login_message.find(_END_WORD), 224)
        self.assertGreater(login_message.find(_END_WORD), limit)
        self.assertNotIn(_END_WORD, login_message[:limit])
        self.assertIn(sentence, login_message[:limit])
        login_kept = _clip_goal_sentence_and_later_word(login_message, sentence, limit)
        self.assertIsNotNone(login_kept)
        self.assertEqual(len(login_kept), limit)
        self.assertTrue(login_kept.startswith(GOAL))
        self.assertTrue(login_kept.endswith(_END_WORD))
        login_clip_line = f"- user: {login_kept}"
        self.assertEqual(estimate_tokens(login_clip_line), 63)

        signup_opening = f"{_SIGNUP} "
        signup_raw = signup_opening + (_MID_WORD + " ") * 18
        signup_sentence = signup_raw[:-1] + "."
        self.assertEqual(len(signup_sentence), 176)
        self.assertLessEqual(signup_sentence.find(".") + 1, limit)
        self.assertGreater(len(signup_sentence), limit - 1 - len(_TAIL_WORD))
        signup_direct = f"{signup_sentence} {_TAIL_WORD}"
        self.assertEqual(len(signup_direct), 185)
        self.assertGreater(len(signup_direct), limit)
        signup_message = f"{signup_sentence} {(_MID_WORD + ' ') * 6}{_TAIL_WORD}"
        self.assertEqual(len(signup_message), 233)
        self.assertEqual(_goal_sentence(signup_message), signup_sentence)
        self.assertEqual(signup_message.find(_TAIL_WORD), 225)
        self.assertGreater(signup_message.find(_TAIL_WORD), limit)
        self.assertNotIn(_TAIL_WORD, signup_message[:limit])
        self.assertEqual(_goal_opening_text(signup_sentence), _SIGNUP)
        signup_kept = _clip_goal_sentence_and_later_word(signup_message, signup_sentence, limit)
        self.assertIsNotNone(signup_kept)
        self.assertEqual(len(signup_kept), limit)
        self.assertEqual(estimate_tokens(f"- user: {signup_kept}"), 63)
        self.assertTrue(signup_kept.endswith(_TAIL_WORD))
        self.assertNotIn(_END_WORD, signup_message)
        self.assertNotIn(_TAIL_WORD, login_message)

        plan = {"reliable": True, "context_tokens": 2048}
        budget = context_budgets_for("local", plan)["history_tokens"]
        self.assertEqual(budget, 0)
        messages = _transcript({"role": "tool", "content": ASSERTION})
        goal_at = next(
            index
            for index, row in enumerate(messages)
            if str(row.get("content") or "").startswith(f"{_MIDDLE} ")
        )
        self.assertEqual(goal_at, 9)
        self.assertLess(goal_at, len(messages) - 2)
        messages[0] = {"role": "user", "content": login_message}
        messages[goal_at] = {"role": "user", "content": signup_message}
        self.assertEqual(messages[-1], {"role": "tool", "content": ASSERTION})
        older_count = len(messages) - 2
        self.assertEqual(older_count, 16)
        self.assertLess(goal_at, older_count)
        header = f"Earlier conversation ({older_count} messages, compacted):"
        header_tokens = estimate_tokens(header)
        latest_tokens = estimate_tokens(ASSERTION)
        summary_budget = max(80, budget - latest_tokens - 40)
        spent = header_tokens
        accepted = []
        skipped = []
        room = None
        for index, row in enumerate(messages[:older_count]):
            role = row.get("role") or "user"
            raw_line = str(row.get("content") or "").replace("\n", " ").strip()
            if not raw_line:
                continue
            if index == goal_at:
                room = summary_budget - spent
                break
            line = _older_summary_line(role, raw_line, room=summary_budget - spent)
            cost = estimate_tokens(line)
            if spent + cost <= summary_budget:
                spent += cost
                accepted.append((index, cost, line))
            else:
                skipped.append((index, cost))
        self.assertIsNotNone(room)
        self.assertEqual([item[0] for item in accepted], [0])
        self.assertEqual(accepted[0][2], login_clip_line)
        self.assertEqual(accepted[0][1], 63)
        self.assertEqual(spent, header_tokens + 63)
        self.assertEqual(room, summary_budget - spent)
        self.assertEqual(len(skipped), goal_at - 1)
        self.assertEqual(sorted(cost for _index, cost in skipped), [63, 63, 63, 63, 65, 65, 65, 65])
        bare_line = f"- user: GOAL: {_TAIL_WORD}"
        opening_body = f"{_SIGNUP} {_TAIL_WORD}"
        opening_line = f"- user: {opening_body}"
        bare_tokens = estimate_tokens(bare_line)
        opening_tokens = estimate_tokens(opening_line)
        counts = (
            f"header={header_tokens} clip=63 latest={latest_tokens} "
            f"budget={summary_budget} room={room} spent={spent} "
            f"bare={bare_tokens} opening_line={opening_tokens}"
        )
        self.assertEqual(
            (header_tokens, latest_tokens, summary_budget, spent, room, bare_tokens, opening_tokens),
            (16, 8, 80, 79, 1, 8, 16),
            counts,
        )
        self.assertEqual(len(header), 46, counts)
        self.assertEqual(len(ASSERTION), 22, counts)
        self.assertLess(room, opening_tokens, counts)
        self.assertLess(room, bare_tokens, counts)
        self.assertLess(room, estimate_tokens(opening_body), counts)
        self.assertGreater(estimate_tokens(f"- user: {signup_kept}"), room, counts)
        self.assertLessEqual(header_tokens + 63, summary_budget)
        best_earlier = None
        best_limit = None
        for shorter_limit in range(len(login_kept) - 1, 0, -1):
            shorter = _clip_goal_sentence_ends(login_kept, shorter_limit)
            if not (
                shorter.startswith("GOAL:")
                and shorter.endswith(_END_WORD)
                and len(shorter) < len(login_kept)
            ):
                continue
            cost = estimate_tokens(f"- user: {shorter}")
            if header_tokens + cost + opening_tokens <= summary_budget:
                best_earlier = shorter
                best_limit = shorter_limit
                break
        self.assertIsNotNone(best_earlier, counts)
        self.assertEqual(best_limit, 136, counts)
        self.assertEqual(len(best_earlier), 136, counts)
        self.assertEqual(best_earlier.count(_MID_WORD), 12, counts)
        self.assertLess(best_earlier.count(_MID_WORD), login_kept.count(_MID_WORD))
        self.assertTrue(best_earlier.startswith(GOAL))
        self.assertTrue(best_earlier.endswith(_END_WORD))
        self.assertNotIn(_TAIL_WORD, best_earlier)
        earlier_tokens = estimate_tokens(f"- user: {best_earlier}")
        self.assertEqual(earlier_tokens, 48, counts)
        self.assertEqual(header_tokens + earlier_tokens + opening_tokens, summary_budget, counts)
        longer = _clip_goal_sentence_ends(login_kept, best_limit + 1)
        self.assertGreater(estimate_tokens(f"- user: {longer}") + opening_tokens + header_tokens, summary_budget)
        self.assertEqual(len(opening_body), 40)
        self.assertEqual(opening_body.count(_MID_WORD), 0)
        self.assertTrue(opening_body.startswith(_SIGNUP))
        self.assertTrue(opening_body.endswith(_TAIL_WORD))
        self.assertLess(len(opening_body), limit)
        full = sum(estimate_tokens(str(row["content"])) for row in messages)
        self.assertGreater(full, budget)
        packed, _stats = compact_history(messages, token_budget=budget)
        text = "\n".join(str(row.get("content") or "") for row in packed)
        self.assertLess(estimate_tokens(text), full)
        self.assertTrue(_stats["compacted"])
        recent = [row.get("content") for row in packed if row.get("role") != "system"]
        self.assertEqual(recent, [ASSERTION])
        detail = (
            f"endword={_END_WORD in text} tail={_TAIL_WORD in text} "
            f"login={GOAL in text} signup={_SIGNUP in text} room={room} "
            f"bare={bare_tokens} opening_line={opening_tokens} clip=63"
        )
        self.assertIn(_END_WORD, text, detail)
        self.assertIn(_TAIL_WORD, text, detail)
        self.assertIn(GOAL, text, detail)
        self.assertIn(_SIGNUP, text, detail)
        self.assertIn(ASSERTION, text, detail)
        self.assertLess(text.find(_END_WORD), text.find(_TAIL_WORD), detail)
        self.assertLess(text.find(GOAL), text.find(_SIGNUP), detail)
        self.assertLess(text.find(_TAIL_WORD), text.find(ASSERTION), detail)
        self.assertNotIn(_MIDDLE, text)
        summary = next(
            str(row.get("content") or "")
            for row in packed
            if str(row.get("role") or "") == "system"
            and str(row.get("content") or "").startswith("Earlier conversation")
        )
        self.assertIn(header, summary)
        self.assertNotIn(ASSERTION, summary)
        self.assertIn("older lines omitted", summary)
        kept_lines = [line for line in summary.splitlines() if line.startswith("- ") and "omitted" not in line]
        self.assertEqual(kept_lines, [f"- user: {best_earlier}", opening_line], detail)
        earlier_body = kept_lines[0][len("- user: ") :]
        later_body = kept_lines[1][len("- user: ") :]
        self.assertEqual(earlier_body, best_earlier, detail)
        self.assertEqual(later_body, opening_body, detail)
        self.assertLess(len(earlier_body), limit)
        self.assertLess(len(later_body), limit)
        self.assertNotEqual(later_body, signup_kept)
        self.assertTrue(earlier_body.startswith(GOAL))
        self.assertTrue(earlier_body.endswith(_END_WORD))
        self.assertTrue(later_body.startswith(_SIGNUP))
        self.assertTrue(later_body.endswith(_TAIL_WORD))
        self.assertLessEqual(
            header_tokens + estimate_tokens(kept_lines[0]) + estimate_tokens(kept_lines[1]),
            summary_budget,
        )
        produced = _older_summary_line("user", signup_message, room=room)
        self.assertEqual(produced, opening_line, counts)
        self.assertGreater(estimate_tokens(produced), room, counts)
        self.assertNotEqual(produced, f"- user: {signup_kept}")
        self.assertLessEqual(
            header_tokens + estimate_tokens(kept_lines[0]) + estimate_tokens(produced),
            summary_budget,
        )
