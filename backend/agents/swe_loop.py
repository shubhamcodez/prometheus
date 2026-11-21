"""
SWE coding loop: localize → patch → test → critic.

This is the inner harness that SWE-bench / Aider-style tasks actually reward:
compact tools, overlay isolation, deterministic tests, and a separate critic.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Optional

from agents.models import chat_completion_limit_kwargs, get_llm_client, should_omit_temperature
from canonical_json import canonical_json
from tools.artifact_store import new_run_id, write_artifact
from tools.diagnostics import lsp_check_python, run_python_tests, syntax_check_python
from tools.localize import localize
from tools.overlay_workspace import OverlayWorkspace
from tools.project_rules import load_project_rules

from .swe_tools import catalog_prompt, dispatch

_MAX_STEPS = 36  # QA-56: 18 was binding on real repos (7/8 SWE-Gym runs hit it with no patch)
_LOOKUP_STEPS = 10
_REPORT_STEPS = 10
_READ_NUDGE = 6  # read-only steps before a soft "patch now" nudge (not a hard refuse)
_READ_BLOCK = 20  # F11: nudge/budget signal only — reads are not refused after N steps
_FORCE_EDIT_LEFT = 10  # F11: budget nudge only — discovery is not closed / edits are not forced
_PATCH_ONLY_LEFT = 3  # QA-64: last model turns with no write get a stronger nudge
_COPY_READS = 6  # retained for nudge copy; no longer gates a hard discovery close (F11)
_INLINE_RESULT = 12_000  # tool results up to this many chars stay in the prompt (QA-56)
_CRITIC_RETRIES = 2
_TOOL_RESULT_CHARS = 7000

_SWE_SYSTEM = """You are Prometheus's software engineering agent. You solve real repository tasks with tools.

Stable workflow (do not skip):
1. Localize with search (symbol index: definitions, callers), grep, read_file, and git_history (log/blame) until you know the exact files and lines.
2. update_plan with 3–8 concrete steps.
3. apply_patch with a unique old string. Prefer surgical edits over rewrite.
4. After each patch, fix LSP / syntax diagnostics before run_tests. finish is refused while those diagnostics still fail.
5. run_tests after edits. If tests fail, read the failure and patch again.
6. When the user asked to run, train, or check a project file, call run_file on that relative path and read its stdout before finish. run_file sees edits that are not on disk yet. If that run fails and the user asked to fix it, patch the file and run_file again until it exits 0. finish is refused while that run is still failing. run_python cannot import this project. run_script is only a harness script under scripts/.
7. finish only when tests pass, syntax and LSP are clean, or you have a hard blocker. The finish summary is not proof; the harness checks the tools.

When a folder is open in coding mode, every file change stays inside that folder unless the user named another location.

The coding harness names the file open in the editor and any file the user mentioned. Those mentions were already located with a path match and grep. Read that file, then edit it. A selection is the span to change when the user says this or the selection. Other open tabs are listed; an unsaved tab is already the text to patch. Use apply_patch for source and markdown. Use edit_docx, edit_pdf, edit_pptx, edit_xlsx, or edit_image for those formats. edit_image stamps png, jpeg, gif, webp, and bmp. A question does not get a patch.

Output one or more JSON objects and no markdown. Every object in the reply runs, in order, before the next turn.
{"tool": "<name>", "args": { ... }}

Tools:
"""

_CRITIC_SYSTEM = """You are a strict code critic. Do not write code. Judge whether the task is done.

Reply ONLY JSON:
{"score": 0.0-1.0, "passed": true|false, "issues": ["..."], "retry_instructions": "what to fix, or empty if passed"}

Rules:
- passed=true only if tests passed, or there are no tests AND syntax/LSP are clean AND the goal is visibly implemented.
- If tests failed or LSP reports errors, passed must be false.
- Be specific in retry_instructions (file + what is still wrong).
"""


def _hunk_approval_choices(error: str, hunks: list) -> str:
    """Clickable slash commands, one per hunk, so the pause can be approved from the chat."""
    match = re.search(r"Approve hunks ([0-9, ]+) of (\S+) before", error or "")
    ids = [str(item) for item in hunks if str(item).strip()]
    path = ""
    if match:
        path = match.group(2)
        if not ids:
            ids = [part.strip() for part in match.group(1).split(",") if part.strip()]
    if not path or not ids:
        return ""
    lines = "\n".join(f"/hunk approve {path} {hid}" for hid in ids[:8])
    return f"\n\n```choices\n{lines}\n```"


def _pause_choices(result: dict) -> str:
    """Buttons for a hunk, a hook, or one MCP tool."""
    error = str(result.get("error") or "")
    choices = _hunk_approval_choices(error, result.get("hunks") or [])
    if choices:
        return choices
    if result.get("hook"):
        return "\n\n```choices\n/hook approve\n```"
    mcp = re.search(r"Approve MCP tool (\S+)/(\S+) before", error)
    if mcp:
        return f"\n\n```choices\n/mcp approve {mcp.group(1)} {mcp.group(2)}\n```"
    return ""


def _first_json_object(text: str) -> str:
    """The first balanced object. A greedy brace match would swallow a second tool call."""
    start = text.find("{")
    if start < 0:
        return ""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return ""


def _parse_tool_call(raw: str) -> Optional[dict[str, Any]]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        blob = _first_json_object(text)
        if not blob:
            return None
        try:
            obj = json.loads(blob)
        except json.JSONDecodeError:
            return None
    if not isinstance(obj, dict):
        return None
    if "tool" not in obj and "name" in obj:
        obj["tool"] = obj.get("name")
    if not obj.get("tool"):
        return None
    args = obj.get("args")
    if args is None:
        args = {k: v for k, v in obj.items() if k not in ("tool", "name")}
    if not isinstance(args, dict):
        args = {}
    return {"tool": str(obj.get("tool")), "args": args}


def _parse_tool_calls(raw: str) -> list[dict[str, Any]]:
    """Every tool object in one reply. A model often sends several at once."""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    calls: list[dict[str, Any]] = []
    rest = text
    while rest and len(calls) < 8:
        blob = _first_json_object(rest)
        if not blob:
            break
        call = _parse_tool_call(blob)
        if call:
            calls.append(call)
        idx = rest.find(blob)
        rest = rest[idx + len(blob) :]
    return calls


def _edit_lines(before: str, after: str) -> set[int]:
    """1-based lines in `after` that this edit inserted or replaced."""
    import difflib

    changed: set[int] = set()
    matcher = difflib.SequenceMatcher(a=before.splitlines(), b=after.splitlines())
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if j1 == j2:
            changed.add(j1 + 1)
        else:
            changed.update(range(j1 + 1, j2 + 1))
    return changed


def _collection_errors_only(tests: Optional[dict[str, Any]]) -> bool:
    """The suite never ran assertions. Import and collection errors do not judge the patch."""
    if not isinstance(tests, dict) or tests.get("passed") or tests.get("skipped"):
        return False
    summary = str(tests.get("summary") or "")
    if not summary or "AssertionError" in summary or "FAILED" in summary:
        return False
    return "ERROR" in summary


def _red_suite(tests: Any) -> bool:
    """Assertions ran and failed. A skip or a collection error is not a red suite."""
    if not isinstance(tests, dict) or tests.get("passed") is not False or tests.get("skipped"):
        return False
    return not _collection_errors_only(tests)


# Unittest's empty run. ``Ran 1 test`` and ``Ran 2 tests`` collected tests.
_RAN_ZERO_TESTS = re.compile(r"\bran 0 tests\b")
# Pytest's zero pass count. ``1 passed``, ``2 passed``, and ``10 passed`` ran tests.
_ZERO_PASSED = re.compile(r"\b0 passed\b")
# Jest's empty summary line. ``No tests found in the docs`` is a different sentence.
_NO_TESTS_FOUND = re.compile(r"(?m)^no tests found$")
# Mocha's empty summary. ``1 passing`` and ``10 passing`` ran tests.
_ZERO_PASSING = re.compile(r"\b0 passing\b")
# Go's empty package marker. An ok line with a duration ran tests.
# The words "no test files" without these brackets are not this marker.
_NO_TEST_FILES = re.compile(r"\[no test files\]")
# A runner count of zero. ``running 1 test``, ``running 2 tests``, and
# ``running 10 tests`` ran tests.
_RUNNING_ZERO_TESTS = re.compile(r"\brunning 0 tests\b")
# A non-zero failed count. ``0 failed`` and ``1 passed, 0 failed`` are not this.
# ``1 failed``, ``2 failed``, ``10 failed``, and ``100 failed`` are. This is
# not an empty-run signal.
_NONZERO_FAILED = re.compile(r"\b[1-9]\d* failed\b")
# A non-zero error count. ``0 errors`` and ``1 passed, 0 errors`` are not this.
# ``1 error``, ``2 errors``, ``10 errors``, and ``100 errors`` are.
# ``10 errors`` matches as ten. It is not matched as ``0 errors``.
# ``1 passed, 0 failed`` is not this. This is not an empty-run signal.
_NONZERO_ERRORS = re.compile(r"\b[1-9]\d* errors?\b")
# A non-zero Mocha failing count. ``0 failing`` and ``1 passing`` are not this.
# ``1 failing``, ``2 failing``, ``10 failing``, and ``100 failing`` are.
# ``10 failing`` matches as ten. It is not matched as ``0 failing``.
# ``1 passing, 0 failing`` is not this. This is not an empty-run signal.
_NONZERO_FAILING = re.compile(r"\b[1-9]\d* failing\b")
# Go's failure markers. The line FAIL and the prefix --- FAIL:.
# A line that is only PASS is not this. ``1 passed`` is not this.
# ``0 failing`` and ``1 passing`` are not this. The letters FAIL inside
# another word are not this. ``FAILSAFE`` and ``FAILURE`` do not match.
# A sentence that contains the word FAIL but is not the line FAIL is not
# this. ``--- FAILURE:`` is not the prefix. This is not an empty-run signal.
_GO_FAIL_LINE = re.compile(r"(?m)^FAIL$")
_GO_FAIL_PREFIX = re.compile(r"(?m)^--- FAIL:")
# Cargo's failure result line. ``test result: FAILED`` is not a pass.
# ``test result: ok`` is not this. The line ``PASS`` is not this.
# ``1 passed`` is not this. ``FAILSAFE`` is not this. A sentence that
# contains the word FAIL is not this. This is not an empty-run signal.
_CARGO_RESULT_FAILED = re.compile(r"(?m)^test result: FAILED$")


def _no_tests_collected(tests: Any) -> bool:
    """The suite collected nothing. A true ok or passed flag does not make this a pass.

    Pytest exit 5, ``collected 0 items``, and ``no tests ran`` are the signals.
    Unittest's ``Ran 0 tests`` is a signal too. A pytest summary of ``0 passed``
    is a signal too. Jest's summary line ``No tests found`` is a signal too.
    Mocha's ``0 passing`` is a signal too. Go's ``[no test files]`` is a signal
    too. ``running 0 tests`` is a signal too. ``Ran 1 test``, ``Ran 2 tests``,
    ``1 passed``, ``2 passed``, ``10 passed``, ``1 passing``, and ``10 passing``
    collected tests. ``running 1 test``, ``running 2 tests``, and
    ``running 10 tests`` collected tests.
    ``No tests found in the docs`` is not that line. A Go ok line with a
    duration is not the empty-package marker. A sentence that only says
    "no test files" is not that marker.
    An assertion failure does not match. A skipped run is not this.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    code = tests.get("returncode")
    try:
        if code is not None and int(code) == 5:
            return True
    except (TypeError, ValueError):
        pass
    text = "\n".join(
        str(tests.get(key) or "") for key in ("summary", "stdout", "stderr", "error")
    ).lower()
    if "collected 0 items" in text or "no tests ran" in text:
        return True
    return (
        _RAN_ZERO_TESTS.search(text) is not None
        or _ZERO_PASSED.search(text) is not None
        or _NO_TESTS_FOUND.search(text) is not None
        or _ZERO_PASSING.search(text) is not None
        or _NO_TEST_FILES.search(text) is not None
        or _RUNNING_ZERO_TESTS.search(text) is not None
    )


def _assertion_failure_line(tests: Any) -> bool:
    """The observation contains ``AssertionError:``.

    A true ``passed`` flag does not hide that line. The word AssertionError
    inside a longer passing sentence, with no ``AssertionError:`` line, is
    not this. ``1 passed`` and ``Ran 1 test`` with no such line are not this.
    This is not an empty-run signal.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    text = "\n".join(
        str(tests.get(key) or "") for key in ("summary", "stdout", "stderr", "error")
    )
    return "AssertionError:" in text


def _nonzero_failed_count(tests: Any) -> bool:
    """The observation names a non-zero failed count.

    ``1 failed``, ``2 failed``, ``10 failed``, and ``100 failed`` are this.
    ``0 failed`` is not. ``1 passed, 0 failed`` is not. A skipped run is not
    this. A line ``AssertionError:`` is not required. This is not an empty-run
    signal.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    text = "\n".join(
        str(tests.get(key) or "") for key in ("summary", "stdout", "stderr", "error")
    ).lower()
    return _NONZERO_FAILED.search(text) is not None


def _nonzero_error_count(tests: Any) -> bool:
    """The observation names a non-zero error count.

    ``1 error``, ``2 errors``, ``10 errors``, and ``100 errors`` are this.
    ``0 errors`` is not. ``1 passed, 0 errors`` is not. ``1 passed, 0 failed``
    is not. A skipped run is not this. A line ``AssertionError:`` is not
    required. ``10 errors`` matches as ten and is not matched as ``0 errors``.
    This is not an empty-run signal.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    text = "\n".join(
        str(tests.get(key) or "") for key in ("summary", "stdout", "stderr", "error")
    ).lower()
    return _NONZERO_ERRORS.search(text) is not None


def _nonzero_failing_count(tests: Any) -> bool:
    """The observation names a non-zero Mocha failing count.

    ``1 failing``, ``2 failing``, ``10 failing``, and ``100 failing`` are this.
    ``0 failing`` is not. ``1 passing`` is not. ``1 passing, 0 failing`` is not.
    A skipped run is not this. A line ``AssertionError:`` is not required.
    ``10 failing`` matches as ten and is not matched as ``0 failing``.
    This is not an empty-run signal.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    text = "\n".join(
        str(tests.get(key) or "") for key in ("summary", "stdout", "stderr", "error")
    ).lower()
    return _NONZERO_FAILING.search(text) is not None


def _go_fail_marker(tests: Any) -> bool:
    """The observation has Go's line ``FAIL`` or the prefix ``--- FAIL:``.

    ``PASS`` is not this. ``1 passed`` is not this. ``0 failing`` and
    ``1 passing`` are not this. A prose sentence that contains the letters
    FAIL inside another word is not this. ``The FAILSAFE latch held.`` is
    not this. ``Read the FAILURE note.`` is not this. A sentence that
    contains the word FAIL but is not that line, such as
    ``Do not FAIL this sentence.``, is not this. ``--- FAILURE:`` is not
    the prefix. A skipped run is not this. This is not an empty-run signal.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    text = "\n".join(
        str(tests.get(key) or "") for key in ("summary", "stdout", "stderr", "error")
    )
    return _GO_FAIL_LINE.search(text) is not None or _GO_FAIL_PREFIX.search(text) is not None


def _cargo_result_failed(tests: Any) -> bool:
    """The observation has Cargo's line ``test result: FAILED``.

    ``test result: ok`` is not this. The line ``PASS`` is not this.
    ``1 passed`` is not this. ``The FAILSAFE latch held.`` is not this.
    ``Do not FAIL this sentence.`` is not this. A skipped run is not this.
    This is not an empty-run signal.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    text = "\n".join(
        str(tests.get(key) or "") for key in ("summary", "stdout", "stderr", "error")
    )
    return _CARGO_RESULT_FAILED.search(text) is not None


def _returncode_one(tests: Any) -> bool:
    """The process exited with a non-zero code.

    A true ``passed`` flag does not hide that exit. The text ``1 passed``
    does not hide it. Returncode 0 is not this. A missing returncode is
    not this. A boolean is not this. A skipped run is not this.
    This is not an empty-run signal.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    code = tests.get("returncode")
    if code is None or isinstance(code, bool):
        return False
    try:
        return int(code) != 0
    except (TypeError, ValueError):
        return False


def _ok_false(tests: Any) -> bool:
    """The tool reported ``ok: false`` or integer ``ok: 0``.

    A true ``passed`` flag does not hide that. Returncode 0 does not hide
    it. The text ``1 passed`` does not hide it. ``ok: true`` is not this.
    A missing ``ok`` is not this. A skipped run is not this. A boolean
    returncode is not this. Integer 0 is this. Boolean ``False`` is this.
    Boolean ``True`` is not this. This is not an empty-run signal and it
    is not a returncode check.
    """
    if not isinstance(tests, dict) or tests.get("skipped"):
        return False
    ok = tests.get("ok")
    if ok is False:
        return True
    return type(ok) is int and ok == 0


def _passed_suite(tests: Any) -> bool:
    """Assertions ran and passed. A skip, a missing run, or collection-only is not this.

    A run that collected no tests is not this either, including ``Ran 0 tests``,
    a summary of ``0 passed``, the line ``No tests found``, ``0 passing``,
    ``[no test files]``, and ``running 0 tests``.
    An observation that contains ``AssertionError:`` is not this, even when
    ``passed`` is true. The word AssertionError in a longer passing sentence,
    with no ``AssertionError:`` line, is still a pass. ``1 passed`` and
    ``Ran 1 test`` with no such line are still a pass.
    A non-zero failed count is not this, even when ``passed`` is true.
    ``1 failed``, ``2 failed``, and ``10 failed`` are not a pass. ``0 failed``
    and ``1 passed, 0 failed`` are still a pass.
    A non-zero error count is not this, even when ``passed`` is true.
    ``1 error``, ``2 errors``, and ``10 errors`` are not a pass. ``0 errors``
    and ``1 passed, 0 errors`` are still a pass.
    A non-zero Mocha failing count is not this, even when ``passed`` is true.
    ``1 failing``, ``2 failing``, and ``10 failing`` are not a pass.
    ``0 failing`` and ``1 passing`` are still a pass.
    Go's line ``FAIL`` and a line that starts with ``--- FAIL:`` are not this,
    even when ``passed`` is true. The line ``PASS`` is still a pass.
    ``1 passed`` is still a pass. A prose sentence that contains the letters
    FAIL inside another word is still a pass.
    Cargo's line ``test result: FAILED`` is not this, even when ``passed``
    is true. ``test result: ok`` is still a pass. The line ``PASS`` and
    ``1 passed`` are still a pass. ``FAILSAFE`` is still a pass.
    A non-zero returncode is not this, even when ``passed`` is true and the
    text is ``1 passed``. Returncode 0 is still a pass. A missing
    returncode is still a pass. Pytest exit 5 is still not a pass.
    ``ok: false`` is not this, even when ``passed`` is true, the returncode
    is 0, and the text is ``1 passed``. Integer ``ok: 0`` is not this
    either. ``ok: true`` is still a pass. A missing ``ok`` is still a pass.
    Same suite check as completion_record's tests_passed. It does not read the
    critic and it does not by itself mark the run verified.
    """
    return (
        isinstance(tests, dict)
        and bool(tests.get("passed"))
        and not tests.get("skipped")
        and not _collection_errors_only(tests)
        and not _no_tests_collected(tests)
        and not _assertion_failure_line(tests)
        and not _nonzero_failed_count(tests)
        and not _nonzero_error_count(tests)
        and not _nonzero_failing_count(tests)
        and not _go_fail_marker(tests)
        and not _cargo_result_failed(tests)
        and not _returncode_one(tests)
        and not _ok_false(tests)
    )


def _suite_failure_message(tests: dict[str, Any]) -> str:
    """One user turn after a post-loop red suite. The summary is the failure text.

    Prefixed as a tool result so the existing SWE history fitter keeps it.
    This string must not claim the task is verified.
    """
    summary = str(tests.get("summary") or tests.get("error") or "").strip() or "tests failed"
    return (
        "Tool result for run_tests:\n"
        "The test suite failed. The run is not complete.\n"
        + summary[:1800]
        + "\napply_patch the code so this suite can pass. "
        "Calling finish does not make the suite pass."
    )


def _substantive_tool_write(tool: str, args: dict, result: Any) -> bool:
    """A real apply_patch or write_file. Comments, failed patches, and finish are not."""
    if tool not in ("apply_patch", "write_file"):
        return False
    if not isinstance(result, dict) or not result.get("ok"):
        return False
    if not isinstance(args, dict) or _trivial_patch(tool, args):
        return False
    wrote = str(args.get("content") or args.get("new") or "")
    return bool(wrote.strip())


def critic_soft_apply_allowed() -> bool:
    """F11: silent soft-apply is off unless an explicit reviewed override is set.

    ``PROMETHEUS_CRITIC_SOFT_APPLY=1`` is the reviewed override. Legacy
    ``PROMETHEUS_CRITIC_HOLD=1`` remains a hard hold (no soft apply).
    """
    hold = (os.environ.get("PROMETHEUS_CRITIC_HOLD") or "").strip() == "1"
    if hold:
        return False
    return (os.environ.get("PROMETHEUS_CRITIC_SOFT_APPLY") or "").strip() == "1"


def decide_overlay_apply_after_critic(
    *,
    apply_writes: bool,
    critic: Any,
    follow_up_edit: bool,
    last_tests: Any,
    last_syntax: Any,
    soft_apply: Optional[bool] = None,
) -> tuple[bool, bool]:
    """Gate overlay commit when the critic rejects (F11 / TC-0272).

    Returns ``(apply_writes, critic_soft)``. Default: hold the overlay so a
    rejected change cannot silently commit. Soft-apply requires an explicit
    reviewed override (``soft_apply=True`` or ``PROMETHEUS_CRITIC_SOFT_APPLY=1``).
    Syntax-failed edits are never soft-applied.
    """
    if (
        not apply_writes
        or critic is None
        or not isinstance(critic, dict)
        or critic.get("passed")
        or follow_up_edit
        or _collection_errors_only(last_tests)
    ):
        return apply_writes, False
    syntax_bad = isinstance(last_syntax, dict) and last_syntax.get("ok") is False
    if syntax_bad:
        return False, False
    allow_soft = critic_soft_apply_allowed() if soft_apply is None else bool(soft_apply)
    if allow_soft:
        return True, True
    return False, False


def _lsp_after_edit(ws: OverlayWorkspace) -> dict[str, Any]:
    """LSP errors on the edited lines. Errors that were already in the file stay out of the way."""
    lsp = lsp_check_python(ws)
    rows = [row for row in (lsp.get("diagnostics") or []) if isinstance(row, dict)]
    if not rows:
        return lsp
    kept: list[dict[str, Any]] = []
    for row in rows:
        rel = str(row.get("path") or "").replace("\\", "/")
        if not rel:
            kept.append(row)
            continue
        try:
            before = (Path(ws.root) / rel).read_text(encoding="utf-8")
            after = ws.raw_text(rel)
        except (OSError, UnicodeError, ValueError, FileNotFoundError):
            kept.append(row)
            continue
        edited = _edit_lines(before, after)
        line = int(row.get("line") or 0)
        if any(abs(line - number) <= 1 for number in edited):
            kept.append(row)
    errors = [row for row in kept if row.get("severity") == "error"]
    return {**lsp, "ok": not errors, "diagnostics": kept}


def _clip(obj: Any, limit: int = _TOOL_RESULT_CHARS) -> str:
    text = canonical_json(obj)
    try:
        from observability.redact import redact_text

        text = redact_text(text, max_len=limit + 200)
    except Exception:
        return ""
    if len(text) > limit:
        return text[: limit - 20] + "…[truncated]"
    return text


def _run_halt(control_run_id: Optional[str]) -> Optional[str]:
    """Halt reason when this run was already stopped. None when it may continue."""
    if not control_run_id:
        return None
    try:
        from agents.run_control import stop_reason

        return stop_reason(control_run_id)
    except Exception:
        return None


def _llm_json(
    api_key: str,
    provider: str,
    system: str,
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 1800,
    temperature: float = 0.1,
    model: str = "",
) -> str:
    mod = get_llm_client(provider)
    client = mod._client(api_key)
    chosen = (model or "").strip() or getattr(mod, "CHAT_MODEL", "gpt-4o")
    create_kw: dict[str, Any] = {
        "model": chosen,
        "messages": [{"role": "system", "content": system}, *messages],
        **chat_completion_limit_kwargs(provider, chosen, max_tokens),
    }
    if not should_omit_temperature(provider, chosen):
        create_kw["temperature"] = temperature
    resp = client.chat.completions.create(**create_kw)
    return (resp.choices[0].message.content or "").strip()


_SWE_FOLDER_LEGACY = (
    "When a folder is open in coding mode, every file change stays inside that folder "
    "unless the user named another location."
)
_SWE_FOLDER_HELD = (
    "When a folder is open in coding mode, every file change stays inside that folder. "
    "Naming another path does not authorize a write outside this folder."
)


def swe_system_text() -> str:
    """SWE instructions. The outside-write line follows the sandbox freeze."""
    from tools.coding_scope import outside_write_clause

    clause = outside_write_clause(_SWE_FOLDER_LEGACY)
    if clause == _SWE_FOLDER_LEGACY:
        return _SWE_SYSTEM
    return _SWE_SYSTEM.replace(_SWE_FOLDER_LEGACY, _SWE_FOLDER_HELD)


def swe_prompt_prefix() -> str:
    """Harness instructions and the tool catalog, without the decision tail.

    Decisions are appended after the per-run sections so a new decision does
    not rewrite the catalog in front of them.
    """
    from harness.store import route_system

    return route_system("swe", swe_system_text(), include_decisions=False) + "\n\n" + catalog_prompt()


_FAIL_ID = re.compile(r"(?:^|\n)\s*(?:FAILED|ERROR)\s+(\S+)")


def _failing_ids(tests: Any) -> set[str]:
    text = str((tests or {}).get("summary") or "") + "\n" + str((tests or {}).get("error") or "")
    return {m.group(1) for m in _FAIL_ID.finditer(text)}


def _with_baseline(
    ws: OverlayWorkspace,
    tests: Any,
    cache: dict[str, Any],
    run_id: Optional[str] = None,
) -> Any:
    """Gap #1: tell the critic which failures were already there before the edit.

    Large repos (pydantic) fail some tests on a clean checkout, and the critic used to blame
    the patch for them. Runs the same related tests once on the untouched tree.
    """
    if not isinstance(tests, dict) or tests.get("passed") or tests.get("skipped") or not ws.changed_paths():
        return tests
    try:
        from tools.diagnostics import related_tests

        path = related_tests(Path(ws.root), ws.changed_paths()) or ""
        if path not in cache:
            cache[path] = run_python_tests(OverlayWorkspace(ws.root), path=path, run_id=run_id)
        base = cache[path]
    except Exception:
        return tests
    if not isinstance(base, dict):
        return tests
    now, before = _failing_ids(tests), _failing_ids(base)
    new = sorted(now - before)
    if base.get("passed"):
        note = "Baseline before the edit: these tests PASSED, so the failures are new."
    elif now and not new:
        note = f"Baseline before the edit: the same {len(before)} test(s) already failed. No new failures from this change."
    else:
        note = f"Baseline before the edit: {len(before)} failing; new after the edit: {', '.join(new[:8]) or 'unknown'}."
    return {**tests, "baseline_passed": bool(base.get("passed")), "new_failures": new,
            "summary": note + "\n" + str(tests.get("summary") or "")}


def _keep_index_answer(summary: str, index_answer: str) -> str:
    """QA-77: the model said "not found" while the symbol index had the definition (S-07)."""
    m = re.search(r"Defined at (\S+?:\d+)", index_answer or "")
    text = summary or ""
    if not m or m.group(1) in text:
        return summary
    if re.search(r"\bnot (?:found|defined)\b|could not (?:find|locate)|no path:line", text, re.I) or not text.strip():
        return (
            "The symbol index found it (the model's search missed it):\n" + index_answer.strip()[:1500]
            + ("\n\nModel notes: " + text.strip()[:800] if text.strip() else "")
        )
    return summary


_CRITIC_DECISION_MARK = "DECISIONS (append-only; newer lines win):"


def _split_critic_decision(system: str) -> tuple[str, str]:
    """System instructions, then the decision-log tail. No log leaves the tail empty."""
    text = system or ""
    mark = "\n\n" + _CRITIC_DECISION_MARK
    idx = text.rfind(mark)
    if idx < 0:
        idx = text.rfind(_CRITIC_DECISION_MARK)
        if idx < 0:
            return text, ""
    return text[:idx], text[idx:]


def _critic_kept_user(payload: str, goal: str, brief: str) -> tuple[str, str] | None:
    """Brief and goal, then the tool dumps. None when that goal is not the prefix."""
    prefix = f"Goal: {goal}"
    lead = (brief or "").strip()
    if lead:
        prefix = lead + "\n\n" + prefix
    text = payload or ""
    if not text.startswith(prefix):
        return None
    return prefix, text[len(prefix) :]


def _clip_front(stable: str, tail: str, budget: int) -> str:
    """Keep `stable`. Shorten `tail` so the join fits in `budget` tokens.

    A partial tail ends with ``[truncated]``. No room for any of the tail
    returns `stable` unchanged.
    """
    from memory.tokens import estimate_tokens

    suffix = "\n" + _SWE_CUT
    whole = stable + tail
    if estimate_tokens(whole) <= budget:
        return whole
    if budget <= 0 or estimate_tokens(stable) > budget:
        return stable
    lo, hi = 0, len(tail)
    best = -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if estimate_tokens(stable + tail[:mid] + suffix) <= budget:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    if best < 0:
        return stable
    if best == 0:
        marked = stable + suffix
        if estimate_tokens(marked) <= budget:
            return marked
        return stable
    return stable + tail[:best] + suffix


def fit_critic_prompt(
    system: str,
    payload: str,
    *,
    provider: str,
    inference_plan: dict | None = None,
    goal: str | None = None,
    brief: str = "",
) -> tuple[str, str]:
    """Fit the critic copy a local or NPU model sees. The brief and the goal stay whole.

    Reply headroom is ``context_tokens // 4``. After the system instructions,
    the canonical brief, and the goal, the remaining room holds the decision-log
    tail and the tool dumps (changed files, tests, syntax, LSP, and the agent
    summary). The decision-log tail is shortened first. The dumps are shortened
    only when they still do not fit beside those instructions. A cut ends with
    ``[truncated]``. When the goal, the brief, and the instructions already fill
    the room, the dumps and the decision log are left off and the goal is not
    shortened.

    Cloud and an unreliable plan return the same strings. A passed plan does
    not call ``inference_budget``. No plan uses
    ``inference_budget(allow_probe=False)`` and does not load a model.
    """
    if (provider or "").strip().lower() not in _SWE_FIT_PROVIDERS:
        return system, payload
    from memory.task_brief import local_context_tokens
    from memory.tokens import estimate_tokens

    window = local_context_tokens(inference_plan)
    if window <= 0:
        return system, payload
    sys_text = system or ""
    user_text = payload or ""
    room = window - (window // 4)
    if estimate_tokens(sys_text) + estimate_tokens(user_text) <= room:
        return system, payload

    stable, decision = _split_critic_decision(sys_text)
    parts = None if goal is None else _critic_kept_user(user_text, goal, brief)
    if parts is None:
        if not decision:
            return system, payload
        fitted = _clip_front(stable, decision, room - estimate_tokens(user_text))
        if fitted == sys_text:
            return system, payload
        return fitted, payload

    prefix, dump = parts
    user_tokens = estimate_tokens(user_text)
    if decision and user_tokens < room:
        fitted_system = _clip_front(stable, decision, room - user_tokens)
        if estimate_tokens(fitted_system) + user_tokens <= room:
            return (system if fitted_system == sys_text else fitted_system), payload

    instructions = stable if decision else sys_text
    # The dumps need the leftover room. A decision log that no longer fits is
    # still a cut, so the marker stays when it fits beside the goal and the brief.
    if decision and estimate_tokens(instructions) + estimate_tokens(prefix) < room:
        marked = instructions.rstrip() + "\n" + _SWE_CUT
        if estimate_tokens(marked) + estimate_tokens(prefix) < room:
            instructions = marked
    protected = estimate_tokens(instructions) + estimate_tokens(prefix)
    if protected >= room or not dump:
        if protected >= room:
            return (stable if decision else sys_text), (payload if not dump else prefix)
        return instructions, (payload if not dump else prefix)
    return instructions, _clip_front(prefix, dump, room - estimate_tokens(instructions))


def critic_evaluate(
    api_key: str,
    provider: str,
    goal: str,
    changed: list[str],
    last_tests: Optional[dict[str, Any]],
    syntax: Optional[dict[str, Any]],
    summary: str,
    lsp: Optional[dict[str, Any]] = None,
    run_id: Optional[str] = None,
) -> dict[str, Any]:
    tests_ok = bool((last_tests or {}).get("passed")) if last_tests else None
    if (
        _no_tests_collected(last_tests)
        or _assertion_failure_line(last_tests)
        or _nonzero_failed_count(last_tests)
        or _nonzero_error_count(last_tests)
        or _nonzero_failing_count(last_tests)
        or _go_fail_marker(last_tests)
        or _cargo_result_failed(last_tests)
        or _returncode_one(last_tests)
        or _ok_false(last_tests)
    ):
        tests_ok = False
    syn_ok = bool((syntax or {}).get("ok")) if syntax else None
    lsp_ok = bool((lsp or {}).get("ok")) if lsp else None
    if last_tests is not None and not tests_ok and not _collection_errors_only(last_tests):
        return {
            "score": 0.2,
            "passed": False,
            "issues": ["automated tests failed"],
            "retry_instructions": (last_tests.get("summary") or "tests failed")[:800],
        }
    if syntax and not syn_ok:
        return {
            "score": 0.15,
            "passed": False,
            "issues": ["syntax errors"],
            "retry_instructions": canonical_json((syntax or {}).get("errors") or [])[:800],
        }
    if lsp and not lsp_ok:
        return {
            "score": 0.25,
            "passed": False,
            "issues": ["lsp diagnostics"],
            "retry_instructions": canonical_json((lsp or {}).get("diagnostics") or [])[:800],
        }
    collection_note = ""
    if _collection_errors_only(last_tests):
        collection_note = (
            "The test process stopped during collection, before assertions ran. "
            "That is not evidence the behavior is wrong. Judge the changed code against the goal.\n"
        )
    payload = (
        f"Goal: {goal}\nChanged files: {changed}\n"
        f"{collection_note}"
        f"Tests: {_clip(last_tests, 1200)}\nSyntax: {_clip(syntax, 800)}\n"
        f"LSP: {_clip(lsp, 800)}\n"
        f"Agent summary: {summary[:1500]}"
    )
    prepended = ""
    if "TASK STATE (canonical brief" not in (goal or ""):
        try:
            from agents.run_control import current_chat_id
            from memory.task_brief import is_empty_brief, render_task_brief

            cid = (current_chat_id() or "").strip()
            if cid:
                brief = render_task_brief(cid, max_chars=1200)
                if brief and not is_empty_brief(brief):
                    prepended = brief.strip()
                    payload = prepended + "\n\n" + payload
        except Exception:
            pass
    from tools.product_asks import with_decisions

    system = with_decisions(_CRITIC_SYSTEM)
    rid = None
    try:
        from agents.run_control import current_run_id, stop_reason

        rid = run_id or current_run_id()
        if rid and stop_reason(rid):
            return {
                "score": 0.0,
                "passed": False,
                "issues": ["stopped"],
                "retry_instructions": "",
            }
    except Exception:
        rid = None
    system_for_model, payload_for_model = fit_critic_prompt(
        system,
        payload,
        provider=provider,
        goal=goal,
        brief=prepended,
    )
    raw = _llm_json(
        api_key,
        provider,
        system_for_model,
        [{"role": "user", "content": payload_for_model}],
        max_tokens=400,
        temperature=0.0,
    )
    if rid:
        try:
            from agents.run_control import charge_model_call

            charge_model_call(rid, payload[:4000], raw or "")
        except Exception:
            pass
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```\s*$", "", raw)
    try:
        out = json.loads(raw)
        return {
            "score": float(out.get("score") or 0),
            "passed": bool(out.get("passed")),
            "issues": list(out.get("issues") or []),
            "retry_instructions": str(out.get("retry_instructions") or ""),
        }
    except (json.JSONDecodeError, TypeError, ValueError):
        return {
            "score": 0.6 if tests_ok else 0.4,
            "passed": bool(tests_ok),
            "issues": [],
            "retry_instructions": "" if tests_ok else "Could not parse critic; re-run tests and fix remaining failures.",
        }


def _code_lines(text: str) -> list[str]:
    out = []
    for line in str(text or "").splitlines():
        t = line.strip()
        if not t or t.startswith("#") or t.startswith("//"):
            continue
        out.append(re.sub(r"\s+#.*$", "", t))
    return out


def _trivial_patch(tool: str, args: dict) -> bool:
    """True when an apply_patch only changes comments or whitespace."""
    if tool != "apply_patch":
        return False
    old, new = args.get("old"), args.get("new")
    if not isinstance(old, str) or not isinstance(new, str) or old == new:
        return False
    return _code_lines(old) == _code_lines(new)


_PATH_LINE = re.compile(r"(?<![\w])([\w./\\-]+\.[A-Za-z0-9]+):(\d+)")
_PASS_CLAIM = re.compile(
    r"\b(all tests (passed|pass)|tests? passed|suite passed|exited 0|everything passed)\b",
    re.I,
)
_FAIL_CLAIM = re.compile(r"\b(tests? failed|suite failed|failures? remain|still failing)\b", re.I)
_COMPLETION_KEYS = ("attempted", "executed", "verified", "completion", "verification")


def _op_fingerprint(tool: str, args: dict, result: Any) -> str:
    """Identical tool arguments are one action. A different patch is not a repeat.

    A blocked re-patch that ignored the read instruction is the same action even
    when `old` changes: nothing new can apply until the file is read.
    """
    if tool == "apply_patch" and isinstance(result, dict) and not result.get("ok"):
        err = str(result.get("error") or "")
        if err.startswith("That patch failed"):
            return "apply_patch-blocked|" + str(args.get("path") or "")
    picked: dict[str, Any] = {}
    for key in (
        "path",
        "pattern",
        "query",
        "offset",
        "limit",
        "old",
        "new",
        "content",
        "name",
        "action",
        "code",
        "index",
        "source",
        "line",
        "col",
    ):
        val = args.get(key)
        if val in (None, ""):
            continue
        if isinstance(val, str) and len(val) > 240:
            val = val[:120] + f"#{len(val)}" + val[-40:]
        picked[key] = val
    return tool + "|" + canonical_json(picked)


def _apply_patch_payload_key(args: dict) -> str:
    """Path plus the patch body. A different file or a different body is a different key.

    Only the path is normalized, and only the way `_run_file_path_key` does:
    slashes, a leading `./`, a relative `..`, then the OS case fold.
    `./policy.py` shares `policy.py`. On Windows `Policy.py` shares it too.
    `old` and `new` stay as written, so a different body stays a different key.
    """
    picked: dict[str, Any] = {}
    for key in ("path", "old", "new"):
        val = args.get(key)
        if val in (None, ""):
            continue
        if key == "path":
            val = _run_file_path_key({"path": val})
            if val in (None, ""):
                continue
        picked[key] = val
    return canonical_json(picked)


def _refused_apply_patch_error(args: dict, failures: dict[str, dict[str, Any]]) -> Optional[str]:
    """The stored error when this exact patch already failed twice, else None.

    None means the call is dispatched. A different file or a different patch
    body has a different key, so that call is still dispatched. `./policy.py`
    is the same file as `policy.py`. The returned string is the error from
    the dispatched failures.
    """
    slot = failures.get(_apply_patch_payload_key(args))
    if not isinstance(slot, dict) or int(slot.get("count") or 0) < 2:
        return None
    return str(slot.get("error") or "")


def _remember_failed_apply_patch(args: dict, result: dict, failures: dict[str, dict[str, Any]]) -> None:
    """Count one dispatched apply_patch failure. The same error increments.

    A different error for the same body starts the count over. The synthetic
    reread sentence is not a tool failure.
    """
    err = str(result.get("error") or "")
    if err.startswith("That patch failed"):
        return
    key = _apply_patch_payload_key(args)
    slot = failures.get(key)
    if isinstance(slot, dict) and slot.get("error") == err:
        slot["count"] = int(slot.get("count") or 0) + 1
        return
    failures[key] = {"error": err, "count": 1}


def _run_tests_command_key(args: dict) -> str:
    """The run_tests command. Only the path token is folded.

    That token goes through `_run_file_path_key`. `./tests/test_pkg.py` shares
    `tests/test_pkg.py`. The rest of the command stays as written, so
    `-k login` does not share `-k signup`, and a case change in that selector
    stays a different command. This is not the path `run_tests` opens.
    """
    text = str(args.get("path") or "").replace("\\", "/").strip()
    if not text:
        return ""
    split_at = len(text)
    for index, char in enumerate(text):
        if char.isspace():
            split_at = index
            break
    return _run_file_path_key({"path": text[:split_at]}) + text[split_at:]


def _run_tests_failure_line(result: dict) -> str:
    """The failure line a later refusal repeats. An AssertionError line wins.

    The stored text starts at ``AssertionError:`` and runs to the end of
    that line. The 21-token tool clip is unchanged.
    """
    chunks: list[str] = [str(result.get("error") or ""), str(result.get("summary") or "")]
    tests = result.get("tests")
    if isinstance(tests, dict):
        for key in ("summary", "stdout", "stderr", "error"):
            chunks.append(str(tests.get(key) or ""))
    for chunk in chunks:
        for line in chunk.splitlines():
            stripped = line.strip()
            at = stripped.find("AssertionError:")
            if at >= 0:
                return stripped[at:]
        compact = chunk.strip()
        at = compact.find("AssertionError:")
        if at >= 0 and "\n" not in compact:
            return compact[at:]
    for chunk in chunks:
        text = chunk.strip()
        if text:
            return text.splitlines()[0].strip()
    return "tests failed"


def _run_tests_failed(result: dict) -> bool:
    """A dispatched suite that failed. A pass or a skip is not a repeat."""
    tests = result.get("tests")
    if isinstance(tests, dict):
        if tests.get("skipped"):
            return False
        if tests.get("passed") is True:
            return False
        if tests.get("passed") is False:
            return True
    return result.get("ok") is False


def _refused_run_tests_error(args: dict, failures: dict[str, dict[str, Any]]) -> Optional[str]:
    """The stored failure when this command already failed twice, else None.

    None means the call is dispatched. A different path or a different
    selector is a different command. `./tests/test_pkg.py` is the same
    command as `tests/test_pkg.py`. The count is failures since the last
    substantive write.
    """
    slot = failures.get(_run_tests_command_key(args))
    if not isinstance(slot, dict) or int(slot.get("count") or 0) < 2:
        return None
    return str(slot.get("error") or "")


def _remember_failed_run_tests(args: dict, result: dict, failures: dict[str, dict[str, Any]]) -> None:
    """Count one dispatched run_tests failure for this command.

    The same command increments. A pass does not. The stored line is the
    latest failure text, so a refusal can repeat an AssertionError line.
    """
    if not _run_tests_failed(result):
        return
    err = _run_tests_failure_line(result)
    key = _run_tests_command_key(args)
    slot = failures.get(key)
    if isinstance(slot, dict):
        slot["count"] = int(slot.get("count") or 0) + 1
        if err:
            slot["error"] = err
        return
    failures[key] = {"error": err, "count": 1}


def _later_pass_keeps_earlier_failure(incoming: Any, failures: dict[str, dict[str, Any]]) -> bool:
    """A later passing command does not replace a failure still in force.

    ``failures`` holds run_tests failures since the last substantive write.
    A pass does not clear that map. A pass that is the only run after a write
    sees an empty map, so it still becomes the suite. An empty run is not a
    passing suite, so it still replaces the stored result.
    """
    return bool(failures) and _passed_suite(incoming)


def _refused_run_tests_result(error: str) -> dict[str, Any]:
    """The suite the model sees when the third identical command is not run.

    The assertion stays in ``tests.summary``. canonical JSON would put an
    ``error`` value first, and the 21-token head then cuts ``AssertionError``
    before ``: 2 != 5``. The summary keeps that line inside the same clip.
    """
    return {
        "ok": False,
        "tests": {
            "ok": False,
            "passed": False,
            "skipped": False,
            "summary": error,
        },
    }


def _fold_run_file_key(text: str) -> str:
    """Case-fold a failure-map key the way this OS compares path names.

    ``os.path.normcase`` leaves ``Policy.py`` and ``policy.py`` distinct on
    POSIX. On Windows it lowercases and also flips slashes; the key puts
    slashes back so that spelling stays forward-slash. This is
    not the path ``run_file`` opens.
    """
    return os.path.normcase(text).replace("\\", "/")


def _run_file_path_key(args: dict) -> str:
    """The file a run_file targets. `./policy.py` and `policy.py` are one key.

    A leading `./` is spelling, not a second file. `subdir/../policy.py`
    collapses to that same relative file. `subdir/../other.py` collapses to
    `other.py`. A bare `./` is left as written so it does not share the empty
    key. A leading `..` stays, so `../policy.py` is not the `policy.py` key.
    On Windows `Policy.py` shares `policy.py`. A POSIX run does not.
    """
    text = str(args.get("path") or "").replace("\\", "/").strip()
    while text.startswith("./"):
        rest = text[2:]
        if not rest:
            break
        text = rest
    if not text or text == "./" or text.startswith("/") or (len(text) >= 2 and text[1] == ":"):
        return _fold_run_file_key(text)
    parts = text.split("/")
    if ".." not in parts:
        return _fold_run_file_key(text)
    stack: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == ".." and stack and stack[-1] != "..":
            stack.pop()
            continue
        stack.append(part)
    if not stack:
        return _fold_run_file_key(text)
    return _fold_run_file_key("/".join(stack))


def _run_file_failure_line(result: dict) -> str:
    """The failure line a later refusal repeats. The first filled line wins."""
    for key in ("error", "stderr", "stdout"):
        text = str(result.get(key) or "").strip()
        if not text:
            continue
        line = text.splitlines()[0].strip()
        if line:
            return line
    return "run_file failed"


def _run_file_failed(result: dict) -> bool:
    """A dispatched script that failed. A pass is not a repeat."""
    return result.get("ok") is False


def _refused_run_file_error(args: dict, failures: dict[str, dict[str, Any]]) -> Optional[str]:
    """The stored failure when this file already failed twice, else None.

    None means the call is dispatched. A different file is a different key.
    `./policy.py` and `policy.py` are one file. The count is failures since
    the last substantive write, and a write that does not change bytes does
    not clear it.
    """
    slot = failures.get(_run_file_path_key(args))
    if not isinstance(slot, dict) or int(slot.get("count") or 0) < 2:
        return None
    return str(slot.get("error") or "")


def _remember_failed_run_file(args: dict, result: dict, failures: dict[str, dict[str, Any]]) -> None:
    """Count one dispatched run_file failure for this file.

    The same file increments, including a `./` spelling of that file. A pass
    does not. The stored line is the latest failure text, so a refusal can
    repeat it. A different file has its own count. The second failure still
    counts and is still dispatched.
    """
    if not _run_file_failed(result):
        return
    err = _run_file_failure_line(result)
    key = _run_file_path_key(args)
    slot = failures.get(key)
    if isinstance(slot, dict):
        slot["count"] = int(slot.get("count") or 0) + 1
        if err:
            slot["error"] = err
        return
    failures[key] = {"error": err, "count": 1}


def _refused_run_file_result(error: str, args: dict) -> dict[str, Any]:
    """The script result when the third identical path is not run.

    The failure line stays on ``error`` and ``stderr``. This does not change
    the tool clip. ``ok`` stays false so the refusal is not a successful run.
    """
    return {
        "ok": False,
        "returncode": 1,
        "stdout": "",
        "stderr": error,
        "error": error,
        "path": _run_file_path_key(args),
    }


def _overlay_text_bytes(ws: OverlayWorkspace, path: str) -> Optional[bytes]:
    """UTF-8 bytes of one workspace file. None when that path cannot be read."""
    rel = str(path or "").strip()
    if not rel:
        return None
    try:
        return ws.raw_text(rel).encode("utf-8")
    except (OSError, UnicodeError, ValueError, FileNotFoundError):
        return None


def _clear_run_files_if_bytes_changed(
    ws: OverlayWorkspace,
    path: str,
    before: Optional[bytes],
    failures: dict[str, dict[str, Any]],
) -> None:
    """Drop run_file counts when this write replaced the file bytes.

    A comment-only patch that leaves the bytes alone keeps the count. This
    does not clear the run_tests count, and it is not a substantive write.
    """
    after = _overlay_text_bytes(ws, path)
    if before is None or after is None or after == before:
        return
    failures.clear()


def lookup_is_grounded(summary: str, evidence: str) -> bool:
    """True when every path:line in the summary appears in tool or index output."""
    ev = (evidence or "").replace("\\", "/")
    cites: list[str] = []
    for match in _PATH_LINE.finditer(summary or ""):
        cites.append(match.group(1).replace("\\", "/") + ":" + match.group(2))
    if not cites:
        if re.search(r"\b(not found|could not find|no match|was not found)\b", summary or "", re.I):
            return "Defined at" not in (evidence or "") and _PATH_LINE.search(ev) is None
        return False

    def _hit(cite: str) -> bool:
        if cite in ev:
            return True
        path, line = cite.rsplit(":", 1)
        name = path.split("/")[-1]
        return name in ev and (
            f":{line}" in ev or f'"line": {line}' in ev or f'"line":{line}' in ev
        )

    return all(_hit(cite) for cite in cites)


def summary_contradicts_tests(summary: str, tests: Any) -> bool:
    """True when the model's words disagree with the process that actually ran."""
    if not isinstance(tests, dict):
        return False
    text = summary or ""
    if tests.get("skipped"):
        return bool(_PASS_CLAIM.search(text) or _FAIL_CLAIM.search(text))
    passed = bool(tests.get("passed"))
    if not passed and _PASS_CLAIM.search(text):
        return True
    if passed and _FAIL_CLAIM.search(text):
        return True
    return False


def completion_record(
    *,
    report_only: bool = False,
    lookup: bool = False,
    architect: bool = False,
    substantive_writes: int = 0,
    changed: Optional[list[str]] = None,
    last_tests: Any = None,
    last_syntax: Any = None,
    last_lsp: Any = None,
    last_run_file: Any = None,
    critic: Any = None,
    office_hold: bool = False,
    summary: str = "",
    evidence: str = "",
    model_turns: int = 0,
    cancelled: bool = False,
    paused: bool = False,
) -> dict[str, Any]:
    """Separate a model claim from work that ran and work a tool checked.

    `verified` is never true only because the model called finish or the critic
    agreed. Tests, a real script run, syntax/LSP, or a grounded citation are the checks.
    """
    changed = list(changed or [])
    critic_passed = bool(critic.get("passed")) if isinstance(critic, dict) else None
    attempted = bool(model_turns or (summary or "").strip() or substantive_writes or changed or cancelled or paused)
    executed = False
    verified = False
    reason = "not_run"
    no_tests = _no_tests_collected(last_tests)
    assertion_failed = _assertion_failure_line(last_tests)
    failed_count = _nonzero_failed_count(last_tests)
    error_count = _nonzero_error_count(last_tests)
    failing_count = _nonzero_failing_count(last_tests)
    go_fail = _go_fail_marker(last_tests)
    cargo_fail = _cargo_result_failed(last_tests)
    exit_one = _returncode_one(last_tests)
    ok_false = _ok_false(last_tests)
    tests_passed = (
        isinstance(last_tests, dict)
        and bool(last_tests.get("passed"))
        and not last_tests.get("skipped")
        and not no_tests
        and not assertion_failed
        and not failed_count
        and not error_count
        and not failing_count
        and not go_fail
        and not cargo_fail
        and not exit_one
        and not ok_false
    )
    tests_failed = (
        isinstance(last_tests, dict)
        and not last_tests.get("skipped")
        and (
            last_tests.get("passed") is False
            or no_tests
            or assertion_failed
            or failed_count
            or error_count
            or failing_count
            or go_fail
            or cargo_fail
            or exit_one
            or ok_false
        )
    )
    syntax_bad = isinstance(last_syntax, dict) and last_syntax.get("ok") is False
    lsp_bad = isinstance(last_lsp, dict) and last_lsp.get("ok") is False
    run_observed = isinstance(last_run_file, dict) and bool(
        str(last_run_file.get("stdout") or last_run_file.get("stderr") or last_run_file.get("error") or "").strip()
        or last_run_file.get("returncode") is not None
        or last_run_file.get("ok") is True
        or last_run_file.get("ok") is False
    )
    if cancelled:
        reason = "cancelled"
    elif paused:
        executed = substantive_writes > 0 or bool(changed)
        reason = "paused"
    elif architect:
        executed = bool((summary or "").strip())
        reason = "architect_proposal" if executed else "not_run"
    elif lookup:
        executed = bool((evidence or "").strip() or (summary or "").strip())
        if lookup_is_grounded(summary, evidence):
            verified = True
            reason = "lookup_grounded"
        elif executed:
            reason = "ungrounded_claim"
        else:
            reason = "not_run"
    elif report_only:
        observed = isinstance(last_tests, dict) or run_observed
        executed = observed
        if observed and (summary or "").strip() and not summary_contradicts_tests(summary, last_tests):
            verified = True
            reason = "report_observed"
        elif summary_contradicts_tests(summary, last_tests):
            reason = "summary_contradicts"
        elif observed:
            reason = "no_summary"
        else:
            reason = "not_run"
    else:
        executed = substantive_writes > 0
        if office_hold:
            reason = "office_failed"
        elif syntax_bad:
            reason = "syntax_failed"
        elif lsp_bad:
            reason = "lsp_failed"
        elif tests_failed:
            reason = "tests_failed"
        elif tests_passed and executed and not office_hold:
            verified = True
            reason = "tests_passed"
        elif isinstance(last_tests, dict) and last_tests.get("skipped") and executed and not syntax_bad and not lsp_bad:
            reason = "no_suite_clean"
        elif executed:
            reason = "unverified_edit"
        elif (summary or "").strip():
            reason = "unverified_claim"
        else:
            reason = "not_run"
    if verified:
        completion = "verified"
    elif executed:
        completion = "executed"
    elif attempted:
        completion = "attempted"
    else:
        completion = "not_run"
    return {
        "attempted": attempted or executed or verified,
        "executed": executed,
        "verified": verified,
        "completion": completion,
        "verification": reason,
        "critic_passed": critic_passed,
    }


def _annotate(payload: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    for key in _COMPLETION_KEYS:
        out[key] = record.get(key)
    out["critic_passed"] = record.get("critic_passed")
    return out


def _swe_brief_chars(provider: str) -> int:
    """Chars for the canonical brief. Local and NPU follow the hardware context."""
    if (provider or "").strip().lower() not in {"local", "npu"}:
        return 4000
    try:
        from memory.task_brief import brief_chars_for_provider

        return brief_chars_for_provider(provider)
    except Exception:
        return 2500


def _swe_task_brief(goal: str, provider: str) -> str:
    """Canonical state for this chat. Skipped when the goal already carries it."""
    if "TASK STATE (canonical brief" in (goal or ""):
        return ""
    try:
        from agents.run_control import current_chat_id

        chat_id = (current_chat_id() or "").strip()
    except Exception:
        chat_id = ""
    if not chat_id:
        return ""
    try:
        from memory.task_brief import is_empty_brief, render_task_brief

        text = render_task_brief(chat_id, max_chars=_swe_brief_chars(provider))
    except Exception:
        return ""
    cleaned = str(text or "").strip()
    if not cleaned or is_empty_brief(cleaned):
        return ""
    return cleaned


_SWE_FIT_PROVIDERS = frozenset({"local", "npu"})
_SWE_TOOL_MARK = "Tool result for "
_SWE_BRIEF_MARK = "TASK STATE (canonical brief"
_SWE_CUT = "[truncated]"


def _swe_message_tokens(messages: list[dict]) -> int:
    from memory.tokens import estimate_tokens

    return sum(estimate_tokens(str(item.get("content") or "")) for item in messages or [])


def _swe_is_tool_result(message: dict) -> bool:
    return _SWE_TOOL_MARK in str(message.get("content") or "")


def _clip_swe_head(text: str, budget: int) -> str:
    """Keep the start of `text` inside `budget` tokens. A cut ends with `[truncated]`."""
    from memory.tokens import clip_to_tokens, estimate_tokens

    if budget <= 0 or not text:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    suffix = "\n" + _SWE_CUT
    if estimate_tokens(suffix) > budget:
        return _SWE_CUT if estimate_tokens(_SWE_CUT) <= budget else ""
    return clip_to_tokens(text, budget, suffix=suffix)


_SWE_KEEP_SECTIONS = (
    "Original request:",
    "Decisions:",
    "Files modified:",
    "Pending:",
)


def _swe_keep_brief(block: str, budget: int, *, request_min: int = 16) -> str:
    """Fit one rendered brief. The request, decisions, files, and pending stay.

    A long original request is shortened before those later lines are cut.
    The result stays inside ``budget`` tokens. A brief with none of those
    headings is head-clipped, same as any other task text. ``request_min``
    is the shortest original-request bullet, in tokens. Below 16 it lets
    that bullet shrink further so a goal line can share the same room.
    Decisions, files, and pending are not the lines that shrink.
    """
    from memory.tokens import clip_to_tokens, estimate_tokens

    body = (block or "").strip("\n")
    if budget <= 0 or not body:
        return ""
    if estimate_tokens(body) <= budget:
        return body
    lines = body.splitlines()
    if not any(line in _SWE_KEEP_SECTIONS for line in lines):
        return _clip_swe_head(body, budget)
    rows: list[str] = []
    request_at: set[int] = set()
    keep = False
    heading = ""
    for index, line in enumerate(lines):
        if index == 0:
            rows.append(line)
            continue
        if line.endswith(":") and not line.startswith("-"):
            heading = line
            keep = line in _SWE_KEEP_SECTIONS
            if keep:
                rows.append(line)
            continue
        if keep and line.strip():
            if heading == "Original request:" and line.startswith("- "):
                request_at.add(len(rows))
            rows.append(line)
    if len(rows) <= 1:
        return _clip_swe_head(body, budget)

    def packed(items: list[str]) -> str:
        return "\n".join(items).strip()

    guard = 0
    while estimate_tokens(packed(rows)) > budget and guard < 24:
        guard += 1
        items = [i for i, line in enumerate(rows) if line.startswith("- ")]
        if not items:
            break
        if request_min < 16:
            prefer = [
                i for i in items if i in request_at and estimate_tokens(rows[i]) > request_min
            ]
            if not prefer:
                break
            index = max(prefer, key=lambda i: estimate_tokens(rows[i]))
            line_floor = request_min
        else:
            index = max(items, key=lambda i: estimate_tokens(rows[i]))
            line_floor = 16
        line = rows[index]
        overflow = estimate_tokens(packed(rows)) - budget
        target = max(line_floor, estimate_tokens(line) - overflow - 1)
        shortened = clip_to_tokens(line, target, suffix=" " + _SWE_CUT)
        if not shortened or shortened == line or estimate_tokens(shortened) >= estimate_tokens(line):
            break
        rows[index] = shortened
    text = packed(rows)
    if estimate_tokens(text) <= budget:
        if _SWE_CUT not in text:
            marked = text + "\n" + _SWE_CUT
            if estimate_tokens(marked) <= budget:
                return marked
        return text
    return _clip_swe_head(text, budget)


# Names from the operating sentence in the first SWE user message. A short head
# keeps a span that contains these before it keeps the localize preamble.
_SWE_CALL_VERBS = ("read_file", "apply_patch", "run_tests", "run_file")
_SWE_CALL_PHRASE = "First tool call now."
_SWE_START_PREFIX = "Start at these files:"


def _strip_trailing_cut(text: str) -> str:
    rows = (text or "").splitlines()
    while rows and rows[-1].strip() == _SWE_CUT:
        rows.pop()
    return "\n".join(rows).rstrip()


def _section_bullets(text: str) -> dict[str, list[str]]:
    found = {heading: [] for heading in _SWE_KEEP_SECTIONS}
    current = ""
    for line in (text or "").splitlines():
        if line in _SWE_KEEP_SECTIONS:
            current = line
            continue
        if line.endswith(":") and not line.startswith("-"):
            current = ""
            continue
        if current and line.startswith("- "):
            found[current].append(line)
    return found


def _without_cut_marker(line: str) -> str:
    marker = " " + _SWE_CUT
    if line.endswith(marker):
        return line[: -len(marker)].rstrip()
    return line


def _brief_fields_ok(text: str, source: str) -> bool:
    """Decisions, files, and pending stay whole. The request may be shortened."""
    source_bullets = _section_bullets(source)
    kept_bullets = _section_bullets(text)
    for heading, wanted in source_bullets.items():
        if not wanted:
            continue
        got = kept_bullets[heading]
        if not got:
            return False
        if heading == "Original request:":
            kept = _without_cut_marker(got[0])
            if not wanted[0].startswith(kept):
                return False
            continue
        if any(bullet not in got for bullet in wanted):
            return False
    return True


def _swe_brief_floor(brief: str, budget: int, *, request_min: int = 16) -> int:
    """Smallest budget that still keeps the request, decisions, files, and pending."""
    from memory.tokens import estimate_tokens

    if not brief or budget <= 0:
        return 0
    if not any(line in _SWE_KEEP_SECTIONS for line in brief.splitlines()):
        return 0
    lo, hi = 1, min(budget, estimate_tokens(brief))
    found = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if _brief_fields_ok(_swe_keep_brief(brief, mid, request_min=request_min), brief):
            found = mid
            hi = mid - 1
        else:
            lo = mid + 1
    return found


def _request_keep_min(line: str) -> int:
    """Smallest clip of a request bullet that still keeps its first word."""
    from memory.tokens import clip_to_tokens, estimate_tokens

    raw = _without_cut_marker((line or "").strip())
    body = raw[2:] if raw.startswith("- ") else raw
    word = body.split(" ", 1)[0] if body else ""
    if not word:
        return 16
    prefix = "- " + word
    tokens = estimate_tokens(raw)
    for budget in range(1, min(tokens, 16) + 1):
        shortened = clip_to_tokens(raw, budget, suffix=" " + _SWE_CUT)
        kept = _without_cut_marker(shortened)
        if kept.startswith(prefix) or shortened.startswith(prefix):
            return budget
    return 16


def _first_request_bullet(brief: str) -> str:
    bullets = _section_bullets(brief).get("Original request:") or []
    return bullets[0] if bullets else ""


def _swe_after_brief(text: str) -> str:
    start = (text or "").find(_SWE_BRIEF_MARK)
    if start < 0:
        return text or ""
    end = text.find("\n\n", start)
    if end < 0:
        return ""
    return text[end + 2 :]


_SWE_TASK_LABEL = "Coding-benchmark task"


def _swe_goal_sentence(text: str) -> str:
    """The SWE goal line after the benchmark label, without that label.

    The real first message puts the goal on the line after
    ``Coding-benchmark task (not a real production system):``. That line can
    differ from the brief's original request. A head that keeps only the
    request can follow the old ask and miss the goal it was just given.
    """
    lines = _swe_after_brief(text).splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith(_SWE_TASK_LABEL):
            continue
        rest = stripped.split(":", 1)[1].strip() if ":" in stripped else ""
        if rest and not rest.startswith(_SWE_START_PREFIX) and _SWE_CALL_PHRASE not in rest:
            return rest
        for follow in lines[index + 1 :]:
            goal = follow.strip()
            if not goal:
                continue
            if goal.startswith(_SWE_START_PREFIX) or _SWE_CALL_PHRASE in goal:
                return ""
            return goal
        return ""
    return ""


def _swe_operating_lines(text: str) -> list[str]:
    """The start-files line and the sentence that ends with the first tool call.

    Both are taken from the text after the brief. A request that mentions the
    same words does not count as the operating tail.
    """
    start_line = ""
    call_line = ""
    for line in _swe_after_brief(text).splitlines():
        stripped = line.strip()
        if stripped.startswith(_SWE_START_PREFIX):
            start_line = stripped
        if _SWE_CALL_PHRASE in stripped:
            call_line = stripped
    lines: list[str] = []
    if start_line:
        lines.append(start_line)
    if call_line and call_line != start_line:
        lines.append(call_line)
    return lines


def _clip_start_line(line: str, budget: int) -> str:
    """Keep the start of the files line. The prefix stays when the list is cut."""
    from memory.tokens import clip_to_tokens, estimate_tokens

    text = (line or "").strip()
    if budget <= 0 or not text:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    if text.startswith(_SWE_START_PREFIX) and estimate_tokens(_SWE_START_PREFIX) <= budget:
        clipped = clip_to_tokens(text, budget, suffix=" " + _SWE_CUT).replace("\n", " ")
        if _SWE_START_PREFIX in clipped:
            return clipped
        return _SWE_START_PREFIX
    return clip_to_tokens(text, budget, suffix=" " + _SWE_CUT).replace("\n", " ")


def _cut_points(text: str, limit: int) -> list[int]:
    points: list[int] = []
    for index in range(1, limit + 1):
        if index == limit or text[index].isspace():
            points.append(index)
    return points


def _call_candidates(line: str) -> list[str]:
    """Pieces of the operating sentence. The full line is one of them."""
    from memory.tokens import clip_to_tokens, estimate_tokens

    text = (line or "").strip()
    if not text:
        return []
    options = [text]
    if _SWE_CALL_PHRASE not in text:
        tokens = estimate_tokens(text)
        for budget in range(tokens - 1, 0, -1):
            clipped = clip_to_tokens(text, budget, suffix=" " + _SWE_CUT).replace("\n", " ")
            if clipped and clipped not in options:
                options.append(clipped)
        return options
    phrase_at = text.rfind(_SWE_CALL_PHRASE)
    starts = [0]
    for verb in _SWE_CALL_VERBS:
        found = text.find(verb)
        if 0 <= found < phrase_at and found not in starts:
            starts.append(found)
    glue = " " + _SWE_CUT + " "
    for start in starts:
        for end in _cut_points(text, phrase_at):
            if end <= start:
                continue
            body = text[start:end].rstrip(" ,;")
            if not body or _SWE_CALL_PHRASE in body:
                continue
            if end >= phrase_at:
                joined = body + " " + text[phrase_at:]
                if start > 0:
                    options.append(_SWE_CUT + " " + joined)
                options.append(joined)
                continue
            gapped = body + glue + _SWE_CALL_PHRASE
            options.append(gapped)
            if start > 0:
                options.append(_SWE_CUT + " " + gapped)
    for end in _cut_points(text, phrase_at):
        chunk = text[end:].lstrip()
        if _SWE_CALL_PHRASE not in chunk:
            continue
        options.append(chunk)
        if end > 0:
            options.append(_SWE_CUT + " " + chunk)
    seen: list[str] = []
    for item in options:
        if item and item not in seen:
            seen.append(item)
    return seen


def _call_rank(candidate: str, original: str) -> tuple[int, int, int, int]:
    verbs = sum(1 for verb in _SWE_CALL_VERBS if verb in candidate)
    return (
        1 if candidate == original else 0,
        verbs,
        len(candidate),
        1 if _SWE_CUT in candidate else 0,
    )


def _join_swe_task(kept: str, goal: str, ops: str) -> str:
    """Brief, then the goal line, then the operating lines.

    A blank line stays between the brief and whatever follows. The goal sits
    on its own line above the operating lines. The benchmark label is not a
    part of this text.
    """
    if kept and goal and ops:
        return kept + "\n\n" + goal + "\n" + ops
    if kept and goal:
        return kept + "\n\n" + goal
    if kept and ops:
        return kept + "\n\n" + ops
    if goal and ops:
        return goal + "\n" + ops
    return kept or goal or ops


def _assemble_swe_task(
    brief: str,
    brief_budget: int,
    start_line: str,
    call_line: str,
    budget: int,
    goal: str = "",
    request_min: int = 16,
) -> str:
    """Brief, goal, then the operating lines, inside `budget`. A cut ends with `[truncated]`."""
    from memory.tokens import estimate_tokens

    kept = ""
    if brief and brief_budget > 0:
        kept = _strip_trailing_cut(_swe_keep_brief(brief, brief_budget, request_min=request_min))
        if not _brief_fields_ok(kept, brief):
            return ""
    ops = "\n".join(part for part in (start_line, call_line) if part)
    text = _join_swe_task(kept, goal, ops)
    if not text:
        return ""
    if not text.rstrip().endswith(_SWE_CUT):
        text = text + "\n" + _SWE_CUT
    if estimate_tokens(text) > budget:
        return ""
    if goal and goal not in text.splitlines():
        return ""
    return text


def _pack_fixed_operating(
    brief: str,
    start_line: str,
    call_line: str,
    budget: int,
    floor: int,
    floor_text: str,
    goal: str = "",
    request_min: int = 16,
) -> str:
    """Largest brief that fits with these two operating lines."""
    from memory.tokens import estimate_tokens

    if start_line and not start_line.startswith(_SWE_START_PREFIX):
        return ""
    if call_line and _SWE_CALL_PHRASE not in call_line:
        return ""
    ops = "\n".join(part for part in (start_line, call_line) if part)
    if brief:
        if floor <= 0 or not floor_text:
            return ""
        probe = _join_swe_task(floor_text, goal, ops)
        if not probe.rstrip().endswith(_SWE_CUT):
            probe += "\n" + _SWE_CUT
        if estimate_tokens(probe) > budget:
            return ""
        lo, hi = floor, estimate_tokens(brief)
        best = ""
        while lo <= hi:
            mid = (lo + hi) // 2
            got = _assemble_swe_task(
                brief, mid, start_line, call_line, budget, goal, request_min
            )
            if got:
                best = got
                lo = mid + 1
            else:
                hi = mid - 1
        return best
    return _assemble_swe_task("", 0, start_line, call_line, budget, goal, request_min)


def _shorter_start_lines(line: str) -> list[str]:
    from memory.tokens import estimate_tokens

    text = (line or "").strip()
    if not text:
        return []
    anchor_tokens = estimate_tokens(_SWE_START_PREFIX)
    out: list[str] = []
    for budget in range(estimate_tokens(text) - 1, anchor_tokens - 1, -1):
        clipped = _clip_start_line(text, budget)
        if clipped and clipped not in out and _SWE_START_PREFIX in clipped:
            out.append(clipped)
        if clipped == _SWE_START_PREFIX:
            break
    return out


def _swe_pack_brief_and_operating(
    brief: str, lines: list[str], budget: int, goal: str = ""
) -> str:
    """Share `budget` between the brief fields and the two operating lines.

    The request is shortened first. When ``goal`` is set, that sentence is
    kept whole and the request may be shortened further so it fits. The
    benchmark label is not packed. The file list stays whole while the
    operating sentence is clipped. The file list is clipped only when
    ``First tool call now.`` still does not fit beside it.
    """
    start = next((line for line in lines if line.startswith(_SWE_START_PREFIX)), "")
    call = next((line for line in lines if _SWE_CALL_PHRASE in line), "")
    if budget <= 0 or (not start and not call):
        return ""
    request_min = 16
    if goal:
        bullet = _first_request_bullet(brief)
        word_min = _request_keep_min(bullet) if bullet else 16
        if word_min < 16:
            request_min = word_min
    floor = _swe_brief_floor(brief, budget, request_min=request_min) if brief else 0
    floor_text = ""
    if brief:
        if floor <= 0:
            return ""
        floor_text = _strip_trailing_cut(_swe_keep_brief(brief, floor, request_min=request_min))
        if not _brief_fields_ok(floor_text, brief):
            return ""
    call_options = [""]
    if call:
        call_options = sorted(_call_candidates(call), key=lambda item: _call_rank(item, call), reverse=True)
    start_options = [start] if start else [""]

    def packed_for(options: list[str]) -> str:
        for start_line in options:
            for call_line in call_options:
                packed = _pack_fixed_operating(
                    brief,
                    start_line,
                    call_line,
                    budget,
                    floor,
                    floor_text,
                    goal,
                    request_min,
                )
                if packed:
                    return packed
        return ""

    found = packed_for(start_options)
    if found or not start:
        return found
    return packed_for(_shorter_start_lines(start))


def _goal_pack_keeps_operating(packed: str, goal: str, lines: list[str]) -> bool:
    """The goal line is whole, and the file list and the tool-call line stayed."""
    if not packed or goal not in packed.splitlines():
        return False
    if any(line.strip().startswith(_SWE_TASK_LABEL) for line in packed.splitlines()):
        return False
    if any(line.startswith(_SWE_START_PREFIX) for line in lines) and _SWE_START_PREFIX not in packed:
        return False
    if any(_SWE_CALL_PHRASE in line for line in lines) and _SWE_CALL_PHRASE not in packed:
        return False
    return True


def _literal_goal_line(text: str) -> str:
    """The first whole line that starts with ``GOAL:``."""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("GOAL:"):
            return stripped
    return ""


def _retain_literal_goal(text: str, clip: str, budget: int) -> str:
    """Keep a ``GOAL:`` line the clip dropped, inside the same budget.

    Filler at the end of the clip gives up the room. A clip that already
    contains ``run_tests`` still contains it. A cut ends with ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    goal = _literal_goal_line(text)
    if not goal or not clip or budget <= 0:
        return clip
    if goal in clip.splitlines():
        return clip
    suffix = "\n" + _SWE_CUT
    if estimate_tokens(goal + suffix) > budget:
        return clip
    raw = clip
    if raw.endswith("\n" + _SWE_CUT):
        raw = raw[: -(len(_SWE_CUT) + 1)]
    elif raw.endswith(_SWE_CUT):
        raw = raw[: -len(_SWE_CUT)].rstrip()
    protect = 0
    if "run_tests" in clip:
        at = raw.find("run_tests")
        if at >= 0:
            protect = at + len("run_tests")

    def packed(keep: int) -> str:
        body = raw[:keep].rstrip()
        mark = body.find("GOAL:")
        if mark >= 0:
            body = body[:mark].rstrip()
        joined = (body + "\n" + goal) if body else goal
        if joined.rstrip().endswith(_SWE_CUT):
            return joined
        return joined + suffix

    if estimate_tokens(packed(protect)) > budget:
        if "run_tests" in clip:
            minimal = "run_tests\n" + goal + suffix
            if estimate_tokens(minimal) <= budget and "run_tests" in minimal:
                return minimal
        return clip
    lo, hi = protect, len(raw)
    best = protect
    while lo <= hi:
        mid = (lo + hi) // 2
        if estimate_tokens(packed(mid)) <= budget:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    chosen = packed(best)
    if estimate_tokens(chosen) > budget or goal not in chosen.splitlines():
        return clip
    if "run_tests" in clip and "run_tests" not in chosen:
        return clip
    return chosen


def _later_literal_goals(text: str, kept: str) -> list[str]:
    """Later whole ``GOAL:`` lines, in order, skipping a line already kept."""
    found: list[str] = []
    seen = {kept}
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("GOAL:") or stripped in seen:
            continue
        seen.add(stripped)
        found.append(stripped)
    return found


def _swe_tool_word(token: str) -> str:
    """The tool name when ``token`` is that name, plus any trailing punctuation."""
    word = (token or "").strip()
    if not word:
        return ""
    for verb in _SWE_CALL_VERBS:
        if word == verb or word.startswith(verb):
            return verb
    return ""


def _tool_cut_span(preamble: str, keep: int) -> tuple[int, int] | None:
    """Tool word plus one trailing space, when ``keep`` cuts inside the word.

    A prefix that already ends on whitespace is not a split. The span ends
    on a word boundary. ``None`` means the cut is not inside a tool name.
    """
    if not preamble or keep <= 0 or keep > len(preamble) or preamble[keep - 1].isspace():
        return None
    start = keep - 1
    while start > 0 and not preamble[start - 1].isspace():
        start -= 1
    end = keep
    while end < len(preamble) and not preamble[end].isspace():
        end += 1
    if not _swe_tool_word(preamble[start:end]):
        return None
    if end < len(preamble) and preamble[end].isspace():
        end += 1
    return start, end


def _filler_word_spans(text: str) -> list[tuple[int, int]]:
    """Filler words and the single space after each. Tool names stay out."""
    spans: list[tuple[int, int]] = []
    index = 0
    limit = len(text)
    while index < limit:
        while index < limit and text[index].isspace():
            index += 1
        if index >= limit:
            break
        start = index
        while index < limit and not text[index].isspace():
            index += 1
        if index < limit and text[index].isspace():
            index += 1
        if not _swe_tool_word(text[start:index]):
            spans.append((start, index))
    return spans


def _without_spans(text: str, spans: list[tuple[int, int]]) -> str:
    parts: list[str] = []
    cursor = 0
    for start, end in sorted(spans):
        parts.append(text[cursor:start])
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _word_safe_tool_prefixes(
    preamble: str, keep: int
) -> list[tuple[int, int, str, list[int]]]:
    """Prefixes that finish a split tool name by dropping whole filler words.

    Each item is ``(dropped_count, rightmost_filler_index, prefix, indexes)``.
    ``indexes`` are the filler words removed from the head. The prefix ends
    on a word boundary and keeps the tool name whole. The first item drops
    nothing. The rest drop one filler word, then the nearest filler words
    together. Tool names are not filler. An empty list means ``keep`` did
    not split a tool name.
    """
    span = _tool_cut_span(preamble, keep)
    if span is None:
        return []
    start, tool_end = span
    head = preamble[:start]
    tool = preamble[start:tool_end]
    if tool and not tool[-1].isspace():
        tool += " "
    fillers = _filler_word_spans(head)
    prefixes: list[tuple[int, int, str, list[int]]] = [(0, -1, head + tool, [])]
    for index, (word_at, word_end) in enumerate(fillers):
        prefixes.append((1, index, head[:word_at] + head[word_end:] + tool, [index]))
    dropped: list[int] = []
    for index in range(len(fillers) - 1, -1, -1):
        dropped.append(index)
        chosen = [fillers[item] for item in sorted(dropped)]
        prefixes.append(
            (len(dropped), max(dropped), _without_spans(head, chosen) + tool, list(dropped))
        )
    return prefixes


def _leftover_symbols_indexes(
    head: str,
    fillers: list[tuple[int, int]],
    dropped: list[int],
) -> list[int]:
    """Indexes of leftover ``with (symbols, callers) and`` after ``search``.

    Those words are the neighbors of a dropped ``search``. Indexes already
    dropped are omitted. An empty list means that fragment is not the leftover.
    """
    if not head or not fillers or not dropped:
        return []
    dropped_set = set(dropped)
    extra: list[int] = []
    expected = ("(symbols,", "callers)", "and")
    for index in dropped:
        if index < 0 or index >= len(fillers):
            continue
        start, end = fillers[index]
        if head[start:end].strip() != "search":
            continue
        if index < 1 or index + len(expected) >= len(fillers):
            continue
        prev_i = index - 1
        prev_s, prev_e = fillers[prev_i]
        if prev_e != start or head[prev_s:prev_e].strip() != "with":
            continue
        cursor = end
        neighbors = [prev_i]
        matched = True
        for offset, word in enumerate(expected, start=1):
            item = index + offset
            word_s, word_e = fillers[item]
            if word_s != cursor or head[word_s:word_e].strip() != word:
                matched = False
                break
            neighbors.append(item)
            cursor = word_e
        if not matched:
            continue
        for item in neighbors:
            if item not in dropped_set and item not in extra:
                extra.append(item)
    return extra


def _drop_one_goal_symbols_span(chosen: str, goal: str, budget: int) -> str:
    """Drop leftover ``(symbols, callers) and `` when ``search`` is already gone.

    The one-goal pack has no later goal, so the two-goal drop does not run.
    The span stays when ``search`` is still in the text, or when the shorter
    text does not fit. ``read_file``, ``apply_patch``, ``run_tests``, the
    call phrase, the start line, and the goal stay. A cut still ends with
    ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    span = "(symbols, callers) and "
    if not chosen or budget <= 0 or span not in chosen or "search" in chosen:
        return chosen
    tightened = chosen.replace(span, "", 1)
    if estimate_tokens(tightened) > budget:
        return chosen
    if not tightened.rstrip().endswith(_SWE_CUT):
        return chosen
    if chosen.count(_SWE_CUT) != tightened.count(_SWE_CUT):
        return chosen
    if _swe_marker_is_split(tightened):
        return chosen
    if goal and tightened.splitlines().count(goal) != chosen.splitlines().count(goal):
        return chosen
    if chosen.count("apply_patch") != tightened.count("apply_patch"):
        return chosen
    if chosen.count("read_file") != tightened.count("read_file"):
        return chosen
    if chosen.count("run_tests") != tightened.count("run_tests"):
        return chosen
    if chosen.count(_SWE_CALL_PHRASE) != tightened.count(_SWE_CALL_PHRASE):
        return chosen
    if _SWE_START_PREFIX in chosen and _SWE_START_PREFIX not in tightened:
        return chosen
    if chosen.startswith(_SWE_START_PREFIX) and not tightened.startswith(_SWE_START_PREFIX):
        return chosen
    if "(symbols, callers)" in tightened or "search" in tightened or "with and" in tightened:
        return chosen
    return tightened


def _drop_truncated_callers_span(chosen: str, goal: str, budget: int) -> str:
    """Drop leftover ``[truncated] callers) and `` when ``search`` is already gone.

    The cut ate ``(symbols, `` and left ``callers)`` after the marker.
    The span stays when ``search`` is still in the text, or when the
    shorter text does not fit. ``read_file``, ``apply_patch``,
    ``run_tests``, `` on `` when the line already has it, the call
    phrase, the start line, and the goal stay. ``callers)`` does not
    stay. A split word is not written back to fill the leftover token.
    A cut still ends with one whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    span = "[truncated] callers) and "
    if not chosen or budget <= 0 or span not in chosen or "search" in chosen:
        return chosen
    tightened = chosen.replace(span, "", 1)
    if estimate_tokens(tightened) > budget:
        return chosen
    if not tightened.rstrip().endswith(_SWE_CUT):
        return chosen
    if chosen.count(_SWE_CUT) != tightened.count(_SWE_CUT) + span.count(_SWE_CUT):
        return chosen
    if _swe_marker_is_split(tightened):
        return chosen
    if goal and tightened.splitlines().count(goal) != chosen.splitlines().count(goal):
        return chosen
    if chosen.count("apply_patch") != tightened.count("apply_patch"):
        return chosen
    if chosen.count("read_file") != tightened.count("read_file"):
        return chosen
    if chosen.count("run_tests") != tightened.count("run_tests"):
        return chosen
    if chosen.count(_SWE_CALL_PHRASE) != tightened.count(_SWE_CALL_PHRASE):
        return chosen
    if " on " in chosen and " on " not in tightened:
        return chosen
    if " on t " in tightened:
        return chosen
    if _SWE_START_PREFIX in chosen and _SWE_START_PREFIX not in tightened:
        return chosen
    if chosen.startswith(_SWE_START_PREFIX) and not tightened.startswith(_SWE_START_PREFIX):
        return chosen
    if "callers)" in tightened or "(symbols, callers)" in tightened or "search" in tightened:
        return chosen
    return tightened


def _with_later_packed_goal(
    text: str,
    chosen: str,
    goal: str,
    budget: int,
    clip: str,
) -> str:
    """Keep a later ``GOAL:`` line by shortening the localize preamble.

    The first goal, the call phrase, ``run_tests`` when the pack already
    has it, and the start-files line when the pack already has it stay.
    Goal order stays chronological. A line already kept is not copied. A
    later line that does not fit beside those pieces and ``[truncated]``
    stays out, and the first-goal return is left as it is. A cut inside a
    tool name ends on a word boundary. Whole filler words before that name
    give up the room so the name stays whole when it still fits in the
    budget. The name is not split to fill the last token. When that drop
    removes ``search``, the leftover span ``with (symbols, callers) and ``
    is dropped too when the shorter text still fits. ``read_file``,
    ``apply_patch``, and ``run_tests`` stay. If the name does not fit
    after those words are dropped, the character cut is left as it is.
    When there is no later goal, the chosen text is the return. If
    ``search`` is already gone and the leftover span
    ``(symbols, callers) and `` is still there, that span is dropped when
    the shorter text still fits. ``read_file``, ``apply_patch``,
    ``run_tests``, the call phrase, and the start line stay. A text that
    still contains ``search`` is left as it is. When that full span is
    already gone and the cut left ``[truncated] callers) and ``, that
    leftover is dropped when ``search`` is already gone and the shorter
    text still fits. ``read_file``, ``apply_patch``, ``run_tests``,
    `` on `` when the line already has it, the call phrase, the start
    line, and the goal stay. ``callers)`` does not stay. A split word
    is not written back to fill the leftover token. A cut still ends with
    ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    later = [
        line
        for line in _later_literal_goals(text, goal)
        if line not in chosen.splitlines()
    ]
    if not later:
        chosen = _drop_one_goal_symbols_span(chosen, goal, budget)
        return _drop_truncated_callers_span(chosen, goal, budget)
    raw = _strip_trailing_cut(chosen)
    rows = raw.splitlines()
    if not rows or rows[-1].strip() != goal:
        return chosen
    head = "\n".join(rows[:-1]).rstrip()
    if _SWE_CALL_PHRASE not in head:
        return chosen
    if _SWE_START_PREFIX in clip and not head.startswith(_SWE_START_PREFIX):
        return chosen
    phrase_at = head.rfind(_SWE_CALL_PHRASE)
    separator = "\n" if phrase_at > 0 and head[phrase_at - 1] == "\n" else " "
    before = head[:phrase_at].rstrip()
    start_line = ""
    rest = before
    if before.startswith(_SWE_START_PREFIX):
        start_rows = before.splitlines()
        start_line = start_rows[0].strip()
        rest = "\n".join(start_rows[1:])
    if "run_tests" in clip and "run_tests" not in rest and "run_tests" not in start_line:
        return chosen
    at = rest.find("run_tests") if "run_tests" in rest else -1
    if at >= 0:
        preamble = rest[:at]
        verb = "run_tests"
        extra_tail = rest[at + len("run_tests") :]
    else:
        preamble = rest
        verb = ""
        extra_tail = ""

    def render_pre(pre: str, tail_keep: int, extras: list[str]) -> str:
        if verb and pre and not pre[-1].isspace():
            pre = pre[:-1] + " "
        operating = (pre + verb + extra_tail[:tail_keep]).rstrip()
        mark = operating.find("GOAL:")
        if mark >= 0:
            operating = operating[:mark].rstrip()
        if start_line and operating:
            line_head = start_line + "\n" + operating
        else:
            line_head = start_line or operating
        if line_head:
            line = line_head + separator + _SWE_CALL_PHRASE
        else:
            line = _SWE_CALL_PHRASE
        joined = line
        for item in (goal, *extras):
            joined += "\n" + item
        if joined.rstrip().endswith(_SWE_CUT):
            return joined
        return joined + "\n" + _SWE_CUT

    def render(pre_keep: int, tail_keep: int, extras: list[str]) -> str:
        return render_pre(preamble[:pre_keep], tail_keep, extras)

    def fits(packed: str, extras: list[str]) -> bool:
        goals = [goal, *extras]
        if estimate_tokens(packed) > budget:
            return False
        lines = packed.splitlines()
        if any(lines.count(item) != 1 for item in goals):
            return False
        positions = [lines.index(item) for item in goals]
        if positions != sorted(positions):
            return False
        if packed.count(_SWE_CALL_PHRASE) != 1:
            return False
        if not packed.rstrip().endswith(_SWE_CUT):
            return False
        if "run_tests" in clip and "run_tests" not in packed:
            return False
        if start_line and start_line not in lines:
            return False
        if _SWE_START_PREFIX in clip and _SWE_START_PREFIX not in packed:
            return False
        return True

    accepted: list[str] = []
    for extra in later:
        trial = [*accepted, extra]
        if not fits(render(0, 0, trial), trial):
            break
        accepted = trial
    if not accepted:
        return chosen
    full = render(len(preamble), len(extra_tail), accepted)
    if fits(full, accepted):
        return full
    lo, hi = 0, len(preamble)
    best_pre = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(render(mid, 0, accepted), accepted):
            best_pre = mid
            lo = mid + 1
        else:
            hi = mid - 1
    best_tail = 0
    if best_pre == len(preamble) and extra_tail:
        lo, hi = 0, len(extra_tail)
        while lo <= hi:
            mid = (lo + hi) // 2
            if fits(render(best_pre, mid, accepted), accepted):
                best_tail = mid
                lo = mid + 1
            else:
                hi = mid - 1
    extended = render(best_pre, best_tail, accepted)
    if not fits(extended, accepted):
        return chosen
    # A character cut inside a tool name gives up whole filler words so the
    # name stays whole. Same token count keeps the filler word nearest the
    # name. A name that still does not fit leaves the character cut. When
    # that choice drops ``search``, the leftover span
    # ``with (symbols, callers) and `` is dropped too when it still fits.
    split = _tool_cut_span(preamble, best_pre)
    split_verb = _swe_tool_word(preamble[split[0] : split[1]]) if split else ""
    best_pack = ""
    best_indexes: list[int] = []
    best_key: tuple[int, int, int] | None = None
    for dropped, rightmost, pre, indexes in _word_safe_tool_prefixes(preamble, best_pre):
        packed = render_pre(pre, best_tail, accepted)
        if not fits(packed, accepted):
            continue
        if split_verb and split_verb not in packed:
            continue
        if any(name in extended and name not in packed for name in _SWE_CALL_VERBS):
            continue
        key = (estimate_tokens(packed), -dropped, rightmost)
        if best_key is None or key > best_key:
            best_key = key
            best_pack = packed
            best_indexes = list(indexes)
    if best_pack and split is not None:
        head = preamble[: split[0]]
        fillers = _filler_word_spans(head)
        extra = _leftover_symbols_indexes(head, fillers, best_indexes)
        if extra:
            tool = preamble[split[0] : split[1]]
            if tool and not tool[-1].isspace():
                tool += " "
            spans = [fillers[item] for item in sorted(set(best_indexes) | set(extra))]
            tightened = render_pre(_without_spans(head, spans) + tool, best_tail, accepted)
            names_stay = (
                tightened.count("apply_patch") == best_pack.count("apply_patch")
                and ("read_file" not in best_pack or "read_file" in tightened)
                and ("run_tests" not in best_pack or "run_tests" in tightened)
                and tightened.count(_SWE_CALL_PHRASE) == 1
                and "(symbols, callers)" not in tightened
                and "search" not in tightened
                and "with and" not in tightened
            )
            if fits(tightened, accepted) and names_stay:
                return tightened
    if best_pack:
        return best_pack
    return extended


def _leftover_the_then_indexes(
    preamble: str,
    fillers: list[tuple[int, int]],
    dropped: list[int],
) -> list[int]:
    """Indexes of leftover ``the`` and ``then`` after ``implementation,``.

    Those two words are the neighbors of a dropped ``implementation,``
    between ``apply_patch`` and ``run_tests``. Indexes already dropped are
    omitted. An empty list means that fragment is not the leftover.
    """
    if not preamble or not fillers or not dropped:
        return []
    apply_at = preamble.rfind("apply_patch")
    if apply_at < 0:
        return []
    apply_end = apply_at + len("apply_patch")
    dropped_set = set(dropped)
    extra: list[int] = []
    for index in dropped:
        if index < 0 or index >= len(fillers):
            continue
        start, end = fillers[index]
        if start < apply_end or preamble[start:end].strip() != "implementation,":
            continue
        if index == 0 or index + 1 >= len(fillers):
            continue
        prev_i = index - 1
        next_i = index + 1
        prev_s, prev_e = fillers[prev_i]
        next_s, next_e = fillers[next_i]
        if prev_e != start or next_s != end:
            continue
        if prev_s < apply_end:
            continue
        if preamble[prev_s:prev_e].strip() != "the":
            continue
        if preamble[next_s:next_e].strip() != "then":
            continue
        for item in (prev_i, next_i):
            if item not in dropped_set and item not in extra:
                extra.append(item)
    return extra


def _phrase_by_dropping_preamble_filler(
    before: str,
    protect: int,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Drop filler before ``run_tests`` so the call phrase still fits.

    The floor through ``run_tests`` is already over ``budget``. Whole filler
    words before that name give up the room, including an embedded
    ``[truncated]``. ``read_file``, ``apply_patch``, ``run_tests``, and
    ``run_file`` stay whole. The start line stays. Among drops that fit,
    the most tokens stay. A tie drops fewer words, then the filler word
    nearest ``run_tests``. When that choice drops ``implementation,``, the
    leftover words ``the`` and ``then`` between ``apply_patch`` and
    ``run_tests`` are dropped too when the shorter line still fits. Those
    tool names stay. Returns ``""`` when the phrase still does not fit
    beside those tool names, the start line, the goal, and ``[truncated]``.
    A cut ends with ``[truncated]`` and does not split that marker.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or protect <= 0 or protect > len(before) or not goal:
        return ""
    floor = before[:protect]
    if not floor.endswith("run_tests"):
        return ""
    start_line = ""
    rest = floor
    if floor.startswith(_SWE_START_PREFIX):
        rows = floor.splitlines()
        if len(rows) < 2:
            return ""
        start_line = rows[0].strip()
        rest = "\n".join(rows[1:])
    if not rest.endswith("run_tests"):
        return ""
    preamble = rest[: -len("run_tests")]
    fillers = _filler_word_spans(preamble)
    suffix = "\n" + _SWE_CUT

    def render(indexes: list[int]) -> str:
        chosen_spans = [fillers[index] for index in sorted(indexes)]
        head = _without_spans(preamble, chosen_spans)
        operating = head + "run_tests"
        if start_line:
            body = start_line + "\n" + operating
        else:
            body = operating
        body = body.rstrip()
        mark = body.find("GOAL:")
        if mark >= 0:
            body = body[:mark].rstrip()
        if not body:
            line = _SWE_CALL_PHRASE
        else:
            line = body + separator + _SWE_CALL_PHRASE
        joined = line + "\n" + goal
        if joined.rstrip().endswith(_SWE_CUT):
            return joined
        return joined + suffix

    def marker_stays_whole(text: str) -> bool:
        scan = 0
        while True:
            at = text.find("[", scan)
            if at < 0:
                return True
            if not text.startswith(_SWE_CUT, at):
                return False
            scan = at + len(_SWE_CUT)

    def fits(text: str) -> bool:
        if estimate_tokens(text) > budget:
            return False
        lines = text.splitlines()
        if lines.count(goal) != 1:
            return False
        if text.count(_SWE_CALL_PHRASE) != 1:
            return False
        if not text.rstrip().endswith(_SWE_CUT):
            return False
        if "run_tests" not in text:
            return False
        if start_line and start_line not in lines:
            return False
        for name in _SWE_CALL_VERBS:
            if name in floor and name not in text:
                return False
        return marker_stays_whole(text)

    drops: list[tuple[int, int, list[int]]] = [(0, -1, [])]
    for index in range(len(fillers)):
        drops.append((1, index, [index]))
    cumulative: list[int] = []
    for index in range(len(fillers) - 1, -1, -1):
        cumulative.append(index)
        drops.append((len(cumulative), max(cumulative), list(cumulative)))

    best = ""
    best_indexes: list[int] = []
    best_key: tuple[int, int, int] | None = None
    for dropped_count, rightmost, indexes in drops:
        text = render(indexes)
        if not fits(text):
            continue
        key = (estimate_tokens(text), -dropped_count, rightmost)
        if best_key is None or key > best_key:
            best_key = key
            best = text
            best_indexes = list(indexes)
    if not best:
        return ""
    extra = _leftover_the_then_indexes(preamble, fillers, best_indexes)
    if extra:
        tightened = render([*best_indexes, *extra])
        if fits(tightened):
            return tightened
    return best


def _restore_run_tests_by_dropping_filler(text: str, clip: str, goal: str, budget: int) -> str:
    """Put ``run_tests`` back from the original operating line.

    The packed clip has ``apply_patch`` and the call phrase, and it does
    not have ``run_tests``. Whole filler words before ``run_tests`` in the
    original line give up the room. ``apply_patch``, ``run_tests``, the
    phrase, the start line, and the goal stay. ``read_file`` stays while
    that set still fits. It is dropped only when keeping it pushes the set
    over ``budget``. Returns ``""`` when the set still does not fit. A cut
    ends with ``[truncated]`` and does not split that marker.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not goal or not clip or not text:
        return ""
    if "apply_patch" not in clip or "run_tests" in clip or _SWE_CALL_PHRASE not in clip:
        return ""
    call = next((line for line in _swe_operating_lines(text) if _SWE_CALL_PHRASE in line), "")
    if not call:
        return ""
    phrase_at = call.rfind(_SWE_CALL_PHRASE)
    run_at = call.rfind("run_tests", 0, phrase_at)
    if run_at < 0 or "apply_patch" not in call[:run_at]:
        return ""
    preamble = call[:run_at]
    fillers = _filler_word_spans(preamble)
    read_span: tuple[int, int] | None = None
    index = 0
    limit = len(preamble)
    while index < limit:
        while index < limit and preamble[index].isspace():
            index += 1
        if index >= limit:
            break
        start = index
        while index < limit and not preamble[index].isspace():
            index += 1
        end = index
        if end < limit and preamble[end].isspace():
            end += 1
        if _swe_tool_word(preamble[start:end]) == "read_file":
            read_span = (start, end)
            break
    start_line = ""
    if _SWE_START_PREFIX in clip:
        for line in clip.splitlines():
            stripped = line.strip()
            if stripped.startswith(_SWE_START_PREFIX):
                start_line = stripped
                break
        if not start_line:
            return ""
    suffix = "\n" + _SWE_CUT

    def render(indexes: list[int], drop_read: bool) -> str:
        spans = [fillers[item] for item in sorted(indexes)]
        if drop_read and read_span is not None:
            spans.append(read_span)
        operating = _without_spans(preamble, spans) + "run_tests"
        mark = operating.find("GOAL:")
        if mark >= 0:
            operating = operating[:mark].rstrip()
        if start_line and operating:
            body = start_line + "\n" + operating
        elif start_line:
            body = start_line
        else:
            body = operating
        body = body.rstrip()
        line = body + " " + _SWE_CALL_PHRASE if body else _SWE_CALL_PHRASE
        joined = line + "\n" + goal
        if joined.rstrip().endswith(_SWE_CUT):
            return joined
        return joined + suffix

    def marker_stays_whole(packed: str) -> bool:
        scan = 0
        while True:
            at = packed.find("[", scan)
            if at < 0:
                return True
            if not packed.startswith(_SWE_CUT, at):
                return False
            scan = at + len(_SWE_CUT)

    def fits(packed: str) -> bool:
        if estimate_tokens(packed) > budget:
            return False
        lines = packed.splitlines()
        if lines.count(goal) != 1:
            return False
        if packed.count(_SWE_CALL_PHRASE) != 1:
            return False
        if packed.count("apply_patch") != 1:
            return False
        if "run_tests" not in packed:
            return False
        if not packed.rstrip().endswith(_SWE_CUT):
            return False
        if start_line and start_line not in lines:
            return False
        if _SWE_START_PREFIX in clip and _SWE_START_PREFIX not in packed:
            return False
        return marker_stays_whole(packed)

    drops: list[tuple[int, int, list[int]]] = [(0, -1, [])]
    for item in range(len(fillers)):
        drops.append((1, item, [item]))
    cumulative: list[int] = []
    for item in range(len(fillers) - 1, -1, -1):
        cumulative.append(item)
        drops.append((len(cumulative), max(cumulative), list(cumulative)))

    def search(drop_read: bool) -> str:
        best = ""
        best_key: tuple[int, int, int] | None = None
        for dropped_count, rightmost, indexes in drops:
            packed = render(indexes, drop_read)
            if not fits(packed):
                continue
            key = (estimate_tokens(packed), -dropped_count, rightmost)
            if best_key is None or key > best_key:
                best_key = key
                best = packed
        return best

    kept = search(False)
    if kept or read_span is None:
        return kept
    return search(True)


def _keep_apply_patch_by_dropping_filler(clip: str, goal: str, budget: int) -> str:
    """Keep ``apply_patch`` whole when ``run_tests`` does not fit beside it.

    The packed clip still has ``apply_patch`` and the call phrase, and the
    character cut split that name. ``apply_patch`` plus ``run_tests`` plus
    the phrase is over ``budget``, so ``run_tests`` stays out. Whole filler
    words give up the room. ``read_file`` stays while that set still fits.
    It is dropped only when keeping it pushes the set over ``budget``.
    Returns ``""`` when ``apply_patch`` still does not fit beside the
    phrase, the start line, the goal, and ``[truncated]``. A cut ends with
    ``[truncated]`` and does not split ``apply_patch``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not goal or not clip:
        return ""
    if "apply_patch" not in clip or "run_tests" in clip or _SWE_CALL_PHRASE not in clip:
        return ""
    call = ""
    for line in clip.splitlines():
        stripped = line.strip()
        if _SWE_CALL_PHRASE in stripped and "apply_patch" in stripped:
            call = stripped
            break
    if not call:
        return ""
    phrase_at = call.rfind(_SWE_CALL_PHRASE)
    preamble = call[:phrase_at]
    if "apply_patch" not in preamble:
        return ""
    fillers = _filler_word_spans(preamble)
    read_span: tuple[int, int] | None = None
    index = 0
    limit = len(preamble)
    while index < limit:
        while index < limit and preamble[index].isspace():
            index += 1
        if index >= limit:
            break
        start = index
        while index < limit and not preamble[index].isspace():
            index += 1
        end = index
        if end < limit and preamble[end].isspace():
            end += 1
        if _swe_tool_word(preamble[start:end]) == "read_file":
            read_span = (start, end)
            break
    start_line = ""
    if _SWE_START_PREFIX in clip:
        for line in clip.splitlines():
            stripped = line.strip()
            if stripped.startswith(_SWE_START_PREFIX):
                start_line = stripped
                break
        if not start_line:
            return ""
    suffix = "\n" + _SWE_CUT

    def render(indexes: list[int], drop_read: bool) -> str:
        spans = [fillers[item] for item in sorted(indexes)]
        if drop_read and read_span is not None:
            spans.append(read_span)
        operating = _without_spans(preamble, spans).rstrip()
        mark = operating.find("GOAL:")
        if mark >= 0:
            operating = operating[:mark].rstrip()
        if start_line and operating:
            body = start_line + "\n" + operating
        elif start_line:
            body = start_line
        else:
            body = operating
        body = body.rstrip()
        line = body + " " + _SWE_CALL_PHRASE if body else _SWE_CALL_PHRASE
        joined = line + "\n" + goal
        if joined.rstrip().endswith(_SWE_CUT):
            return joined
        return joined + suffix

    def marker_stays_whole(packed: str) -> bool:
        scan = 0
        while True:
            at = packed.find("[", scan)
            if at < 0:
                return True
            if not packed.startswith(_SWE_CUT, at):
                return False
            scan = at + len(_SWE_CUT)

    def fits(packed: str) -> bool:
        if estimate_tokens(packed) > budget:
            return False
        lines = packed.splitlines()
        if lines.count(goal) != 1:
            return False
        if packed.count(_SWE_CALL_PHRASE) != 1:
            return False
        if packed.count("apply_patch") != 1:
            return False
        if "run_tests" in packed:
            return False
        if not packed.rstrip().endswith(_SWE_CUT):
            return False
        if start_line and start_line not in lines:
            return False
        if _SWE_START_PREFIX in clip and _SWE_START_PREFIX not in packed:
            return False
        return marker_stays_whole(packed)

    drops: list[tuple[int, int, list[int]]] = [(0, -1, [])]
    for item in range(len(fillers)):
        drops.append((1, item, [item]))
    cumulative: list[int] = []
    for item in range(len(fillers) - 1, -1, -1):
        cumulative.append(item)
        drops.append((len(cumulative), max(cumulative), list(cumulative)))

    def search(drop_read: bool) -> str:
        best = ""
        best_key: tuple[int, int, int] | None = None
        for dropped_count, rightmost, indexes in drops:
            packed = render(indexes, drop_read)
            if not fits(packed):
                continue
            key = (estimate_tokens(packed), -dropped_count, rightmost)
            if best_key is None or key > best_key:
                best_key = key
                best = packed
        return best

    kept = search(False)
    if kept or read_span is None:
        return kept
    return search(True)


def _keep_call_phrase_by_dropping_tools(
    before: str,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Keep the call phrase when the tool names do not fit beside it.

    ``run_tests``, ``apply_patch``, and ``read_file`` stay when that name
    still fits beside ``First tool call now.``. A name that puts the line
    over ``budget`` stays out. The start line and the goal stay. Returns
    ``""`` when the phrase still does not fit beside the start line, the
    goal, and ``[truncated]``. A cut ends with ``[truncated]`` and does not
    split that marker.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not goal or not before:
        return ""
    start_line = ""
    if before.startswith(_SWE_START_PREFIX):
        start_line = before.splitlines()[0].strip()
        if not start_line.startswith(_SWE_START_PREFIX):
            return ""
    found: list[str] = []
    seen: set[str] = set()
    index = 0
    limit = len(before)
    while index < limit:
        while index < limit and before[index].isspace():
            index += 1
        if index >= limit:
            break
        start = index
        while index < limit and not before[index].isspace():
            index += 1
        verb = _swe_tool_word(before[start:index])
        if verb and verb not in seen:
            seen.add(verb)
            found.append(verb)
    suffix = "\n" + _SWE_CUT

    def render(verbs: tuple[str, ...]) -> str:
        selected = set(verbs)
        parts: list[str] = []
        for name in _SWE_CALL_VERBS:
            if name not in selected:
                continue
            if name == "read_file" and any(
                item in selected for item in ("apply_patch", "run_tests", "run_file")
            ):
                parts.append("read_file,")
            else:
                parts.append(name)
        operating = " ".join(parts)
        if start_line and operating:
            line = start_line + "\n" + operating + separator + _SWE_CALL_PHRASE
        elif start_line:
            line = start_line + "\n" + _SWE_CALL_PHRASE
        elif operating:
            line = operating + separator + _SWE_CALL_PHRASE
        else:
            line = _SWE_CALL_PHRASE
        joined = line + "\n" + goal
        if joined.rstrip().endswith(_SWE_CUT):
            return joined
        return joined + suffix

    def marker_stays_whole(text: str) -> bool:
        scan = 0
        while True:
            at = text.find("[", scan)
            if at < 0:
                return True
            if not text.startswith(_SWE_CUT, at):
                return False
            scan = at + len(_SWE_CUT)

    def fits(text: str, verbs: tuple[str, ...]) -> bool:
        if estimate_tokens(text) > budget:
            return False
        lines = text.splitlines()
        if lines.count(goal) != 1:
            return False
        if text.count(_SWE_CALL_PHRASE) != 1:
            return False
        if not text.rstrip().endswith(_SWE_CUT):
            return False
        if start_line and start_line not in lines:
            return False
        selected = set(verbs)
        for name in _SWE_CALL_VERBS:
            if name in selected:
                if text.count(name) != 1:
                    return False
            elif name in text:
                return False
        return marker_stays_whole(text)

    best = ""
    best_key: tuple[int, int] | None = None
    count = len(found)
    for mask in range(1 << count):
        verbs = tuple(found[i] for i in range(count) if mask & (1 << i))
        text = render(verbs)
        if not fits(text, verbs):
            continue
        key = (estimate_tokens(text), len(verbs))
        if best_key is None or key > best_key:
            best_key = key
            best = text
    return best


def _swe_marker_is_split(text: str) -> bool:
    """True when a ``[`` does not open a whole ``[truncated]``."""
    scan = 0
    while True:
        at = (text or "").find("[", scan)
        if at < 0:
            return False
        if not text.startswith(_SWE_CUT, at):
            return True
        scan = at + len(_SWE_CUT)


def _keep_run_tests_when_phrase_does_not_fit(
    before: str,
    goal: str,
    budget: int,
    source: str = "",
) -> str:
    """Keep ``run_tests`` whole when the call phrase does not fit.

    The phrase beside the start line, the goal, and ``[truncated]`` is
    over ``budget``. ``run_tests`` stays whole beside that start line and
    the goal. Filler after the name stays out, so the cut does not split
    ``[truncated]`` to fill the leftover tokens. ``source`` is the original
    task. The packed clip may already have dropped ``run_tests`` from
    ``before``. The name still counts when ``source`` contains it. Filler
    that remains in ``before`` stays out of the returned line. Returns
    ``""`` when that shorter line still does not fit. A cut ends with one
    whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not goal:
        return ""
    if "run_tests" not in (before or "") and "run_tests" not in (source or ""):
        return ""
    start_line = ""
    if before.startswith(_SWE_START_PREFIX):
        start_line = before.splitlines()[0].strip()
        if not start_line.startswith(_SWE_START_PREFIX):
            return ""
    body = start_line + "\n" + "run_tests" if start_line else "run_tests"
    joined = body + "\n" + goal
    if not joined.rstrip().endswith(_SWE_CUT):
        joined += "\n" + _SWE_CUT
    if estimate_tokens(joined) > budget:
        return ""
    lines = joined.splitlines()
    if lines.count(goal) != 1 or joined.count("run_tests") != 1:
        return ""
    if _SWE_CALL_PHRASE in joined:
        return ""
    if start_line and (start_line not in lines or not joined.startswith(start_line)):
        return ""
    if _SWE_START_PREFIX in before and _SWE_START_PREFIX not in joined:
        return ""
    if not joined.rstrip().endswith(_SWE_CUT) or joined.count(_SWE_CUT) != 1:
        return ""
    if _swe_marker_is_split(joined):
        return ""
    return joined


def _keep_file_whole_after_run_tests(
    before: str,
    protect: int,
    best: int,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Keep ``file.`` whole when the cut after ``run_tests`` splits it.

    The character cut left a prefix of ``file.``. Putting the rest of that
    word back is over ``budget``. The whole word ``most`` and the space
    after it give up the room so ``file.`` stays whole when that shorter
    text still fits. The cut ends on a word boundary. ``read_file``,
    ``apply_patch``, ``run_tests``, the call phrase, the start line, and
    the goal stay. A split word is not written back to fill the leftover
    token. Returns ``""`` when ``file.`` still does not fit. A cut ends
    with one whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or protect <= 0 or not before or not goal:
        return ""
    if best <= protect or best >= len(before):
        return ""
    if before[best - 1].isspace() or before[best].isspace():
        return ""
    start = best
    while start > 0 and not before[start - 1].isspace():
        start -= 1
    end = best
    while end < len(before) and not before[end].isspace():
        end += 1
    if start < protect or before[start:end] != "file.":
        return ""
    region = before[protect:end]
    if region.count("most ") != 1:
        return ""
    rel = region.find("most ")
    abs_at = protect + rel
    if abs_at <= 0 or abs_at >= start or not before[abs_at - 1].isspace():
        return ""
    body = (before[:abs_at] + before[abs_at + len("most ") : end]).rstrip()
    if not body.endswith("file.") or "most" in body or " test f " in body:
        return ""
    mark = body.find("GOAL:")
    if mark >= 0:
        body = body[:mark].rstrip()
    if not body.endswith("file."):
        return ""
    line = body + separator + _SWE_CALL_PHRASE
    joined = line + "\n" + goal
    if not joined.rstrip().endswith(_SWE_CUT):
        joined += "\n" + _SWE_CUT
    kept_source = before[:end]
    if estimate_tokens(joined) > budget:
        return ""
    if joined.splitlines().count(goal) != 1:
        return ""
    if joined.count(_SWE_CALL_PHRASE) != 1:
        return ""
    if joined.count("apply_patch") != kept_source.count("apply_patch"):
        return ""
    if joined.count("read_file") != kept_source.count("read_file"):
        return ""
    if joined.count("run_tests") != kept_source.count("run_tests"):
        return ""
    if joined.count("file.") != 1 or " test f " in joined or "most" in joined:
        return ""
    if not joined.rstrip().endswith(_SWE_CUT) or _swe_marker_is_split(joined):
        return ""
    if _SWE_START_PREFIX in kept_source and _SWE_START_PREFIX not in joined:
        return ""
    if kept_source.startswith(_SWE_START_PREFIX) and not joined.startswith(_SWE_START_PREFIX):
        return ""
    return joined


def _keep_test_whole_after_run_tests(
    before: str,
    protect: int,
    best: int,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Keep ``test`` whole when the cut after ``run_tests`` splits it.

    The character cut left a prefix of ``test``. Finishing that word and
    changing nothing else is over ``budget``. The whole word ``most`` and
    the space after it give up the room so ``test`` stays whole when that
    shorter text still fits. ``file.`` stays out, because it still does
    not fit beside that line. The cut ends on a word boundary.
    ``read_file``, ``apply_patch``, ``run_tests``, ``search``,
    ``(symbols, callers)``, the call phrase, the start line, and the goal
    stay. A split word is not written back to fill the leftover token.
    Returns ``""`` when ``test`` still does not fit, or when the split
    word is not ``test``. A cut ends with one whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or protect <= 0 or not before or not goal:
        return ""
    if best <= protect or best >= len(before):
        return ""
    if before[best - 1].isspace() or before[best].isspace():
        return ""
    start = best
    while start > 0 and not before[start - 1].isspace():
        start -= 1
    end = best
    while end < len(before) and not before[end].isspace():
        end += 1
    if start < protect or before[start:end] != "test":
        return ""
    region = before[protect:end]
    if region.count("most ") != 1:
        return ""
    rel = region.find("most ")
    abs_at = protect + rel
    if abs_at <= 0 or abs_at >= start or not before[abs_at - 1].isspace():
        return ""
    body = (before[:abs_at] + before[abs_at + len("most ") : end]).rstrip()
    if not body.endswith("test") or "most" in body or " tes " in body or "file." in body:
        return ""
    mark = body.find("GOAL:")
    if mark >= 0:
        body = body[:mark].rstrip()
    if not body.endswith("test") or "most" in body or " tes " in body or "file." in body:
        return ""
    line = body + separator + _SWE_CALL_PHRASE
    joined = line + "\n" + goal
    if not joined.rstrip().endswith(_SWE_CUT):
        joined += "\n" + _SWE_CUT
    kept_source = before[:end]
    if estimate_tokens(joined) > budget:
        return ""
    if joined.splitlines().count(goal) != 1:
        return ""
    if joined.count(_SWE_CALL_PHRASE) != 1:
        return ""
    if " test " not in joined or " tes " in joined:
        return ""
    if "file." in joined or "most" in joined:
        return ""
    if joined.count("apply_patch") != kept_source.count("apply_patch"):
        return ""
    if joined.count("read_file") != kept_source.count("read_file"):
        return ""
    if joined.count("run_tests") != kept_source.count("run_tests"):
        return ""
    if "search" in kept_source and "search" not in joined:
        return ""
    if "(symbols, callers)" in kept_source and "(symbols, callers)" not in joined:
        return ""
    if not joined.rstrip().endswith(_SWE_CUT) or _swe_marker_is_split(joined):
        return ""
    if _SWE_START_PREFIX in kept_source and _SWE_START_PREFIX not in joined:
        return ""
    if kept_source.startswith(_SWE_START_PREFIX) and not joined.startswith(_SWE_START_PREFIX):
        return ""
    return joined


def _keep_relevant_whole_after_run_tests(
    before: str,
    protect: int,
    best: int,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Keep ``relevant`` whole when the cut after ``run_tests`` splits it.

    The character cut left a prefix of ``relevant``. Finishing that word
    and changing nothing else is over ``budget``. The whole word ``most``
    and the space after it give up the room so ``relevant`` stays whole
    when that shorter text still fits. ``test`` and ``file.`` stay out,
    because they still do not fit beside that line. The cut ends on a
    word boundary. ``read_file``, ``apply_patch``, ``run_tests``,
    ``search``, ``(symbols, callers)``, the call phrase, the start line,
    and the goal stay. A split word is not written back to fill the
    leftover token. Returns ``""`` when ``relevant`` still does not fit,
    or when the split word is not ``relevant``. A cut ends with one
    whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or protect <= 0 or not before or not goal:
        return ""
    if best <= protect or best >= len(before):
        return ""
    if before[best - 1].isspace() or before[best].isspace():
        return ""
    start = best
    while start > 0 and not before[start - 1].isspace():
        start -= 1
    end = best
    while end < len(before) and not before[end].isspace():
        end += 1
    if start < protect or before[start:end] != "relevant":
        return ""
    region = before[protect:end]
    if region.count("most ") != 1:
        return ""
    rel = region.find("most ")
    abs_at = protect + rel
    if abs_at <= 0 or abs_at >= start or not before[abs_at - 1].isspace():
        return ""
    body = (before[:abs_at] + before[abs_at + len("most ") : end]).rstrip()
    if (
        not body.endswith("relevant")
        or "most" in body
        or " releva " in body
        or " test " in body
        or "file." in body
    ):
        return ""
    mark = body.find("GOAL:")
    if mark >= 0:
        body = body[:mark].rstrip()
    if (
        not body.endswith("relevant")
        or "most" in body
        or " releva " in body
        or " test " in body
        or "file." in body
    ):
        return ""
    line = body + separator + _SWE_CALL_PHRASE
    joined = line + "\n" + goal
    if not joined.rstrip().endswith(_SWE_CUT):
        joined += "\n" + _SWE_CUT
    kept_source = before[:end]
    if estimate_tokens(joined) > budget:
        return ""
    if joined.splitlines().count(goal) != 1:
        return ""
    if joined.count(_SWE_CALL_PHRASE) != 1:
        return ""
    if " relevant " not in joined or " releva " in joined:
        return ""
    if "most" in joined or " test " in joined or "file." in joined:
        return ""
    if joined.count("apply_patch") != kept_source.count("apply_patch"):
        return ""
    if joined.count("read_file") != kept_source.count("read_file"):
        return ""
    if joined.count("run_tests") != kept_source.count("run_tests"):
        return ""
    if "search" in kept_source and "search" not in joined:
        return ""
    if "(symbols, callers)" in kept_source and "(symbols, callers)" not in joined:
        return ""
    if not joined.rstrip().endswith(_SWE_CUT) or _swe_marker_is_split(joined):
        return ""
    if _SWE_START_PREFIX in kept_source and _SWE_START_PREFIX not in joined:
        return ""
    if kept_source.startswith(_SWE_START_PREFIX) and not joined.startswith(_SWE_START_PREFIX):
        return ""
    return joined


def _drop_partial_most_after_run_tests(
    before: str,
    protect: int,
    best: int,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Drop a partial ``most`` when the cut after ``run_tests`` splits it.

    The character cut left a prefix of ``most``. Finishing that word and
    changing nothing else is over ``budget``. Dropping the partial word
    leaves the line ending on ``the``. That shorter text still fits.
    ``relevant``, ``test``, and ``file.`` stay out, because they still
    do not fit beside that line. The cut ends on a word boundary.
    ``read_file``, ``apply_patch``, ``run_tests``, ``search``,
    ``(symbols, callers)``, the call phrase, the start line, and the goal
    stay. A split word is not written back to fill the leftover token.
    Returns ``""`` when that shorter text does not fit, when the whole
    word ``most`` still fits, or when the split word is not ``most``. A
    cut ends with one whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or protect <= 0 or not before or not goal:
        return ""
    if best <= protect or best >= len(before):
        return ""
    if before[best - 1].isspace() or before[best].isspace():
        return ""
    start = best
    while start > 0 and not before[start - 1].isspace():
        start -= 1
    end = best
    while end < len(before) and not before[end].isspace():
        end += 1
    if start < protect or before[start:end] != "most":
        return ""
    finished_body = before[:end].rstrip()
    mark = finished_body.find("GOAL:")
    if mark >= 0:
        finished_body = finished_body[:mark].rstrip()
    if not finished_body.endswith("most") or " mo " in finished_body:
        return ""
    finished_line = finished_body + separator + _SWE_CALL_PHRASE
    finished = finished_line + "\n" + goal
    if not finished.rstrip().endswith(_SWE_CUT):
        finished += "\n" + _SWE_CUT
    if estimate_tokens(finished) <= budget:
        return ""
    body = before[:start].rstrip()
    mark = body.find("GOAL:")
    if mark >= 0:
        body = body[:mark].rstrip()
    if not body.endswith(" the") or "most" in body or " mo " in body:
        return ""
    line = body + separator + _SWE_CALL_PHRASE
    joined = line + "\n" + goal
    if not joined.rstrip().endswith(_SWE_CUT):
        joined += "\n" + _SWE_CUT
    kept_source = before[:end]
    if estimate_tokens(joined) > budget:
        return ""
    if joined.splitlines().count(goal) != 1:
        return ""
    if joined.count(_SWE_CALL_PHRASE) != 1:
        return ""
    if " on the " not in joined or " mo " in joined or "most" in joined:
        return ""
    if " relevant " in joined or " test " in joined or "file." in joined:
        return ""
    if joined.count("apply_patch") != kept_source.count("apply_patch"):
        return ""
    if joined.count("read_file") != kept_source.count("read_file"):
        return ""
    if joined.count("run_tests") != kept_source.count("run_tests"):
        return ""
    if "search" in kept_source and "search" not in joined:
        return ""
    if "(symbols, callers)" in kept_source and "(symbols, callers)" not in joined:
        return ""
    if not joined.rstrip().endswith(_SWE_CUT) or _swe_marker_is_split(joined):
        return ""
    if _SWE_START_PREFIX in kept_source and _SWE_START_PREFIX not in joined:
        return ""
    if kept_source.startswith(_SWE_START_PREFIX) and not joined.startswith(_SWE_START_PREFIX):
        return ""
    return joined


def _drop_partial_on_after_run_tests(
    before: str,
    protect: int,
    best: int,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Drop a partial ``on`` when the cut after ``run_tests`` splits it.

    The character cut left a prefix of ``on``. Finishing that word and
    changing nothing else is over ``budget``. Dropping the partial word
    leaves the line ending on ``run_tests``. That shorter text still fits.
    The cut ends on a word boundary. ``read_file``, ``apply_patch``,
    ``run_tests``, the call phrase, the start line, and the goal stay.
    ``search`` and ``(symbols, callers)`` stay when the cut still has
    them. The leading ``[truncated]`` on the operating line stays whole.
    A split word is not written back to fill the leftover token. Returns
    ``""`` when that shorter text does not fit, when the whole word
    ``on`` still fits, or when the split word is not ``on``. A cut ends
    with one whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or protect <= 0 or not before or not goal:
        return ""
    if best <= protect or best >= len(before):
        return ""
    if before[best - 1].isspace() or before[best].isspace():
        return ""
    start = best
    while start > 0 and not before[start - 1].isspace():
        start -= 1
    end = best
    while end < len(before) and not before[end].isspace():
        end += 1
    if start < protect or before[start:end] != "on":
        return ""
    finished_body = before[:end].rstrip()
    mark = finished_body.find("GOAL:")
    if mark >= 0:
        finished_body = finished_body[:mark].rstrip()
    if not finished_body.endswith(" on") or " o " in finished_body:
        return ""
    finished_line = finished_body + separator + _SWE_CALL_PHRASE
    finished = finished_line + "\n" + goal
    if not finished.rstrip().endswith(_SWE_CUT):
        finished += "\n" + _SWE_CUT
    if estimate_tokens(finished) <= budget:
        return ""
    body = before[:start].rstrip()
    mark = body.find("GOAL:")
    if mark >= 0:
        body = body[:mark].rstrip()
    if not body.endswith("run_tests") or " o " in body or body.endswith(" on"):
        return ""
    line = body + separator + _SWE_CALL_PHRASE
    joined = line + "\n" + goal
    if not joined.rstrip().endswith(_SWE_CUT):
        joined += "\n" + _SWE_CUT
    kept_source = before[:end]
    if estimate_tokens(joined) > budget:
        return ""
    if joined.splitlines().count(goal) != 1:
        return ""
    if joined.count(_SWE_CALL_PHRASE) != 1:
        return ""
    if " o " in joined or " on " in joined:
        return ""
    if not line.endswith("run_tests" + separator + _SWE_CALL_PHRASE):
        return ""
    if joined.count("apply_patch") != kept_source.count("apply_patch"):
        return ""
    if joined.count("read_file") != kept_source.count("read_file"):
        return ""
    if joined.count("run_tests") != kept_source.count("run_tests"):
        return ""
    if "search" in kept_source and "search" not in joined:
        return ""
    if "(symbols, callers)" in kept_source and "(symbols, callers)" not in joined:
        return ""
    rows = body.splitlines()
    if len(rows) >= 2 and rows[1].startswith(_SWE_CUT):
        joined_rows = joined.splitlines()
        if len(joined_rows) < 2 or not joined_rows[1].startswith(_SWE_CUT):
            return ""
    if not joined.rstrip().endswith(_SWE_CUT) or _swe_marker_is_split(joined):
        return ""
    if _SWE_START_PREFIX in kept_source and _SWE_START_PREFIX not in joined:
        return ""
    if kept_source.startswith(_SWE_START_PREFIX) and not joined.startswith(_SWE_START_PREFIX):
        return ""
    return joined


def _drop_partial_the_after_run_tests(
    before: str,
    protect: int,
    best: int,
    separator: str,
    goal: str,
    budget: int,
) -> str:
    """Drop a partial ``the`` when the cut after ``run_tests`` splits it.

    The character cut left a prefix of ``the``. Finishing that word and
    changing nothing else is over ``budget``. Dropping the partial word
    leaves the line ending on ``on``. That shorter text still fits.
    ``most``, ``relevant``, ``test``, and ``file.`` stay out, because
    they still do not fit beside that line. The cut ends on a word
    boundary. ``read_file``, ``apply_patch``, ``run_tests``, the call
    phrase, the start line, and the goal stay. ``search`` and
    ``(symbols, callers)`` stay when the cut still has them. The leading
    ``[truncated]`` on the operating line stays whole. A split word is
    not written back to fill the leftover token. Returns ``""`` when that
    shorter text does not fit, when the whole word ``the`` still fits,
    or when the split word is not ``the``. A cut ends with one whole
    ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or protect <= 0 or not before or not goal:
        return ""
    if best <= protect or best >= len(before):
        return ""
    if before[best - 1].isspace() or before[best].isspace():
        return ""
    start = best
    while start > 0 and not before[start - 1].isspace():
        start -= 1
    end = best
    while end < len(before) and not before[end].isspace():
        end += 1
    if start < protect or before[start:end] != "the":
        return ""
    finished_body = before[:end].rstrip()
    mark = finished_body.find("GOAL:")
    if mark >= 0:
        finished_body = finished_body[:mark].rstrip()
    if not finished_body.endswith(" the") or " t " in finished_body:
        return ""
    finished_line = finished_body + separator + _SWE_CALL_PHRASE
    finished = finished_line + "\n" + goal
    if not finished.rstrip().endswith(_SWE_CUT):
        finished += "\n" + _SWE_CUT
    if estimate_tokens(finished) <= budget:
        return ""
    body = before[:start].rstrip()
    mark = body.find("GOAL:")
    if mark >= 0:
        body = body[:mark].rstrip()
    if not body.endswith(" on") or " t " in body or body.endswith(" the"):
        return ""
    line = body + separator + _SWE_CALL_PHRASE
    joined = line + "\n" + goal
    if not joined.rstrip().endswith(_SWE_CUT):
        joined += "\n" + _SWE_CUT
    kept_source = before[:end]
    if estimate_tokens(joined) > budget:
        return ""
    if joined.splitlines().count(goal) != 1:
        return ""
    if joined.count(_SWE_CALL_PHRASE) != 1:
        return ""
    if " on " not in joined or " on t " in joined or " on the " in joined or " t " in joined:
        return ""
    if "most" in joined or " relevant " in joined or " test " in joined or "file." in joined:
        return ""
    if not line.endswith(" on" + separator + _SWE_CALL_PHRASE):
        return ""
    if joined.count("apply_patch") != kept_source.count("apply_patch"):
        return ""
    if joined.count("read_file") != kept_source.count("read_file"):
        return ""
    if joined.count("run_tests") != kept_source.count("run_tests"):
        return ""
    if "search" in kept_source and "search" not in joined:
        return ""
    if "(symbols, callers)" in kept_source and "(symbols, callers)" not in joined:
        return ""
    rows = body.splitlines()
    if len(rows) >= 2 and rows[1].startswith(_SWE_CUT):
        joined_rows = joined.splitlines()
        if len(joined_rows) < 2 or not joined_rows[1].startswith(_SWE_CUT):
            return ""
    if not joined.rstrip().endswith(_SWE_CUT) or _swe_marker_is_split(joined):
        return ""
    if _SWE_START_PREFIX in kept_source and _SWE_START_PREFIX not in joined:
        return ""
    if kept_source.startswith(_SWE_START_PREFIX) and not joined.startswith(_SWE_START_PREFIX):
        return ""
    return joined


def _retain_packed_operating(text: str, clip: str, budget: int) -> str:
    """Keep the call phrase in the packed operating return.

    Filler before ``First tool call now.`` gives up the room so that phrase
    stays beside the first ``GOAL:`` line. When the floor through
    ``run_tests`` leaves no room for that phrase, filler before
    ``run_tests`` gives up the room instead, including an embedded
    ``[truncated]``. ``read_file``, ``apply_patch``, and ``run_tests`` stay
    whole. The start line stays. When that drop removes ``implementation,``,
    the leftover words ``the`` and ``then`` between ``apply_patch`` and
    ``run_tests`` are dropped too when the shorter line still fits.
    ``[truncated]`` stays whole. When the pack has no ``run_tests`` and the
    original operating line still has it, filler before that name gives up
    the room so ``apply_patch`` and ``run_tests`` stay beside the phrase.
    ``read_file`` is dropped only when keeping it puts that set over the
    budget. When ``run_tests`` still does not fit, it stays out and
    ``read_file`` is dropped so ``apply_patch`` stays whole beside the
    phrase. The name is not cut into a fragment. When ``apply_patch`` does
    not fit beside the phrase either, ``run_tests``, ``apply_patch``, and
    ``read_file`` stay out. The phrase stays beside the start line and the
    goal. A character cut inside a tool name drops that fragment when the
    name is not already whole. The whole name stays when the cut already
    includes it. ``[truncated]`` is not split. A later distinct ``GOAL:``
    line gives up localize-preamble room
    and stays inside the same budget. When that shorten drops ``search``,
    the leftover span ``with (symbols, callers) and `` is dropped too when
    the shorter text still fits. When there is no later goal and ``search``
    is already gone, the leftover span ``(symbols, callers) and `` is
    dropped when the shorter text still fits. ``read_file``, ``apply_patch``,
    ``run_tests``, the call phrase, and the start line stay. A text that
    still contains ``search`` is left as it is. When that full span is
    already gone and the cut left ``[truncated] callers) and ``, that
    leftover is dropped when ``search`` is already gone and the shorter
    text still fits. ``read_file``, ``apply_patch``, ``run_tests``,
    `` on `` when the line already has it, the call phrase, the start
    line, and the goal stay. ``callers)`` does not stay. A split word
    is not written back to fill the leftover token. Tool names stay whole. The first goal,
    the call phrase, ``run_tests`` when that shorten still has it, and the
    start-files line when the pack already has it stay. Goal order stays
    chronological. A line already kept is not copied. A later line that
    does not fit beside those pieces and ``[truncated]`` is left out. A
    pack with no call phrase uses ``_retain_literal_goal``. When the
    phrase still does not fit beside the start line, the goal, and
    ``[truncated]``, and that literal-goal cut would split the marker,
    ``run_tests`` stays whole beside the start line and the goal. The
    phrase stays out. Filler after ``run_tests`` stays out, so the cut
    does not split ``[truncated]`` to fill the leftover tokens. When that
    shorter line does not fit, the return stays ``_retain_literal_goal``.
    When the packed clip has already dropped ``run_tests`` and the phrase
    still does not fit beside the intact start line, a leftover filler
    word gives up the room. ``run_tests`` from the original task stays
    whole beside that start line and the goal when the shorter line fits.
    The phrase stays out. The start line is not split to force the phrase
    in. A later goal stays on the existing path. When that shorter line
    does not fit, the intact start line and the goal stay with one whole
    ``[truncated]`` when that text fits. ``run_tests`` stays out. The
    phrase stays out. A split ``[truncated]`` is not inserted to fill the
    leftover token. When the start line does not fit beside the goal and
    ``[truncated]``, the filename after the label stays whole beside the
    goal and one ``[truncated]`` when that shorter text fits. The label
    may be dropped. The filename is not cut, and it is not dropped to
    keep the label. When that filename text does not fit, the existing
    cut stays. When the packed start line has already dropped the
    filename, the name is read from the original task line. The label
    stays out when it does not fit beside the goal and ``[truncated]``.
    The filename stays whole beside the goal and one ``[truncated]``
    when that text fits. ``run_tests`` stays out. The phrase stays out.
    A partial label is not left in the cut. When that text does not fit,
    the existing cut stays. An empty operating pack is not this return.
    ``_clip_swe_task`` keeps the goal line in that case when the filename
    text does not fit. When the cut after ``run_tests`` lands inside
    ``file.``, the whole word ``most`` and the space after it give up the
    room so ``file.`` stays whole when that shorter text still fits. When
    that cut lands inside ``test`` instead, finishing the word without
    dropping another word is over the budget, and ``file.`` still does
    not fit. The same word ``most`` and the space after it give up the
    room so ``test`` stays whole. ``file.`` stays out. The cut ends on a
    word boundary. Tool names, the call phrase, the start line, and the
    goal stay. A split word is not written back to fill the leftover
    token. When that cut lands inside ``relevant`` instead, finishing
    the word without dropping another word is over the budget. The same
    word ``most`` and the space after it give up the room so ``relevant``
    stays whole when that shorter text still fits. ``test`` and
    ``file.`` stay out. The cut ends on a word boundary. Tool names,
    ``search``, ``(symbols, callers)``, the call phrase, the start line,
    and the goal stay. A split word is not written back to fill the
    leftover token.     When that cut lands inside ``most`` instead,
    finishing the word without dropping another word is over the budget.
    The partial word is dropped. The line ends on ``the``. ``relevant``,
    ``test``, and ``file.`` stay out. The cut ends on a word boundary.
    Tool names, ``search``, ``(symbols, callers)``, the call phrase, the
    start line, and the goal stay. A split word is not written back to
    fill the leftover token. When that cut lands inside ``on`` instead,
    finishing the word without dropping another word is over the budget.
    The partial word is dropped. The line ends on ``run_tests``. The cut
    ends on a word boundary. Tool names, the call phrase, the start line,
    and the goal stay. ``search`` and ``(symbols, callers)`` stay when
    the cut still has them. The leading ``[truncated]`` on the operating
    line stays whole. A split word is not written back to fill the
    leftover token. When that cut lands inside ``the`` instead, finishing
    the word without dropping another word is over the budget. The
    partial word is dropped. The line ends on ``on``. ``most``,
    ``relevant``, ``test``, and ``file.`` stay out. The cut ends on a
    word boundary. Tool names, the call phrase, the start line, and the
    goal stay. ``search`` and ``(symbols, callers)`` stay when the cut
    still has them. The leading ``[truncated]`` on the operating line
    stays whole. A split word is not written back to fill the leftover
    token. A cut ends with ``[truncated]`` and does not split
    that marker.
    """
    from memory.tokens import estimate_tokens

    goal = _literal_goal_line(text)
    if (
        not goal
        or not clip
        or budget <= 0
        or goal in clip.splitlines()
        or _SWE_CALL_PHRASE not in clip
    ):
        return _retain_literal_goal(text, clip, budget)
    raw = clip
    if raw.endswith("\n" + _SWE_CUT):
        raw = raw[: -(len(_SWE_CUT) + 1)]
    elif raw.endswith(_SWE_CUT):
        raw = raw[: -len(_SWE_CUT)].rstrip()
    phrase_at = raw.rfind(_SWE_CALL_PHRASE)
    if phrase_at < 0:
        return _retain_literal_goal(text, clip, budget)
    before = raw[:phrase_at].rstrip()
    protect = 0
    if "run_tests" in clip:
        at = before.find("run_tests")
        if at < 0:
            return _retain_literal_goal(text, clip, budget)
        protect = at + len("run_tests")
    separator = "\n" if phrase_at > 0 and raw[phrase_at - 1] == "\n" else " "
    suffix = "\n" + _SWE_CUT

    def packed(keep: int) -> str:
        body = before[:keep].rstrip()
        mark = body.find("GOAL:")
        if mark >= 0:
            body = body[:mark].rstrip()
        if not body:
            line = _SWE_CALL_PHRASE
        else:
            line = body + separator + _SWE_CALL_PHRASE
        joined = line + "\n" + goal
        if joined.rstrip().endswith(_SWE_CUT):
            return joined
        return joined + suffix

    dropped_tools_for_phrase = False
    if estimate_tokens(packed(protect)) > budget:
        chosen = _phrase_by_dropping_preamble_filler(
            before, protect, separator, goal, budget
        )
        if not chosen:
            chosen = _keep_call_phrase_by_dropping_tools(
                before, separator, goal, budget
            )
            if chosen:
                dropped_tools_for_phrase = True
        if not chosen:
            literal = _retain_literal_goal(text, clip, budget)
            if _swe_marker_is_split(literal):
                kept = _keep_run_tests_when_phrase_does_not_fit(before, goal, budget)
                if kept:
                    return _with_later_packed_goal(text, kept, goal, budget, clip)
            restored = _keep_filename_when_packed_start_dropped_it(
                text, before, goal, budget
            )
            if restored:
                return _with_later_packed_goal(text, restored, goal, budget, clip)
            return literal
    else:
        operating = _swe_operating_lines(text)
        operating_text = "\n".join(operating)
        original_start = next(
            (line for line in operating if line.startswith(_SWE_START_PREFIX)),
            "",
        )
        start_line = before.splitlines()[0].strip() if before else ""
        if (
            original_start
            and start_line == original_start
            and _SWE_CUT not in start_line
            and "run_tests" in operating_text
            and not _later_literal_goals(text, goal)
        ):
            phrase_line = start_line + "\n" + _SWE_CALL_PHRASE + "\n" + goal + "\n" + _SWE_CUT
            if estimate_tokens(phrase_line) > budget:
                kept = _keep_run_tests_when_phrase_does_not_fit(
                    before, goal, budget, source=operating_text
                )
                if kept:
                    return _with_later_packed_goal(text, kept, goal, budget, clip)
                whole = start_line + "\n" + goal + "\n" + _SWE_CUT
                if (
                    estimate_tokens(whole) <= budget
                    and whole.splitlines().count(goal) == 1
                    and whole.count(_SWE_CUT) == 1
                    and whole.startswith(start_line)
                    and "run_tests" not in whole
                    and _SWE_CALL_PHRASE not in whole
                    and not _swe_marker_is_split(whole)
                ):
                    return _with_later_packed_goal(text, whole, goal, budget, clip)
                filename = start_line[len(_SWE_START_PREFIX) :].strip()
                if (
                    filename
                    and _SWE_CUT not in filename
                    and _SWE_CALL_PHRASE not in filename
                    and "run_tests" not in filename
                ):
                    named = filename + "\n" + goal + "\n" + _SWE_CUT
                    if (
                        estimate_tokens(named) <= budget
                        and named.splitlines().count(goal) == 1
                        and named.count(_SWE_CUT) == 1
                        and filename in named.splitlines()
                        and named.startswith(filename)
                        and "run_tests" not in named
                        and _SWE_CALL_PHRASE not in named
                        and _SWE_START_PREFIX not in named
                        and not _swe_marker_is_split(named)
                    ):
                        return _with_later_packed_goal(text, named, goal, budget, clip)
        restored = _keep_filename_when_packed_start_dropped_it(
            text, before, goal, budget
        )
        if restored:
            return _with_later_packed_goal(text, restored, goal, budget, clip)
        lo, hi = protect, len(before)
        best = protect
        while lo <= hi:
            mid = (lo + hi) // 2
            if estimate_tokens(packed(mid)) <= budget:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        span = _tool_cut_span(before, best)
        fragment = False
        if span is not None:
            verb = _swe_tool_word(before[span[0] : span[1]])
            kept_word = before[span[0] : best]
            fragment = bool(verb) and kept_word != verb and not kept_word.startswith(verb)
        if fragment:
            dropped = _keep_call_phrase_by_dropping_tools(
                before, separator, goal, budget
            )
            if dropped:
                chosen = dropped
                dropped_tools_for_phrase = True
            else:
                chosen = packed(span[0])
        else:
            kept_file = _keep_file_whole_after_run_tests(
                before, protect, best, separator, goal, budget
            )
            kept_test = ""
            kept_relevant = ""
            dropped_most = ""
            dropped_on = ""
            dropped_the = ""
            if not kept_file:
                kept_test = _keep_test_whole_after_run_tests(
                    before, protect, best, separator, goal, budget
                )
            if not kept_file and not kept_test:
                kept_relevant = _keep_relevant_whole_after_run_tests(
                    before, protect, best, separator, goal, budget
                )
            if not kept_file and not kept_test and not kept_relevant:
                dropped_most = _drop_partial_most_after_run_tests(
                    before, protect, best, separator, goal, budget
                )
            if not kept_file and not kept_test and not kept_relevant and not dropped_most:
                dropped_on = _drop_partial_on_after_run_tests(
                    before, protect, best, separator, goal, budget
                )
            if (
                not kept_file
                and not kept_test
                and not kept_relevant
                and not dropped_most
                and not dropped_on
            ):
                dropped_the = _drop_partial_the_after_run_tests(
                    before, protect, best, separator, goal, budget
                )
            chosen = (
                kept_file
                or kept_test
                or kept_relevant
                or dropped_most
                or dropped_on
                or dropped_the
                or packed(best)
            )
    if estimate_tokens(chosen) > budget or goal not in chosen.splitlines():
        return _retain_literal_goal(text, clip, budget)
    if chosen.count(goal) != 1 or _SWE_CALL_PHRASE not in chosen:
        return _retain_literal_goal(text, clip, budget)
    if (
        "run_tests" in clip
        and "run_tests" not in chosen
        and not dropped_tools_for_phrase
    ):
        return _retain_literal_goal(text, clip, budget)
    if _SWE_START_PREFIX in clip and _SWE_START_PREFIX not in chosen:
        restored = _keep_filename_when_packed_start_dropped_it(
            text, before, goal, budget
        )
        if restored:
            return _with_later_packed_goal(text, restored, goal, budget, clip)
        return _retain_literal_goal(text, clip, budget)
    if "run_tests" not in clip:
        restored = _restore_run_tests_by_dropping_filler(text, clip, goal, budget)
        if restored:
            chosen = restored
        elif "apply_patch" in clip and "apply_patch" not in chosen:
            kept = _keep_apply_patch_by_dropping_filler(clip, goal, budget)
            if kept:
                chosen = kept
    return _with_later_packed_goal(text, chosen, goal, budget, clip)


def _keep_filename_when_packed_start_dropped_it(
    text: str,
    before: str,
    goal: str,
    budget: int,
) -> str:
    """Keep the filename when the packed start line already dropped it.

    The name is read from the original task line. The packed clip no
    longer contains it. The label beside the goal and one ``[truncated]``
    is over ``budget``, so the label stays out. The filename stays whole
    beside the goal and one ``[truncated]`` when that text fits.
    ``run_tests`` stays out. The call phrase stays out. A later goal
    stays on the existing path. Returns ``""`` when that filename text
    does not fit. A cut ends with one whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not goal or _SWE_BRIEF_MARK in (text or ""):
        return ""
    if _later_literal_goals(text, goal):
        return ""
    operating = _swe_operating_lines(text)
    operating_text = "\n".join(operating)
    original_start = next(
        (line for line in operating if line.startswith(_SWE_START_PREFIX)),
        "",
    )
    if (
        not original_start
        or _SWE_CUT in original_start
        or "run_tests" not in operating_text
    ):
        return ""
    filename = original_start[len(_SWE_START_PREFIX) :].strip()
    if (
        not filename
        or _SWE_CUT in filename
        or _SWE_CALL_PHRASE in filename
        or "run_tests" in filename
        or filename in (before or "")
    ):
        return ""
    packed_start = ""
    for line in (before or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(_SWE_START_PREFIX) or _SWE_START_PREFIX.startswith(stripped):
            packed_start = stripped
        break
    if not packed_start or filename in packed_start:
        return ""
    phrase_line = original_start + "\n" + _SWE_CALL_PHRASE + "\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(phrase_line) <= budget:
        return ""
    run_line = original_start + "\nrun_tests\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(run_line) <= budget:
        return ""
    whole = original_start + "\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(whole) <= budget:
        return ""
    label = _SWE_START_PREFIX + "\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(label) <= budget:
        return ""
    named = filename + "\n" + goal + "\n" + _SWE_CUT
    if (
        estimate_tokens(named) <= budget
        and named.splitlines().count(goal) == 1
        and named.count(_SWE_CUT) == 1
        and filename in named.splitlines()
        and named.startswith(filename)
        and named.rstrip().endswith(_SWE_CUT)
        and "run_tests" not in named
        and _SWE_CALL_PHRASE not in named
        and _SWE_START_PREFIX not in named
        and not _swe_marker_is_split(named)
    ):
        return named
    return ""


def _keep_goal_when_filename_does_not_fit(text: str, budget: int) -> str:
    """Keep the first ``GOAL:`` line when the filename text does not fit.

    The operating pack is empty, so the head clip is filler. The filename
    beside the goal and one ``[truncated]`` is over ``budget``. The goal
    and one ``[truncated]`` fit. The filename stays out. ``run_tests``
    stays out. The call phrase stays out. Filler stays out. A later goal
    stays on the existing path. Returns ``""`` when that goal line does
    not fit. A cut ends with one whole ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or _SWE_BRIEF_MARK in (text or ""):
        return ""
    goal = _literal_goal_line(text)
    if not goal or _later_literal_goals(text, goal):
        return ""
    operating = _swe_operating_lines(text)
    operating_text = "\n".join(operating)
    original_start = next(
        (line for line in operating if line.startswith(_SWE_START_PREFIX)),
        "",
    )
    if (
        not original_start
        or _SWE_CUT in original_start
        or "run_tests" not in operating_text
    ):
        return ""
    phrase_line = original_start + "\n" + _SWE_CALL_PHRASE + "\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(phrase_line) <= budget:
        return ""
    run_line = original_start + "\nrun_tests\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(run_line) <= budget:
        return ""
    whole = original_start + "\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(whole) <= budget:
        return ""
    filename = original_start[len(_SWE_START_PREFIX) :].strip()
    if (
        not filename
        or _SWE_CUT in filename
        or _SWE_CALL_PHRASE in filename
        or "run_tests" in filename
    ):
        return ""
    named = filename + "\n" + goal + "\n" + _SWE_CUT
    if estimate_tokens(named) <= budget:
        return ""
    bare = goal + "\n" + _SWE_CUT
    if (
        estimate_tokens(bare) <= budget
        and bare.splitlines().count(goal) == 1
        and bare.count(_SWE_CUT) == 1
        and bare.rstrip().endswith(_SWE_CUT)
        and filename not in bare
        and "run_tests" not in bare
        and _SWE_CALL_PHRASE not in bare
        and _SWE_START_PREFIX not in bare
        and not _swe_marker_is_split(bare)
    ):
        return _with_later_packed_goal(text, bare, goal, budget, "")
    return ""


def _clip_swe_task(text: str, budget: int) -> str:
    """Head-clip a task message.

    A cut inside the brief keeps the request, decisions, files, and pending.
    The start-files line and the first-tool-call line share that same budget
    when the head clip would drop them. The SWE goal sentence is kept whole
    in that room when it still fits beside those lines, and the benchmark
    label is left out. A whole ``GOAL:`` line past that head stays inside
    the same budget. Filler at the end of the head gives up the room. A head
    that already contains ``run_tests`` still contains it. The packed
    operating return keeps that same first line inside the budget the pack
    already used. The tail of the pack gives up the room, and ``run_tests``
    stays when it still fits beside the line. When the pack contains
    ``First tool call now.``, filler before that phrase gives up the room
    first so the phrase stays beside the first ``GOAL:`` line. When that
    pack has no ``run_tests`` and the original operating line still has it,
    filler before ``run_tests`` gives up the room so ``apply_patch`` and
    ``run_tests`` stay beside the phrase. ``read_file`` is dropped only when
    keeping it puts those pieces over the budget. When ``run_tests`` still
    does not fit, it stays out and ``read_file`` is dropped so
    ``apply_patch`` stays whole beside the phrase. The name is not cut into
    a fragment. When ``apply_patch`` does not fit beside the phrase either,
    it stays out, and so do ``read_file`` and ``run_tests``. The phrase stays
    beside the start line and the goal. When that phrase does not fit beside
    the start line, the goal, and ``[truncated]`` either, the phrase stays
    out. ``run_tests`` stays whole beside the start line and the goal when
    that shorter line fits. Filler after ``run_tests`` stays out, so the cut
    does not split ``[truncated]`` to fill the leftover tokens. When the
    packed call line has already dropped ``run_tests``, a leftover filler
    word gives up the room. ``run_tests`` from the original task stays
    whole beside the intact start line and the goal when that shorter line
    fits. The phrase stays out. The start line is not split to force the
    phrase in. When that shorter line does not fit, the intact start line
    and the goal stay with one whole ``[truncated]`` when that text fits.
    ``run_tests`` stays out. The phrase stays out. A split ``[truncated]``
    is not inserted to fill the leftover token. When the start line does
    not fit beside the goal and ``[truncated]``, the filename after the
    label stays whole beside the goal and one ``[truncated]`` when that
    shorter text fits. The label may be dropped. The filename is not cut,
    and it is not dropped to keep the label. When the packed start line
    has already dropped that filename, the name is read from the original
    task line. The label stays out when it does not fit beside the goal
    and ``[truncated]``. The filename stays whole beside the goal and one
    ``[truncated]`` when that text fits. ``run_tests`` stays out. The
    phrase stays out. A partial label is not left in the cut. When that
    text does not fit, the existing cut stays. When the filename text
    does not fit and the operating pack is empty, the first ``GOAL:``
    line stays with one whole ``[truncated]`` when that text fits. The
    filename stays out. ``run_tests`` stays out. The phrase stays out.
    Filler from the head stays out. A later ``GOAL:`` line stays on the
    existing path. When that goal line does not fit, the existing cut stays.
    A character cut inside a tool name drops that fragment when the name is
    not already whole. The whole name stays when the cut already includes it.
    ``[truncated]`` is not split. When the pack has no later ``GOAL:`` line
    and ``search`` is already gone, the leftover span
    ``(symbols, callers) and `` is dropped when the shorter text still fits.
    ``read_file``, ``apply_patch``, ``run_tests``, the call phrase, and the
    start line stay. A text that still contains ``search`` is left as it is.
    When that full span is already gone and the cut left
    ``[truncated] callers) and ``, that leftover is dropped when
    ``search`` is already gone and the shorter text still fits.
    ``read_file``, ``apply_patch``, ``run_tests``, `` on `` when the
    line already has it, the call phrase, the start line, and the goal
    stay. ``callers)`` does not stay. A split word is not written back
    to fill the leftover token. When the cut after ``run_tests`` lands
    inside ``file.``, the whole word
    ``most`` and the space after it give up the room so ``file.`` stays
    whole when that shorter text still fits. When that cut lands inside
    ``test`` instead, finishing the word without dropping another word is
    over the budget, and ``file.`` still does not fit. The same word
    ``most`` and the space after it give up the room so ``test`` stays
    whole. ``file.`` stays out. The cut ends on a word boundary. Tool
    names, the call phrase, the start line, and the goal stay. A split
    word is not written back to fill the leftover token. When that cut
    lands inside ``relevant`` instead, finishing the word without
    dropping another word is over the budget. The same word ``most`` and
    the space after it give up the room so ``relevant`` stays whole when
    that shorter text still fits. ``test`` and ``file.`` stay out. The
    cut ends on a word boundary. Tool names, ``search``,
    ``(symbols, callers)``, the call phrase, the start line, and the goal
    stay. A split word is not written back to fill the leftover token.
    When that cut lands inside ``most`` instead, finishing the word
    without dropping another word is over the budget. The partial word
    is dropped. The line ends on ``the``. ``relevant``, ``test``, and
    ``file.`` stay out. The cut ends on a word boundary. Tool names,
    ``search``, ``(symbols, callers)``, the call phrase, the start line,
    and the goal stay. A split word is not written back to fill the
    leftover token. When that cut lands inside ``on`` instead, finishing
    the word without dropping another word is over the budget. The
    partial word is dropped. The line ends on ``run_tests``. The cut
    ends on a word boundary. Tool names, the call phrase, the start
    line, and the goal stay. ``search`` and ``(symbols, callers)`` stay
    when the cut still has them. The leading ``[truncated]`` on the
    operating line stays whole. A split word is not written back to fill
    the leftover token. When that cut lands inside ``the`` instead,
    finishing the word without dropping another word is over the budget.
    The partial word is dropped. The line ends on ``on``. ``most``,
    ``relevant``, ``test``, and ``file.`` stay out. The cut ends on a
    word boundary. Tool names, the call phrase, the start line, and the
    goal stay. ``search`` and ``(symbols, callers)`` stay when the cut
    still has them. The leading ``[truncated]`` on the operating line
    stays whole. A split word is not written back to fill the leftover
    token. A cut ends with ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not text:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    brief = _swe_brief_block(text)
    lines = _swe_operating_lines(text)
    head = _clip_swe_head(text, budget)
    if lines:
        head_lines = set(head.splitlines())
        if all(line in head_lines for line in lines) and (not brief or brief in head):
            return _retain_literal_goal(text, head, budget)
        goal = _swe_goal_sentence(text)
        packed = ""
        if goal:
            packed = _swe_pack_brief_and_operating(brief, lines, budget, goal)
            if not _goal_pack_keeps_operating(packed, goal, lines):
                packed = ""
        if not packed:
            packed = _swe_pack_brief_and_operating(brief, lines, budget)
        if packed and estimate_tokens(packed) <= budget:
            return _retain_packed_operating(text, packed, budget)
        if not packed and _literal_goal_line(text) not in head.splitlines():
            kept = _keep_goal_when_filename_does_not_fit(text, budget)
            if kept:
                return kept
    if not brief or brief in head:
        return _retain_literal_goal(text, head, budget)
    kept = _swe_keep_brief(brief, budget)
    if kept and estimate_tokens(kept) <= budget:
        return kept
    return _retain_literal_goal(text, head, budget)


def _swe_head_cost(text: str, cap: int) -> int:
    from memory.tokens import estimate_tokens

    if not text or cap <= 0:
        return 0
    if estimate_tokens(text) <= cap:
        return estimate_tokens(text)
    return estimate_tokens(_clip_swe_head(text, cap))


def _swe_split_rooms(first_text: str, latest_text: str, pair: int) -> tuple[int, int]:
    """Tokens for the task message and the latest tool result.

    The latest tool stays whole when it fits beside a head of the task.
    Spare tokens go to that tool before the older task body.
    """
    from memory.tokens import estimate_tokens

    if pair <= 0:
        return 0, 0
    first_cost = estimate_tokens(first_text)
    latest_cost = estimate_tokens(latest_text)
    if first_cost + latest_cost <= pair:
        return first_cost, latest_cost
    brief_min = _swe_head_cost(first_text, 160) if _SWE_BRIEF_MARK in first_text else _swe_head_cost(first_text, 32)
    if latest_cost + brief_min <= pair:
        return pair - latest_cost, latest_cost
    tool_min = _swe_head_cost(latest_text, 64)
    if brief_min + tool_min > pair:
        tool_min = min(tool_min, max(0, pair // 4))
        return pair - tool_min, tool_min
    spare = pair - brief_min - tool_min
    latest_room = min(latest_cost, tool_min + spare)
    return pair - latest_room, latest_room


def _shave_swe_messages(messages: list[dict], budget: int) -> list[dict]:
    """Clip the longest message until the list is inside `budget`.

    The room is the tokens this pass already assigns that message. A message
    that contains AssertionError past a head clip of that room keeps the
    assertion line inside the same room. The first message uses the protected
    clip, so an assertion past the head stays. A brief there with no
    assertion keeps the goal sentence when Decisions, files, and pending
    still fit with it. A brief with no goal sentence stays the task clip.
    A message with no brief and no assertion stays a head clip. The first
    whole ``GOAL:`` line stays in that room when it fits beside ``run_tests``.
    ``run_tests`` stays when that head already contains it. A cut ends with
    ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    guard = 0
    while messages and _swe_message_tokens(messages) > budget and guard < 6:
        guard += 1
        index = max(
            range(len(messages)),
            key=lambda i: estimate_tokens(str(messages[i].get("content") or "")),
        )
        text = str(messages[index].get("content") or "")
        current = estimate_tokens(text)
        room = max(0, current - (_swe_message_tokens(messages) - budget))
        if _SWE_BRIEF_MARK in text and index == 0:
            updated = _clip_swe_protected(text, room)
        elif "AssertionError" in text and "AssertionError" not in _clip_swe_head(text, room):
            updated = _clip_swe_minimum_tool(text, room)
        elif _SWE_BRIEF_MARK in text:
            updated = _clip_swe_task(text, room)
        else:
            updated = _retain_literal_goal(text, _clip_swe_head(text, room), room)
        if updated == text:
            if room <= 0 and text and _SWE_BRIEF_MARK not in text:
                messages[index]["content"] = ""
                continue
            break
        messages[index]["content"] = updated
    return messages


def _clip_swe_protected(text: str, budget: int) -> str:
    """Fit one protected middle message inside ``budget`` tokens.

    AssertionError past the head stays inside that budget. When that clip
    cannot keep the prefix through the assertion, the goal sentence stays
    with the assertion when both fit. A brief with no assertion uses the
    task clip. When that clip drops the goal sentence, Decisions, files,
    and pending stay with the goal when that shorter clip fits. A brief
    with no goal sentence stays the task clip. A head with no brief keeps
    a whole ``GOAL:`` line inside the same budget, and ``run_tests`` stays
    when that head already contains it. A cut ends with ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not text:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    if "AssertionError" in text and "AssertionError" not in _clip_swe_head(text, budget):
        return _clip_swe_minimum_tool(text, budget)
    if _SWE_BRIEF_MARK in text:
        task = _clip_swe_task(text, budget)
        goal = _swe_goal_sentence(text)
        if goal and goal not in task.splitlines():
            status = _swe_status_lines(text)
            body = "\n".join(row for row in (*status, goal) if row)
            marked = body if body.rstrip().endswith(_SWE_CUT) else body + "\n" + _SWE_CUT
            kept = marked.splitlines()
            if (
                estimate_tokens(marked) <= budget
                and goal in kept
                and all(line in kept for line in status)
            ):
                return marked
        return task
    return _retain_literal_goal(text, _clip_swe_head(text, budget), budget)


def _swe_release_oversized_protected(work: list[dict], latest_at: int, limit: int) -> list[int]:
    """Cut or drop protected middles that are past ``limit``.

    The task and the latest tool keep the rooms ``_swe_split_rooms`` gives
    them from this limit, after middles that already fit. Spare tokens are a
    cut of the oversized text. No spare drops it. A cut ends with
    ``[truncated]``. The returned indexes were cleared.
    """
    from memory.tokens import estimate_tokens

    if limit <= 0 or not work:
        return []
    oversized: list[int] = []
    for index, item in enumerate(work):
        if index == 0 or index == latest_at:
            continue
        text = str(item.get("content") or "")
        if _SWE_BRIEF_MARK in text and estimate_tokens(text) > limit:
            oversized.append(index)
    if not oversized:
        return []
    skip = set(oversized)
    fixed = 0
    for index, item in enumerate(work):
        if index == 0 or index == latest_at or index in skip:
            continue
        fixed += estimate_tokens(str(item.get("content") or ""))
    pair = max(0, limit - fixed)
    first = str(work[0].get("content") or "")
    latest = str(work[latest_at].get("content") or "") if latest_at > 0 else ""
    first_room, latest_room = _swe_split_rooms(first, latest, pair)
    spare = max(0, pair - first_room - latest_room)
    dropped: list[int] = []
    for index in oversized:
        text = str(work[index].get("content") or "")
        clipped = _clip_swe_protected(text, spare)
        if spare <= 0 or not clipped or estimate_tokens(clipped) > spare:
            work[index]["content"] = ""
            dropped.append(index)
            continue
        work[index]["content"] = clipped
        spare -= estimate_tokens(clipped)
    return dropped


def _pack_swe_kept(messages: list[dict], limit: int) -> list[dict]:
    """Fit the messages that were not dropped. Older bodies shrink before the latest tool.

    The first message uses the protected clip when it carries the brief, so a
    room that already fits the task clip still keeps the goal. A first message
    with no brief stays the task clip. The latest tool keeps an AssertionError
    line when a head clip of its room would drop that line. The room is the
    head clip's budget. A result with no assertion, and a head that already
    contains one, stay a head clip. A failed apply_patch keeps its whole error
    when that line fits in the same room and the head dropped it. The leading
    whole context lines that are not numbered filler stay in order with the
    header when they fit. The last real indented line stays when it fits.
    An indented line with a later unindented real line stays when it fits.
    A trailing run of indented lines stays whole, in order, when that whole
    run fits. When a trailing line does not fit with the stable lines, that
    line stays out whole and a later indented line that fits stays with the
    stable lines and the header. A run of lines that each fit with the stable
    lines, but not together, keeps the longest leading prefix that fits, and
    the next line stays out whole. One of those lines stays without the
    header when that line fits with the error and the cut marker. A line that
    does not fit stays out whole. When that
    bundle does not fit, the header stays with the error if they fit. A line
    stays without the header when the
    header does not fit and the line, the error, and the cut marker do. A
    longer error stays the head clip. A protected message past ``limit`` is cut
    into the spare the task and the latest tool leave, or dropped when that
    spare is zero. A cut ends with ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    if _swe_message_tokens(messages) <= limit:
        return messages
    work = [dict(item) for item in messages]
    latest_at = -1
    for index, item in enumerate(work):
        if _swe_is_tool_result(item):
            latest_at = index
    for index in range(len(work)):
        if _swe_message_tokens(work) <= limit:
            return work
        if index == 0 or index == latest_at:
            continue
        if _SWE_BRIEF_MARK in str(work[index].get("content") or ""):
            continue
        work[index]["content"] = _SWE_CUT
    if _swe_message_tokens(work) <= limit:
        return work
    dropped = _swe_release_oversized_protected(work, latest_at, limit)

    def without_dropped(rows: list[dict]) -> list[dict]:
        if not dropped:
            return rows
        skip = set(dropped)
        return [item for index, item in enumerate(rows) if index not in skip]

    if _swe_message_tokens(work) <= limit:
        return without_dropped(work)
    first = str(work[0].get("content") or "")
    task_clip = _clip_swe_protected if _SWE_BRIEF_MARK in first else _clip_swe_task
    if latest_at <= 0:
        others = _swe_message_tokens(work) - estimate_tokens(first)
        work[0]["content"] = task_clip(first, max(0, limit - others))
        return without_dropped(work)
    latest = str(work[latest_at].get("content") or "")
    others = _swe_message_tokens(work) - estimate_tokens(first) - estimate_tokens(latest)
    first_room, latest_room = _swe_split_rooms(first, latest, max(0, limit - others))
    work[0]["content"] = task_clip(first, first_room)
    work[latest_at]["content"] = _clip_swe_minimum_tool(latest, latest_room)
    return without_dropped(work)


def _shrink_swe_history(messages: list[dict], budget: int) -> list[dict]:
    """Drop older tool results, then clip what is left.

    The first brief and the latest tool stay. A later brief past the pack
    limit is cut or dropped inside the pack.
    """
    from memory.tokens import estimate_tokens

    tool_at = [index for index, item in enumerate(messages) if _swe_is_tool_result(item)]
    latest_i = tool_at[-1] if tool_at else -1

    def protected(index: int) -> bool:
        if index == 0 or index == latest_i:
            return True
        return _SWE_BRIEF_MARK in str(messages[index].get("content") or "")

    drop: set[int] = set()

    def cost(dropped: set[int]) -> int:
        kept = [messages[index] for index in range(len(messages)) if index not in dropped]
        extra = estimate_tokens(_SWE_CUT) if dropped else 0
        return _swe_message_tokens(kept) + extra

    for index in tool_at[:-1]:
        if cost(drop) <= budget:
            break
        if protected(index):
            continue
        drop.add(index)
    for index in range(len(messages)):
        if cost(drop) <= budget:
            break
        if index in drop or protected(index):
            continue
        drop.add(index)

    work = [dict(messages[index]) for index in range(len(messages)) if index not in drop]
    note = bool(drop)
    limit = budget - (estimate_tokens(_SWE_CUT) if note else 0)
    work = _pack_swe_kept(work, max(0, limit))
    if note and not any(_SWE_CUT in str(item.get("content") or "") for item in work):
        work.insert(1 if work else 0, {"role": "user", "content": _SWE_CUT})
    return _shave_swe_messages(work, max(0, budget))


def _swe_brief_block(text: str) -> str:
    """The canonical brief already in a SWE user message, without the task body after it."""
    start = (text or "").find(_SWE_BRIEF_MARK)
    if start < 0:
        return ""
    end = text.find("\n\n", start)
    block = text[start:] if end < 0 else text[start:end]
    return block.strip()


def swe_history_compact(first_content: str, task_line: str, plan_text: str, changed: str) -> str:
    """Replacement for the first SWE message after 20 steps.

    The visible task line is the user's goal. A canonical brief that lived only
    in the old first message is copied in front of that line.
    """
    compact = (
        "Earlier steps compacted. TASK (unchanged, keep working on it):\n"
        + (task_line or "")[:6000]
        + "\n\nPlan="
        + (plan_text or "")
        + " Changed="
        + (changed or "")
    )
    brief = _swe_brief_block(first_content)
    if brief and brief not in compact:
        compact = brief + "\n\n" + compact
    return compact


_SWE_STATUS_HEADINGS = ("Decisions:", "Files modified:", "Pending:")


def _swe_status_lines(text: str) -> list[str]:
    """Decisions, files, and pending from the brief, headings and bullets."""
    brief = _swe_brief_block(text)
    if not brief:
        return []
    rows: list[str] = []
    keep = False
    for line in brief.splitlines():
        if line in _SWE_STATUS_HEADINGS:
            keep = True
            rows.append(line)
            continue
        if line.endswith(":") and not line.startswith("-"):
            keep = False
            continue
        if keep and line.startswith("- "):
            rows.append(line)
    return rows


def _swe_goal_assertion_clip(text: str, assertion: str, budget: int, goal: str) -> str:
    """Goal sentence and assertion line. Status lines stay when they fit.

    The banner lines and the operating paragraph are not in this clip.
    An empty string means the goal and the assertion do not both fit.
    """
    from memory.tokens import estimate_tokens

    if not goal or not assertion or budget <= 0:
        return ""
    suffix = "\n" + _SWE_CUT

    def finish(rows: list[str]) -> str:
        body = "\n".join(row for row in rows if row)
        marked = body if body.rstrip().endswith(_SWE_CUT) else body + suffix
        if estimate_tokens(marked) > budget:
            return ""
        if goal not in marked.splitlines() or "AssertionError" not in marked:
            return ""
        return marked

    status = _swe_status_lines(text)
    if status:
        kept = finish([*status, goal, assertion])
        if kept:
            return kept
    return finish([goal, assertion])


_SOURCE_SUFFIXES = (
    ".py",
    ".pyi",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".rs",
    ".go",
    ".java",
    ".kt",
    ".cs",
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".hpp",
    ".rb",
    ".php",
    ".swift",
)


def _source_name_before(text: str, start: int) -> str:
    """The nearest source filename before ``start``, or empty.

    A suffix that continues inside a longer token is skipped, so ``.js``
    inside ``.json`` and ``.py`` inside ``.pyi`` do not become the name.
    A directory separator ends the name, so a prefix on this same text stays out.
    """
    before = text[:start]
    best_end = -1
    best = ""
    for suffix in _SOURCE_SUFFIXES:
        at = before.rfind(suffix)
        while at >= 0:
            end = at + len(suffix)
            if end >= len(before) or not (before[end].isalnum() or before[end] == "_"):
                left = at
                while left > 0 and before[left - 1] not in ' \t"\'\\/':
                    left -= 1
                name = before[left:end]
                if name.endswith(suffix) and len(name) > len(suffix) and end > best_end:
                    best_end = end
                    best = name
                break
            at = before.rfind(suffix, 0, at)
    return best


def _source_path_on_line(line: str) -> str:
    """The rightmost source path on one line, including a directory prefix.

    A suffix that continues inside a longer token is skipped, so ``.js``
    inside ``.json`` and ``.py`` inside ``.pyi`` do not become the path.
    The stem is not cut. ``/`` stays in the path.
    """
    best_end = -1
    best = ""
    for suffix in _SOURCE_SUFFIXES:
        at = line.rfind(suffix)
        while at >= 0:
            end = at + len(suffix)
            if end >= len(line) or not (line[end].isalnum() or line[end] == "_"):
                left = end
                while left > 0 and (line[left - 1].isalnum() or line[left - 1] in "._/-\\"):
                    left -= 1
                name = line[left:end]
                if name.endswith(suffix) and len(name) > len(suffix) and end > best_end:
                    best_end = end
                    best = name
                break
            at = line.rfind(suffix, 0, at)
    return best


def _same_source_file(name: str, path: str) -> bool:
    """True when ``name`` is ``path`` or the basename of that path."""
    if not name or not path:
        return False
    if name == path:
        return True
    return path.replace("\\", "/").endswith("/" + name)


def _named_assertion_clip(name: str, chunk: str, budget: int, header: str) -> str:
    """``name`` plus the assertion chunk when that pair fits in ``budget``."""
    from memory.tokens import estimate_tokens

    if not name or not chunk.startswith("AssertionError") or budget <= 0:
        return ""
    suffix = "\n" + _SWE_CUT
    options = []
    if header:
        options.append("\n".join((header, name, chunk)) + suffix)
    options.append("\n".join((name, chunk)) + suffix)
    for candidate in options:
        rows = candidate.splitlines()
        if (
            estimate_tokens(candidate) <= budget
            and name in rows
            and chunk in rows
            and candidate.count(_SWE_CUT) == 1
        ):
            return candidate
    return ""


def _assertion_clip_source(clip: str) -> str:
    """The source line in a filename clip, or empty."""
    for line in clip.splitlines():
        if line == _SWE_CUT or line.startswith(_SWE_TOOL_MARK) or line.startswith("AssertionError"):
            continue
        return line
    return ""


def _assertion_chunk(line: str, start: int) -> str:
    """Assertion text through the message, stopping at a newline."""
    rest = line[start:]
    stop = len(rest)
    nl = rest.find("\n")
    if nl >= 0:
        stop = nl
    escaped = rest.find("\\n")
    if escaped >= 0:
        stop = min(stop, escaped)
    return rest[:stop].rstrip()


def _clip_assertion_with_filename(text: str, budget: int) -> str:
    """A source path with the assertion when that pair fits in ``budget``.

    The same-line name is the nearest source filename on the assertion line.
    A directory separator still ends that name. A source path on the
    preceding line is kept when the assertion line has no source filename,
    or when that same-line name is a different file and both pairs fit.
    The same file keeps the same-line name. Two filenames are not kept
    together. The budget is not raised. A cut ends with ``[truncated]``.
    Empty when no pair fits.
    """
    if budget <= 0 or "AssertionError" not in (text or ""):
        return ""
    lines = text.splitlines() or [text]
    index = next((i for i, line in enumerate(lines) if "AssertionError" in line), -1)
    if index < 0:
        return ""
    line = lines[index]
    start = line.find("AssertionError")
    if start < 0:
        return ""
    chunk = _assertion_chunk(line, start)
    if not chunk.startswith("AssertionError"):
        return ""
    name = _source_name_before(line, start)
    preceding = _source_path_on_line(lines[index - 1]) if index else ""
    header = lines[0] if index > 0 and lines[0].startswith(_SWE_TOOL_MARK) else ""
    same_clip = _named_assertion_clip(name, chunk, budget, header)
    prev_clip = _named_assertion_clip(preceding, chunk, budget, header)
    if same_clip and prev_clip and not _same_source_file(name, preceding):
        return prev_clip
    if same_clip:
        return same_clip
    return prev_clip


_NUMBERED_FILLER_LINE = re.compile(r"line \d+ = \d+")


def _failed_apply_patch_context(text: str) -> str:
    """The context string on a failed apply_patch result, or empty."""
    mark = _SWE_TOOL_MARK + "apply_patch:"
    at = (text or "").find(mark)
    if at < 0:
        return ""
    rest = text[at + len(mark) :]
    if rest.startswith("\n"):
        rest = rest[1:]
    line, _, _ = rest.partition("\n")
    if not line.startswith("{"):
        return ""
    try:
        payload = json.loads(line)
    except (json.JSONDecodeError, ValueError, TypeError):
        return ""
    if not isinstance(payload, dict) or payload.get("ok") is not False:
        return ""
    context = payload.get("context")
    if not isinstance(context, str) or not context:
        return ""
    return context


def _split_apply_patch_context_lines(text: str) -> tuple[list[str], list[str]]:
    """Stable mismatch lines, and a trailing indented run the prefix ended.

    Numbered filler such as ``line 0 = 0`` is not a line. The prefix keeps
    a short indented line when it is the last real line, or when a later
    real line is not indented. The second list is that trailing indented
    run, in order. The lines are not shortened. When the first real line is
    indented, that one line is the prefix and the second list is empty. A
    cut marker is not a line. The clip keeps the trailing run when the whole
    run fits. A trailing line that does not fit stays out whole, and a later
    indented line that fits stays. A run of lines that each fit, but not
    together, keeps the longest leading prefix that fits, and the next line
    stays out whole.
    """
    context = _failed_apply_patch_context(text)
    if not context:
        return [], []
    real: list[str] = []
    for row in context.splitlines():
        if not row.strip() or _SWE_CUT in row:
            continue
        if _NUMBERED_FILLER_LINE.fullmatch(row.strip()):
            continue
        real.append(row)
    kept: list[str] = []
    last = len(real) - 1
    for index, row in enumerate(real):
        if row[:1].isspace():
            if not kept:
                return [row], []
            later_plain = any(not later[:1].isspace() for later in real[index + 1 :])
            if index == last or later_plain:
                kept.append(row)
                continue
            return kept, real[index:]
        kept.append(row)
    return kept, []


def _apply_patch_context_lines(text: str) -> list[str]:
    """Leading whole mismatch lines in a failed apply_patch context.

    Numbered filler such as ``line 0 = 0`` is not a line. The run is the
    opening context lines in their original order. A short indented line
    stays in that run when it is the last real line, or when a later real
    line is not indented. A trailing run of indented lines is omitted here.
    The clip keeps that whole run when it fits. A trailing line that does not
    fit stays out whole, and a later indented line that fits stays. A run of
    lines that each fit, but not together, keeps the longest leading prefix
    that fits, and the next line stays out whole. When the first real
    line is indented, that one line is the run. A cut marker is not a line.
    Lines are not shortened.
    """
    kept, _trailing = _split_apply_patch_context_lines(text)
    return kept


def _apply_patch_context_line(text: str) -> str:
    """The first whole mismatched line in a failed apply_patch context, or empty.

    The tool line is ``Tool result for apply_patch:`` and the next line is
    canonical JSON. ``ok`` false and a string ``context`` are required. The
    line is the first context line that is not numbered filler such as
    ``line 0 = 0``. A cut marker is not that line. The line is not shortened.
    """
    lines = _apply_patch_context_lines(text)
    return lines[0] if lines else ""


def _apply_patch_error_reason(text: str) -> str:
    """The error on a failed apply_patch result, or empty.

    The tool line is ``Tool result for apply_patch:`` and the next line is
    canonical JSON. Only ``ok`` false with one whole error line is a reason.
    A newline, a cut marker, or surrounding space is not that line.
    """
    mark = _SWE_TOOL_MARK + "apply_patch:"
    at = (text or "").find(mark)
    if at < 0:
        return ""
    rest = text[at + len(mark) :]
    if rest.startswith("\n"):
        rest = rest[1:]
    line, _, _ = rest.partition("\n")
    if not line.startswith("{"):
        return ""
    try:
        payload = json.loads(line)
    except (json.JSONDecodeError, ValueError, TypeError):
        return ""
    if not isinstance(payload, dict) or payload.get("ok") is not False:
        return ""
    error = payload.get("error")
    if not isinstance(error, str) or not error or error != error.strip():
        return ""
    if "\n" in error or "\r" in error or _SWE_CUT in error:
        return ""
    return error


def _clip_apply_patch_failure(text: str, budget: int, head: str) -> str:
    """The whole apply_patch error when the head dropped it and it fits.

    The tool header stays when the kept lines fit with it. The leading
    whole context lines that are not numbered filler stay in their original
    order when they fit with the header, the error, and the cut marker. The
    last real indented line stays when it fits. An indented line with a later
    unindented real line stays when it fits. A trailing run of indented lines
    stays whole, in order, when that whole run fits. A later unindented line
    is not required. When a trailing line does not fit with the stable lines,
    that line stays out whole and a later indented line that fits stays with
    those lines and the header. A run of lines that each fit with the stable
    lines, but not together, keeps the longest leading prefix that fits, and
    the next line stays out whole. One of those lines stays without the
    header when that line fits with the error and the cut marker. A line that
    does not fit stays out whole, and a later line in the run can still stay.
    When that bundle does not
    fit, the header and the error stay if they fit. A line stays without
    the header when the header does not fit and the line, the error, and
    the cut marker do. ``line 0 = 0`` is not a line. The error and those
    lines are not cut, so a partial word is not kept. Empty when the error
    does not fit, the head already has it, or the result is not a failed
    apply_patch. The budget is not raised.
    """
    from memory.tokens import estimate_tokens

    if budget <= 0 or not text:
        return ""
    reason = _apply_patch_error_reason(text)
    if not reason or reason in head:
        return ""
    suffix = "\n" + _SWE_CUT
    header = ""
    for line in text.splitlines():
        if line.startswith(_SWE_TOOL_MARK + "apply_patch:"):
            header = line
            break
    stable, trailing = _split_apply_patch_context_lines(text)
    stable = [row for row in stable if row and _SWE_CUT not in row]
    trailing = [row for row in trailing if row and _SWE_CUT not in row]
    allowed = {reason, header, _SWE_CUT, *stable, *trailing}

    def joined(chosen: list[str], with_header: bool) -> str:
        parts: list[str] = []
        if with_header and header:
            parts.append(header)
        parts.extend(chosen)
        parts.append(reason)
        return "\n".join(parts) + suffix

    def fits(candidate: str) -> bool:
        rows = candidate.splitlines()
        return (
            estimate_tokens(candidate) <= budget
            and reason in rows
            and candidate.count(_SWE_CUT) == 1
            and candidate.rstrip().endswith(_SWE_CUT)
            and all(row in allowed for row in rows)
        )

    def pack(rows: list[str], with_header: bool) -> list[str]:
        chosen: list[str] = []
        for row in rows:
            trial = [*chosen, row]
            if fits(joined(trial, with_header)):
                chosen = trial
        return chosen

    def leading(rows: list[str], with_header: bool) -> list[str]:
        chosen: list[str] = []
        for row in rows:
            trial = [*chosen, row]
            if not fits(joined(trial, with_header)):
                break
            chosen = trial
        return chosen

    if header and trailing:
        whole = [*stable, *trailing]
        if whole and fits(joined(whole, True)):
            return joined(whole, True)
        if stable and fits(joined(stable, True)):
            if any(not fits(joined([*stable, row], True)) for row in trailing):
                chosen = pack([*stable, *trailing], True)
                if chosen:
                    return joined(chosen, True)
            else:
                chosen = leading([*stable, *trailing], True)
                if len(chosen) > len(stable):
                    return joined(chosen, True)
    if header and stable:
        chosen = pack(stable, True)
        if chosen:
            return joined(chosen, True)
    if header:
        header_only = joined([], True)
        if fits(header_only):
            return header_only
    if stable or trailing:
        chosen = pack([*stable, *trailing], False)
        if chosen:
            return joined(chosen, False)
    bare = joined([], False)
    if fits(bare):
        return bare
    return ""


def _clip_swe_minimum_tool(text: str, budget: int) -> str:
    """Fit one tool result inside ``budget`` tokens.

    A failed apply_patch keeps its whole error when that line fits with the
    cut marker and the head clip dropped the error. The leading whole context
    lines that are not numbered filler stay in order with the header when
    they fit. The last real indented line stays when it fits. An indented
    line with a later unindented real line stays when it fits. A trailing
    run of indented lines stays whole, in order, when that whole run fits.
    When a trailing line does not fit with the stable lines, that line stays
    out whole and a later indented line that fits stays with those lines and
    the header. A run of lines that each fit with the stable lines, but not
    together, keeps the longest leading prefix that fits, and the next line
    stays out whole. One of those lines stays without the header when
    that line fits with the error and the cut marker. A line that does not
    fit stays out whole, and a later line in the run can still stay. When
    that bundle does not fit, the header stays with the
    error if they fit. A line stays without the header when the header does
    not fit and the line, the error, and the cut marker do. A longer error
    stays the head clip.
    Any other result with no AssertionError keeps the head clip.
    A head that already contains AssertionError stays that head clip. A result
    that has one past the head keeps that assertion line inside ``budget``
    tokens. The unittest banner
    in front of it is what gives up the room. When the assertion line itself
    is longer than the budget, the nearest source filename earlier on that
    line stays with the assertion text when that pair fits. A source path on
    the preceding line stays when that pair fits and the same-line name is
    absent or a different file. The budget is not raised. When that prefix
    cannot reach the assertion and drops the goal
    sentence, the goal and the assertion stay when both fit, and Decisions,
    files, and pending stay when they still fit. A cut ends with ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    head = _clip_swe_head(text, budget)
    if "AssertionError" not in text or "AssertionError" in head:
        if "AssertionError" not in text:
            failed = _clip_apply_patch_failure(text, budget, head)
            if failed:
                return failed
        return head
    lines = text.splitlines()
    index = next((i for i, line in enumerate(lines) if "AssertionError" in line), -1)
    if index < 0:
        return head
    assertion = lines[index]
    suffix = "\n" + _SWE_CUT
    if estimate_tokens(assertion + suffix) > budget:
        tail = assertion[assertion.find("AssertionError") :]
        if estimate_tokens(tail + suffix) > budget:
            named = _clip_assertion_with_filename(text, budget)
            if named:
                return named
            return _clip_swe_head(tail, budget)
        assertion = tail

    def packed(prefix_count: int) -> str:
        body = "\n".join([*lines[:prefix_count], assertion])
        cut = prefix_count < index or index < len(lines) - 1 or assertion != lines[index]
        return body + suffix if cut else body

    lo, hi = 0, index
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(packed(mid)) <= budget:
            lo = mid
        else:
            hi = mid - 1
    chosen = packed(lo)
    goal = _swe_goal_sentence(text)
    if goal and goal not in chosen.splitlines():
        rescued = _swe_goal_assertion_clip(text, assertion, budget, goal)
        if rescued:
            return rescued
    named = _clip_assertion_with_filename(text, budget)
    if named:
        source = _assertion_clip_source(named)
        if source and source not in chosen:
            return named
    return chosen


def _minimum_swe_history(messages: list[dict]) -> list[dict]:
    """Keep the brief and the latest tool when the window is already full.

    A task with no brief stays inside 160 tokens. That room is not raised.
    The goal-keeping clip puts a whole ``GOAL:`` line back when the filler
    head dropped it, and ``run_tests`` stays when that head already
    contains it. A brief keeps the token count of the brief through the
    blank line. That count is the room, and it is not raised. The protected
    clip uses it when the goal sentence fits there, so Decisions, files,
    and pending stay with the goal when they fit. An assertion in that
    task stays when it fits with the goal. The tool clip is 21 tokens. A
    result that contains AssertionError keeps that assertion line. A source
    filename on that same line stays with the assertion when the pair fits in
    those 21 tokens. A source path on the preceding line stays when that pair
    fits and the same-line name is absent or a different file. A result with
    none stays a head clip. A failed apply_patch keeps its whole error when
    that line fits in those 21 tokens and the head dropped it. The leading
    whole context lines that are not numbered filler stay in those 21 tokens
    when they fit. The last real indented line stays when it fits. An
    indented line with a later unindented real line stays when it fits. A
    trailing run of indented lines stays whole, in order, when that whole run
    fits. When a trailing line does not fit with the stable lines, that line
    stays out whole and a later indented line that fits stays with those
    lines and the header. A run of lines that each fit with the stable lines,
    but not together, keeps the longest leading prefix that fits, and the next
    line stays out whole. One of those lines stays without the header
    when that line fits with the error and the cut marker. A line that does
    not fit stays out whole, and a later line that fits can stay. The header
    stays out when it does not fit. A longer error
    stays the head clip. A cut ends with
    ``[truncated]``.
    """
    from memory.tokens import estimate_tokens

    first = str(messages[0].get("content") or "")
    start = first.find(_SWE_BRIEF_MARK)
    if start < 0:
        head = _retain_literal_goal(first, _clip_swe_head(first, 160), 160)
    else:
        end = first.find("\n\n", start)
        block = first if end < 0 else first[:end]
        brief_clip = block if block == first or block.endswith(_SWE_CUT) else block + "\n" + _SWE_CUT
        room = estimate_tokens(brief_clip)
        protected = _clip_swe_protected(first, room)
        goal = _swe_goal_sentence(first)
        if goal and goal in protected.splitlines() and estimate_tokens(protected) <= room:
            head = protected
        else:
            head = brief_clip
    out = [{"role": str(messages[0].get("role") or "user"), "content": head}]
    tool_at = [index for index, item in enumerate(messages) if _swe_is_tool_result(item)]
    if tool_at:
        latest = str(messages[tool_at[-1]].get("content") or "")
        out.append({"role": "user", "content": _clip_swe_minimum_tool(latest, 21)})
    return out


def fit_swe_messages(
    messages: list[dict] | None,
    *,
    provider: str = "",
    system: str = "",
    inference_plan: dict | None = None,
) -> list[dict]:
    """Fit SWE loop history to a reliable local or NPU window.

    Reply headroom is ``context_tokens // 4``. The system prompt is counted
    so the call, not only the history, stays inside that window. Older tool
    results are dropped first. The latest tool result is kept, and clipped
    when it still does not fit. That clip keeps an AssertionError line when
    a head clip would drop it, inside the same token budget. A source
    filename on that same line stays with the assertion when the pair fits.
    A source path on the preceding line stays when that pair fits and the
    same-line name is absent or a different file.
    A result with no AssertionError, and a head that already contains one,
    stay a head clip. A failed apply_patch keeps its whole error when that
    line fits in the same room and the head dropped it. The leading whole
    context lines that are not numbered filler stay in order when they fit.
    The last real indented line stays when it fits. An indented line with a
    later unindented real line stays when it fits. A trailing run of indented
    lines stays whole, in order, when that whole run fits. When a trailing
    line does not fit with the stable lines, that line stays out whole and a
    later indented line that fits stays with those lines and the header. A
    run of lines that each fit with the stable lines, but not together, keeps
    the longest leading prefix that fits, and the next line stays out whole.
    One of those lines stays without the header when that line fits
    with the error and the cut marker. A line that does not fit stays out
    whole.
    The header stays when those lines fit with it, and a line stays without
    the header when the header does not fit and that line fits with the error.
    A longer error stays the head clip. Older tool results that were dropped
    are not clipped this way.
    A protected message past the pack limit is cut into the spare the task
    and the latest tool leave, or dropped when that spare is zero, so it
    cannot empty them. A cut ends with ``[truncated]``.
    When the budget is already zero or less, a task with no brief stays
    inside 160 tokens. That room is not raised. The goal-keeping clip puts
    a whole ``GOAL:`` line back when the filler head dropped it, and
    ``run_tests`` stays when that head already contains it. The tool clip
    is 21 tokens. A brief keeps the token count of the brief through the
    blank line. That count is the room and it is not raised. The protected
    clip uses that room, so the goal stays when it fits, and an assertion
    stays when it fits with the goal. The tool clip keeps an AssertionError
    line when a head clip would drop it. A source filename on that same line
    stays with the assertion when the pair fits in those 21 tokens. A source
    path on the preceding line stays when that pair fits and the same-line
    name is absent or a different file. A failed apply_patch keeps its whole
    error when that line fits in those 21 tokens and the head dropped it.
    The leading whole context lines that are not numbered filler stay in
    those 21 tokens when they fit. The last real indented line stays when it
    fits. An indented line with a later unindented real line stays when it
    fits. A trailing run of indented lines stays whole, in order, when that
    whole run fits. When a trailing line does not fit with the stable lines,
    that line stays out whole and a later indented line that fits stays with
    those lines and the header. A run of lines that each fit with the stable
    lines, but not together, keeps the longest leading prefix that fits, and
    the next line stays out whole. One of those lines stays without
    the header when that line fits with the error and the cut marker. A line
    that does not fit stays out whole, and a later line that fits can stay.
    The header stays out when it does not fit. A longer error stays the head
    clip. A cut ends with ``[truncated]``.

    A cloud provider, a missing plan, or an unreliable plan is returned
    unchanged. The plan is ``inference_plan`` when the caller passes one.
    Otherwise this calls ``inference_budget(allow_probe=False)`` and does not
    probe hardware or load a model. A clipped history is not a verification.
    """
    if (provider or "").strip().lower() not in _SWE_FIT_PROVIDERS:
        return messages if messages is not None else []
    if not messages:
        return messages if messages is not None else []
    from memory.task_brief import local_context_tokens
    from memory.tokens import estimate_tokens

    window = local_context_tokens(inference_plan)
    if window <= 0:
        return messages
    budget = window - (window // 4) - estimate_tokens(system or "")
    if budget >= _swe_message_tokens(messages):
        return messages
    if budget <= 0:
        # The system prompt and the reply already use the window. Tool dumps
        # still leave. A brief keeps its own token count, and the protected
        # clip holds the goal inside that count. The 21-token tool clip keeps
        # an AssertionError line when there is one, and a failed apply_patch
        # error when that whole line fits. Leading context lines stay when
        # they fit, without the header when the header does not fit.
        return _minimum_swe_history(messages)
    return _shrink_swe_history(list(messages), budget)


def _join_or_open_swe_task(root: str, goal: str):
    """Use the chat's open coding task. Open one only when this run does not have one."""
    from agents.execution_policy import get_run_mode
    from coding_v2.orchestrator import bind_task, current_task, start_turn
    from coding_v2.policy import permission_policy_for_mode

    existing = current_task()
    if existing is not None:
        return existing, None
    policy = permission_policy_for_mode(get_run_mode())
    task = start_turn(str(goal or ""), str(root), policy=policy)
    return task, bind_task(task)


def _swe_task_fields(task) -> dict:
    from config import coding_engine_v2_enabled

    if not coding_engine_v2_enabled():
        return {}
    from coding_v2.orchestrator import current_task

    bound = task or current_task()
    if bound is None:
        return {}
    try:
        bound.refresh()
        outcome = str(bound.view.outcome or "unverified")
        events = bound.store.events(bound.id)
    except Exception:
        return {"task_id": bound.id, "outcome": "unverified", "events": []}
    return {"task_id": bound.id, "outcome": outcome, "events": events}


def run_swe_loop(
    goal: str,
    workspace_root: str,
    on_step: Optional[Callable] = None,
    api_key: Optional[str] = None,
    provider: str = "openai",
    *,
    apply_writes: bool = False,
    project_context: str = "",
    max_steps: int = _MAX_STEPS,
    control_run_id: Optional[str] = None,
    active_file: Optional[dict] = None,
) -> tuple[str, dict[str, Any]]:
    if api_key is None:
        from config import get_llm_api_key

        api_key = get_llm_api_key()
    if (provider or "").strip().lower() == "npu" and not api_key:
        api_key = "npu"

    editor_model = ""
    architect = False
    goal = (goal or "").strip()
    try:
        from agents.execution_policy import mode_label
        from tools.remaining import take_editor_pass

        architect = mode_label() == "architect"
        if mode_label() == "agent":
            passed = take_editor_pass(workspace_root)
            if passed:
                editor_model = passed.get("model") or ""
                goal = (passed.get("text") or "")[:4000] + "\n\nEditor pass:\n" + goal
    except Exception:
        pass
    if not goal:
        return "No task provided.", {}
    from tools.coding_harness import lookup_goal, report_only_goal
    from tools.skills import display_goal

    # "Run the tests and tell me which fail and why" reads and runs; it never patches (QA-18).
    report_only = (not architect) and report_only_goal(goal)
    # QA-54: "where is X defined" is a read-and-answer search, not an edit task.
    lookup = (not architect) and (not report_only) and lookup_goal(goal)
    report_only = report_only or lookup
    no_writes = architect or report_only

    ws = OverlayWorkspace(workspace_root)
    baseline_cache: dict[str, Any] = {}
    try:
        from tools.coding_harness import seed_open_buffer

        seed_open_buffer(ws, active_file)
    except Exception:
        pass
    run_id = new_run_id()

    def _stored(text: str, name: str) -> str:
        """Put a long chunk in the artifact store and leave a short id in the prompt.

        QA-56: the store's 900-char default spilled almost every tool result and even the task itself,
        so the model spent every other turn on read_note. The task, tool results and replies now stay
        inline up to a size that fits the window; only truly large bodies become handles.
        """
        from observability.redact import redact_for_model
        from tools.artifact_store import prompt_handle

        if name == "task.txt":
            inline = 16_000
        elif name.startswith("step-") and name.endswith(".json"):
            inline = _INLINE_RESULT
        elif name.endswith("-reply.txt"):
            inline = 4_000
        else:
            inline = 900
        return prompt_handle(
            redact_for_model(str(text or ""), limit=200_000), name=name, run_id=run_id, inline_chars=inline
        )
    plan: list[dict[str, Any]] = []
    halted = _run_halt(control_run_id)
    if halted:
        return halted, _annotate(
            {"name": "swe", "input": goal[:500], "result": "cancelled"},
            completion_record(cancelled=True, summary=halted),
        )
    loc = localize(ws, goal)
    thin = len(loc.get("files") or []) <= 1
    if thin and api_key and not _run_halt(control_run_id):
        try:
            from agents.run_control import current_chat_id
            from agents.subagents import run_explore

            if on_step:
                on_step(0, "Localization was thin; running explore", "explore", "", None, False)
            exp = run_explore(
                goal,
                ws,
                api_key,
                provider,
                run_id=run_id,
                max_steps=5,
                control_run_id=control_run_id,
                chat_id=(current_chat_id() or ""),
            )
            extra = [p for p in (exp.get("files") or []) if p not in (loc.get("files") or [])]
            if extra:
                loc["files"] = list(loc.get("files") or []) + extra
            if exp.get("summary"):
                loc["explore"] = exp["summary"][:1500]
        except Exception:
            pass
    write_artifact("localize.json", json.dumps(loc, indent=2), run_id=run_id, kind="localize")
    rules = load_project_rules(workspace_root=str(ws.root))

    if on_step:
        on_step(
            0,
            "Localize → patch → test → critic",
            "plan",
            f"Likely files: {', '.join(loc.get('files') or []) or '(scan the tree)'}",
            None,
            False,
        )

    from tools.product_asks import with_decisions

    system = (
        swe_prompt_prefix()
        + "\n\nWorkspace files (bounded):\n"
        + _stored(ws.tree_summary(160), "workspace-tree.txt")
        + "\n\nCheap localization (ranked):\n"
        + _stored(
            canonical_json(
                {"files": loc.get("files"), "needles": loc.get("needles"), "explore": loc.get("explore")}
            ),
            "localize-prompt.json",
        )
    )
    if architect:
        system += (
            "\n\nARCHITECT MODE: Read the code and describe the edit. "
            "Do not apply_patch or write_file. The editor model writes only after the user runs /editor."
        )
    if lookup:
        system += (
            "\n\nSEARCH MODE: the user asked a question about the code. Use grep and read_file to find the answer, "
            "then finish. The finish summary is the answer: list each hit as path:line with a short note, "
            "and say plainly when something was not found. Do not run tests, apply_patch or write_file."
        )
    elif report_only:
        system += (
            "\n\nREPORT MODE: the user asked you to run something and explain the result. "
            "Call run_tests (or run_file for a named script), then finish. The finish summary must say how many "
            "tests ran, which failed, and why, quoting the key output lines. Do not apply_patch or write_file."
        )
    if rules:
        system += "\n\n" + _stored(rules[:8000], "project-rules.md")
    try:
        from tools.coding_scope import scope_prompt_line

        folder_line = scope_prompt_line()
        if folder_line:
            system += "\n\n" + folder_line
    except Exception:
        pass
    try:
        from tools.skills import skills_for_prompt

        skill_block = skills_for_prompt(goal, str(ws.root))
        if skill_block:
            system += "\n\n" + _stored(skill_block[:8000], "skill-block.md")
    except Exception:
        pass
    try:
        from tools.github_issues import fetch_issue, format_issue_for_prompt

        issue = fetch_issue(goal)
        if issue.get("ok"):
            system += "\n\n" + _stored(format_issue_for_prompt(issue), "github-issue.md")
            if on_step:
                on_step(0, f"Loaded GitHub issue: {issue.get('title')}", "github_issue", issue.get("url") or "", None, False)
    except Exception:
        pass
    if (project_context or "").strip():
        system += "\n\nSnapshot excerpt (may be stale; prefer tools):\n" + _stored(
            project_context, "project-snapshot.md"
        )
    system = with_decisions(system)

    likely = ", ".join((loc.get("files") or [])[:6]) or "unknown"
    last_lookup = ""
    presearch = ""
    presearch_answer = ""
    try:
        # QA-48: answer code questions from the symbol index + ripgrep before the first model turn.
        from tools.code_index import search_code

        q = display_goal(goal) if lookup else ""
        if lookup and q:
            found = search_code(ws.root, q, max_results=30)
            if found.get("ok") and found.get("results"):
                presearch = (
                    "\n\nIndexed search already ran for this question (symbol index + ripgrep, "
                    f"{found.get('secs')} s). These locations are ground truth from the real tree: answer "
                    "from them even when a premise in the question (for example 'the largest file') does not "
                    "hold; say which premise is wrong. Never name a file that is not listed here or in a tool "
                    "result. Verify with read_file only if needed, then finish:\n"
                    + str(found.get("answer") or "")[:3500]
                )
                last_lookup = canonical_json(found)[:4000]
                presearch_answer = str(found.get("answer") or "")
                if on_step:
                    on_step(0, "Indexed code search", "search", str(found.get("answer") or "")[:400], None, False)
    except Exception:
        presearch = ""
    task_state = _swe_task_brief(goal, provider)
    history: list[dict[str, str]] = [
        {
            "role": "user",
            "content": (
                ((task_state + "\n\n") if task_state else "")
                + "Coding-benchmark task (not a real production system):\n"
                + _stored(goal, "task.txt")
                + presearch
                + "\n\n"
                f"Start at these files: {likely}\n"
                + (
                    "search (or grep) and read_file to answer the question, then finish with path:line answers. "
                    "Do not edit files. First tool call now."
                    if lookup
                    else "Run the tests (run_tests) or the named script (run_file), then finish with an explanation "
                    "of the output. Do not edit files. First tool call now."
                    if report_only
                    else "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
                    "implementation, then run_tests on the most relevant test file (run_tests path=tests/test_x.py). "
                    f"You have {max_steps} model turns; patch by the halfway point. "
                    "First tool call now."
                )
            ),
        }
    ]
    last_tests: Optional[dict[str, Any]] = None
    last_syntax: Optional[dict[str, Any]] = None
    last_lsp: Optional[dict[str, Any]] = None
    last_summary = ""
    critic: Optional[dict[str, Any]] = None
    finished = False
    step_used = 0
    writes = 0
    hook_counts: dict[str, int] = {}
    readonly_streak = 0
    refusals = 0
    empty_json = 0
    stall = 0
    last_fp = ""
    queued_calls: list[dict[str, Any]] = []
    saw_source = False
    patch_block: set[str] = set()
    failed_patches: dict[str, dict[str, Any]] = {}
    failed_test_commands: dict[str, dict[str, Any]] = {}
    failed_run_files: dict[str, dict[str, Any]] = {}
    copy_reads = 0
    last_run_file: Optional[dict[str, Any]] = None
    lsp_blocked = False
    critic_retries = 0

    from agents.lifecycles.swe import SwePhase, classify_swe_write_mode, set_swe_phase

    swe_phase = SwePhase.RUNNING
    swe_write_mode = classify_swe_write_mode(
        architect=architect,
        report_only=report_only,
        apply_writes=bool(apply_writes) and not no_writes,
    )

    step = 0
    model_turns = 0
    model_budget = max(2, int(max_steps))
    if lookup:
        model_budget = min(model_budget, _LOOKUP_STEPS)
    elif report_only:
        model_budget = min(model_budget, _REPORT_STEPS)
    force_noted = False
    while model_turns < model_budget and step < model_budget * 8:
        if control_run_id:
            try:
                from agents.run_control import stop_reason

                halt = stop_reason(control_run_id)
                if halt:
                    swe_phase = set_swe_phase(swe_phase, SwePhase.CANCELLED)
                    return halt, _annotate(
                        {
                            "name": "swe",
                            "input": goal[:500],
                            "result": SwePhase.CANCELLED.value,
                            "phase": swe_phase.value,
                            "write_mode": swe_write_mode.value,
                        },
                        completion_record(
                            cancelled=True,
                            summary=halt,
                            substantive_writes=writes,
                            changed=ws.changed_paths(),
                            model_turns=model_turns,
                        ),
                    )
            except Exception:
                pass
        step += 1
        step_used = model_turns
        if queued_calls:
            call = queued_calls.pop(0)
            raw = canonical_json({"tool": call["tool"], "args": call["args"]})
        else:
            model_turns += 1
            step_used = model_turns
            turn_system = system
            if (
                not no_writes
                and not lookup
                and not report_only
                and not architect
                and writes == 0
                and saw_source
                and model_budget - model_turns < _PATCH_ONLY_LEFT
            ):
                # QA-64: with reads allowed the model read to the end of the budget and never patched.
                # The last turns are patch-only, like the critic follow-up.
                turn_system = (
                    system
                    + "\n\nFINAL TURNS: nothing is patched yet. Reply with exactly one apply_patch (or write_file) "
                    "call that fixes the root cause in the source you already read. Any other tool is refused."
                )
            try:
                history = fit_swe_messages(history, provider=provider, system=turn_system)
                raw = _llm_json(api_key, provider, turn_system, history, max_tokens=1800, model=editor_model)
                if control_run_id:
                    from agents.run_control import add_tokens, estimate_tokens, stop_reason

                    prior = history[-1].get("content") if history else ""
                    add_tokens(
                        control_run_id,
                        estimate_tokens(str(prior)[:4000]),
                        estimate_tokens(raw or ""),
                    )
                    halt = stop_reason(control_run_id)
                    if halt:
                        swe_phase = set_swe_phase(swe_phase, SwePhase.CANCELLED)
                        return halt, _annotate(
                            {
                                "name": "swe",
                                "input": goal[:500],
                                "result": SwePhase.CANCELLED.value,
                                "phase": swe_phase.value,
                                "write_mode": swe_write_mode.value,
                            },
                            completion_record(
                                cancelled=True,
                                summary=halt,
                                substantive_writes=writes,
                                changed=ws.changed_paths(),
                                model_turns=model_turns,
                            ),
                        )
            except Exception as e:
                err = str(e)
                last_summary = f"Model error: {err}"
                if "403" in err or "permission-denied" in err.lower() or "can't help" in err.lower():
                    refusals += 1
                    if refusals >= 3:
                        break
                    history = [
                        {
                            "role": "user",
                            "content": (
                                "Continue this programming exercise. Output only "
                                '{"tool":"read_file","args":{"path":"'
                                + ((loc.get("files") or ["pkg/__init__.py"])[0])
                                + '"}}'
                            ),
                        }
                    ]
                    system = swe_prompt_prefix()
                    if architect:
                        system += (
                            "\n\nARCHITECT MODE: Read the code and describe the edit. "
                            "Do not apply_patch or write_file. The editor model writes only after the user runs /editor."
                        )
                    system = with_decisions(system)
                    continue
                break
            parsed_calls = _parse_tool_calls(raw)
            if not parsed_calls:
                empty_json += 1
                if empty_json >= 3:
                    last_summary = "Stopped: empty or invalid JSON"
                    break
                history.append({"role": "assistant", "content": (raw or "")[:2000]})
                history.append({"role": "user", "content": 'Invalid JSON. Reply with only {"tool":"...","args":{}}'})
                continue
            call = parsed_calls[0]
            queued_calls.extend(parsed_calls[1:])
            empty_json = 0
        tool = call["tool"]
        args = call["args"]
        # F11: forced-edit / "reads forbidden after N" are not correctness rules.
        # Hard budgets (_MAX_STEPS) and soft nudges remain; discovery stays open.
        search_blocked = False
        repeat_args = args if isinstance(args, dict) else {}
        repeat_error = None
        if tool == "apply_patch":
            repeat_error = _refused_apply_patch_error(repeat_args, failed_patches)
        elif tool == "run_tests":
            repeat_error = _refused_run_tests_error(repeat_args, failed_test_commands)
        elif tool == "run_file":
            repeat_error = _refused_run_file_error(repeat_args, failed_run_files)
        tool_ran = False
        prior_bytes: Optional[bytes] = None
        if repeat_error is not None:
            # Two identical failures already ran. Do not dispatch this one.
            # apply_patch keeps the stored error. run_tests keeps the failure
            # line in the suite summary so the existing clip can carry it.
            # run_file keeps that line on the script result. The clip is unchanged.
            if tool == "run_tests":
                result = _refused_run_tests_result(repeat_error)
            elif tool == "run_file":
                result = _refused_run_file_result(repeat_error, repeat_args)
            else:
                result = {"ok": False, "error": repeat_error}
        elif lsp_blocked and tool not in ("read_file", "apply_patch", "write_file", "run_tests", "update_plan"):
            result = {
                "ok": False,
                "error": "LSP errors remain; use read_file, apply_patch, write_file, or run_tests until clean",
            }
        else:
            tool_ran = True
            if tool in ("apply_patch", "write_file") and isinstance(args, dict):
                prior_bytes = _overlay_text_bytes(ws, str(args.get("path") or ""))
            result = dispatch(
                ws,
                tool,
                args,
                run_id=run_id,
                plan=plan,
                allow_writes=not no_writes,
                context_query=goal,
                control_run_id=control_run_id,
            )
        if isinstance(result, dict) and result.get("ask"):
            last_summary = str(result.get("error") or "Waiting for approval.")
            choices = _pause_choices(result)
            if tool in ("apply_patch", "write_file") and str(args.get("path") or "").strip():
                try:
                    from tools.remaining import note_paused_goal

                    note_paused_goal(str(args.get("path")), goal)
                except Exception:
                    pass
            if on_step:
                on_step(step, raw[:400], tool, "paused for approval", _clip(result, 800), True)
            swe_phase = set_swe_phase(swe_phase, SwePhase.PAUSED)
            return (
                last_summary
                + "\n\nPaused. The next model step waits until this is approved."
                + choices,
                _annotate(
                    {
                        "name": "swe",
                        "input": goal[:500],
                        "result": SwePhase.PAUSED.value,
                        "ask": True,
                        "tool": tool,
                        "phase": swe_phase.value,
                        "write_mode": swe_write_mode.value,
                    },
                    completion_record(
                        paused=True,
                        summary=last_summary,
                        substantive_writes=writes,
                        changed=ws.changed_paths(),
                        model_turns=model_turns,
                        report_only=report_only,
                        lookup=lookup,
                        architect=architect,
                    ),
                ),
            )
        wrote_office = tool in ("apply_patch", "write_file") and isinstance(result, dict) and isinstance(
            result.get("office_check"), dict
        )
        ran_office = tool == "run_python" and isinstance(result, dict) and bool(result.get("office_checks"))
        if tool in ("apply_patch", "write_file") and (result.get("ok") or wrote_office) and _trivial_patch(tool, args):
            # QA-57: a comment/whitespace-only patch made to "unlock" reads does not count as progress.
            result = {**result, "note": "Comment-only change: this does not fix anything. Patch the real code."}
            if isinstance(args, dict):
                _clear_run_files_if_bytes_changed(
                    ws,
                    str(args.get("path") or ""),
                    prior_bytes,
                    failed_run_files,
                )
        elif tool in ("apply_patch", "write_file") and (result.get("ok") or wrote_office):
            writes += 1
            readonly_streak = 0
            after_bytes = (
                _overlay_text_bytes(ws, str(args.get("path") or ""))
                if isinstance(args, dict)
                else None
            )
            # Unchanged overlay bytes leave the earlier run_tests failure in force.
            patch_bytes_unchanged = (
                tool == "apply_patch"
                and not wrote_office
                and prior_bytes is not None
                and after_bytes is not None
                and after_bytes == prior_bytes
            )
            write_bytes_unchanged = (
                tool == "write_file"
                and not wrote_office
                and prior_bytes is not None
                and after_bytes is not None
                and after_bytes == prior_bytes
            )
            if not patch_bytes_unchanged and not write_bytes_unchanged:
                # A suite from before this edit did not run against the new text.
                last_tests = None
                failed_test_commands.clear()
            failed_run_files.clear()
        elif ran_office:
            writes += 1
            readonly_streak = 0
            last_tests = None
            failed_test_commands.clear()
            failed_run_files.clear()
        elif tool in ("list_dir", "grep", "read_file", "git_history", "search") and not search_blocked:
            readonly_streak += 1
            if readonly_streak > _READ_BLOCK:
                copy_reads += 1
            if (
                tool == "read_file"
                and isinstance(result, dict)
                and result.get("ok")
                and str(args.get("path") or "").endswith(".py")
            ):
                saw_source = True
        if tool == "run_tests":
            incoming = (result.get("tests") or result) if isinstance(result, dict) else None
            # A pass does not erase a failure recorded since the last substantive write.
            if not _later_pass_keeps_earlier_failure(incoming, failed_test_commands):
                last_tests = incoming
            last_syntax = result.get("syntax") if isinstance(result, dict) else None
            last_lsp = result.get("lsp") if isinstance(result, dict) else last_lsp
        if tool == "apply_patch" and isinstance(result, dict) and not result.get("ok"):
            patch_block.add(str(args.get("path") or ""))
            if tool_ran and isinstance(args, dict):
                _remember_failed_apply_patch(args, result, failed_patches)
        if tool == "run_tests" and tool_ran and isinstance(result, dict) and isinstance(args, dict):
            _remember_failed_run_tests(args, result, failed_test_commands)
        if tool == "run_file" and tool_ran and isinstance(result, dict) and isinstance(args, dict):
            _remember_failed_run_file(args, result, failed_run_files)
        if tool == "read_file" and isinstance(result, dict) and result.get("ok"):
            patch_block.discard(str(args.get("path") or ""))
        if tool in ("apply_patch", "write_file") and result.get("ok"):
            patch_block.discard(str(args.get("path") or ""))
            last_syntax = syntax_check_python(ws)
            last_lsp = _lsp_after_edit(ws)
            result = {**result, "syntax": last_syntax, "lsp": last_lsp}
        if last_lsp is not None:
            lsp_blocked = not bool(last_lsp.get("ok"))
        try:
            from harness.hooks import consult

            hook = consult(
                tool,
                result if isinstance(result, dict) else {"result": result},
                hook_counts,
                tests_passed=(last_tests or {}).get("passed") if isinstance(last_tests, dict) else None,
                writes=writes,
            )
        except Exception:
            hook = {"hint": "", "block": False}
        if hook.get("hint") and isinstance(result, dict):
            result = {**result, "harness_hook": hook["hint"]}
        fp = _op_fingerprint(tool, args if isinstance(args, dict) else {}, result)
        if fp == last_fp:
            stall += 1
        else:
            stall = 0
            last_fp = fp
        if on_step:
            desc = tool
            shown = _clip(result, 800)
            if tool == "apply_patch":
                desc = f"patch {args.get('path')}"
            elif tool == "read_file":
                desc = f"read {args.get('path')}"
            elif tool == "grep":
                desc = f"grep {args.get('pattern')}"
            elif tool == "search":
                desc = f"search {str(args.get('query') or '')[:80]}"
            elif tool in ("run_file", "run_tests") and isinstance(result, dict):
                from tools.coding_harness import terminal_from_tool

                term = terminal_from_tool(tool, result)
                if term:
                    shown = canonical_json(term)
                    desc = str(term.get("display") or tool)
            on_step(step, raw[:400], tool, desc, shown, False)

        if tool == "finish" and hook.get("block"):
            history.append({"role": "assistant", "content": _stored(raw, f"step-{step}-reply.txt")})
            history.append(
                {
                    "role": "user",
                    "content": "finish refused by a harness hook. " + str(hook.get("hint") or "Fix the blocked condition first."),
                }
            )
            continue

        if tool == "run_file" and isinstance(result, dict):
            last_run_file = result
        if tool == "finish" and report_only:
            last_summary = str((args or {}).get("summary") or (result or {}).get("summary") or "")
            finished = True
            swe_phase = set_swe_phase(swe_phase, SwePhase.FINISHED)
            break
        if tool == "finish":
            from tools.coding_harness import failed_run_blocks_finish

            run_block = failed_run_blocks_finish(goal, last_run_file)
            if run_block:
                history.append({"role": "assistant", "content": _stored(raw, f"step-{step}-reply.txt")})
                history.append({"role": "user", "content": run_block})
                continue
            if writes and last_tests is None:
                history.append({"role": "assistant", "content": _stored(raw, f"step-{step}-reply.txt")})
                history.append(
                    {
                        "role": "user",
                        "content": "finish refused: call run_tests after writes, then finish.",
                    }
                )
                continue
            if last_syntax is None and ws.changed_paths():
                last_syntax = syntax_check_python(ws)
                last_lsp = _lsp_after_edit(ws)
            from tools.coding_harness import diagnostics_block_finish

            diag_block = diagnostics_block_finish(last_syntax, last_lsp)
            if diag_block:
                history.append({"role": "assistant", "content": _stored(raw, f"step-{step}-reply.txt")})
                history.append({"role": "user", "content": diag_block})
                continue
            from tools.office_check import office_finish_block

            office_block = office_finish_block(ws)
            if office_block:
                history.append({"role": "assistant", "content": _stored(raw, f"step-{step}-reply.txt")})
                history.append(
                    {
                        "role": "user",
                        "content": (
                            "finish refused: office file check failed. "
                            "Read this JSON and fix the file. Do not finish until the check passes.\n"
                            + _clip(office_block, 2000)
                        ),
                    }
                )
                continue
            last_summary = str((args or {}).get("summary") or result.get("summary") or "")
            halted = _run_halt(control_run_id)
            if halted:
                swe_phase = set_swe_phase(swe_phase, SwePhase.CANCELLED)
                return halted, _annotate(
                    {
                        "name": "swe",
                        "input": goal[:500],
                        "result": SwePhase.CANCELLED.value,
                        "phase": swe_phase.value,
                        "write_mode": swe_write_mode.value,
                    },
                    completion_record(
                        cancelled=True,
                        summary=halted,
                        substantive_writes=writes,
                        changed=ws.changed_paths(),
                        model_turns=model_turns,
                        last_tests=last_tests,
                        last_syntax=last_syntax,
                        last_lsp=last_lsp,
                    ),
                )
            if last_tests is None and ws.changed_paths():
                last_syntax = syntax_check_python(ws)
                last_lsp = _lsp_after_edit(ws)
                last_tests = run_python_tests(ws, run_id=control_run_id)
            last_tests = _with_baseline(ws, last_tests, baseline_cache, control_run_id)
            # A passed suite and a substantive write are already the check.
            # critic_evaluate would spend one model generation and does not set
            # verified. A suite that has not passed still gets that call.
            # The break below is the retry skip; this guard only drops the call.
            if not (_passed_suite(last_tests) and writes > 0):
                critic = critic_evaluate(
                    api_key,
                    provider,
                    goal,
                    ws.changed_paths(),
                    last_tests,
                    last_syntax,
                    last_summary,
                    last_lsp,
                    run_id=control_run_id,
                )
                if (
                    critic.get("passed")
                    and not _no_tests_collected(last_tests)
                    and not _assertion_failure_line(last_tests)
                    and not _nonzero_failed_count(last_tests)
                    and not _nonzero_error_count(last_tests)
                    and not _nonzero_failing_count(last_tests)
                    and not _go_fail_marker(last_tests)
                    and not _cargo_result_failed(last_tests)
                    and not _returncode_one(last_tests)
                    and not _ok_false(last_tests)
                ):
                    finished = True
                    swe_phase = set_swe_phase(swe_phase, SwePhase.FINISHED)
                    break
            # A green suite plus a substantive write is the check. The next
            # _CRITIC_RETRIES turns would call the model again after it.
            # Leave the phase running: the verified assignment below sets
            # finished. A red, skipped, or missing suite keeps those retries.
            if _passed_suite(last_tests) and writes > 0:
                finished = True
                break
            hard_failure = (
                (isinstance(last_syntax, dict) and last_syntax.get("ok") is False)
                or (isinstance(last_lsp, dict) and last_lsp.get("ok") is False)
                or (
                    isinstance(last_tests, dict)
                    and not last_tests.get("skipped")
                    and (
                        last_tests.get("passed") is False
                        or _no_tests_collected(last_tests)
                        or _assertion_failure_line(last_tests)
                        or _nonzero_failed_count(last_tests)
                        or _nonzero_error_count(last_tests)
                        or _nonzero_failing_count(last_tests)
                        or _go_fail_marker(last_tests)
                        or _cargo_result_failed(last_tests)
                        or _returncode_one(last_tests)
                        or _ok_false(last_tests)
                    )
                )
            )
            if critic_retries >= _CRITIC_RETRIES and not hard_failure:
                finished = True
                swe_phase = set_swe_phase(swe_phase, SwePhase.FINISHED)
                break
            critic_retries += 1
            history.append({"role": "assistant", "content": _stored(raw, f"step-{step}-reply.txt")})
            history.append(
                {
                    "role": "user",
                    "content": (
                        "Critic rejected the finish.\n"
                        + _clip(critic, 1500)
                        + "\nContinue with tools. Do not finish until issues are fixed."
                    ),
                }
            )
            continue

        history.append({"role": "assistant", "content": _stored(raw, f"step-{step}-reply.txt")})
        stored = _stored(canonical_json(result), f"step-{step}-{tool}.json")
        follow = f"Tool result for {tool}:\n" + stored
        if lookup and tool in ("grep", "search", "read_file", "list_files", "run_shell"):
            last_lookup = result if isinstance(result, str) else canonical_json(result)
        left = model_budget - model_turns
        if not no_writes and writes == 0 and left <= _FORCE_EDIT_LEFT and not force_noted:
            force_noted = True
            follow += (
                f"\n\nBUDGET: only {left} model turns remain and nothing is patched yet. "
                "apply_patch your best fix for the root cause now (smallest correct change), then run_tests."
            )
        elif readonly_streak >= (3 if no_writes else _READ_NUDGE) and writes == 0:
            if lookup:
                follow += "\n\nSearch mode: if you have the answer, finish now with path:line results."
            elif report_only:
                follow += "\n\nReport mode: call run_tests now if you have not, then finish with the explanation."
            elif architect:
                follow += "\n\nArchitect mode: finish with the proposal. Do not edit files."
            else:
                follow += (
                    "\n\nYou have only inspected files. Call apply_patch now with the implementation. "
                    "Do not finish until a patch is applied and run_tests has been called."
                )
        if tool == "apply_patch" and not result.get("ok"):
            follow += (
                "\nPatch failed. read_file that path and copy a unique block from the tool result. "
                "Do not invent a function name that was not in the file."
            )
        if tool == "run_file" and isinstance(result, dict) and result.get("ok"):
            printed = str(result.get("stdout") or "").strip()
            follow += (
                "\n\nThe script exited 0. Call finish now. "
                "Quote this output in the summary and do not read more files:\n"
                + printed[:400]
            )
        if stall >= 2:
            follow += "\n\nNo progress: you repeated the same tool/path. Try a different file or a smaller unique patch."
            if writes == 0 and not no_writes and not lookup and not report_only and not architect:
                follow += " You already have this file's text: call apply_patch now with a block copied from it."
        history.append({"role": "user", "content": follow})
        if stall >= 4:
            last_summary = "Stopped: no progress"
            break
        if len(history) > 20:
            history = [
                {
                    "role": "user",
                    "content": swe_history_compact(
                        str(history[0].get("content") or ""),
                        display_goal(goal),
                        canonical_json(plan),
                        ",".join(ws.changed_paths()),
                    ),
                },
                *history[-12:],
            ]

    post_loop_tests = False
    if _run_halt(control_run_id):
        pass
    elif not finished and last_tests is None and ws.changed_paths():
        last_syntax = syntax_check_python(ws)
        last_lsp = _lsp_after_edit(ws)
        last_tests = run_python_tests(ws, run_id=control_run_id)
        last_tests = _with_baseline(ws, last_tests, baseline_cache, control_run_id)
        # Same predicate as the in-loop finish guard. A passed suite and a
        # substantive write are already the check. This call would spend one
        # model generation and does not set verified. A red, skipped, or
        # missing suite still gets the call. post_loop_tests stays set so a
        # red suite still gets the one repair turn.
        if not (_passed_suite(last_tests) and writes > 0):
            critic = critic_evaluate(
                api_key,
                provider,
                goal,
                ws.changed_paths(),
                last_tests,
                last_syntax,
                last_summary,
                last_lsp,
                run_id=control_run_id,
            )
        post_loop_tests = True
    # The step budget can already be spent when this suite first runs. The
    # repair may patch from the failure. A failed run_file uses the same stop
    # as the critic follow-up. The first refusal of that path does not end
    # the repair. The same path again stops. A different path still runs.
    # This is not a new step budget and it does not add a critic retry.
    # A second suite is the only way verified can change.
    follow_up_edit = False
    suite_recovery_used = False
    if (
        post_loop_tests
        and isinstance(last_tests, dict)
        and _red_suite(last_tests)
        and api_key
        and not no_writes
        and not _run_halt(control_run_id)
    ):
        suite_recovery_used = True
        history.append({"role": "user", "content": _suite_failure_message(last_tests)})
        raw_recovery = ""
        try:
            history = fit_swe_messages(history, provider=provider, system=system)
            raw_recovery = _llm_json(
                api_key,
                provider,
                system,
                history,
                max_tokens=1800,
                model=editor_model,
            )
        except Exception:
            raw_recovery = ""
        else:
            model_turns += 1
            if control_run_id and raw_recovery:
                try:
                    from agents.run_control import add_tokens, estimate_tokens

                    prior = history[-1].get("content") if history else ""
                    add_tokens(
                        control_run_id,
                        estimate_tokens(str(prior)[:4000]),
                        estimate_tokens(raw_recovery or ""),
                    )
                except Exception:
                    pass
        wrote_fix = False
        same_file_refused = False
        for _extra in range(6):
            if _extra:
                if _run_halt(control_run_id):
                    break
                raw_recovery = ""
                try:
                    history = fit_swe_messages(history, provider=provider, system=system)
                    raw_recovery = _llm_json(
                        api_key,
                        provider,
                        system,
                        history,
                        max_tokens=1800,
                        model=editor_model,
                    )
                except Exception:
                    raw_recovery = ""
                else:
                    model_turns += 1
                    if control_run_id and raw_recovery:
                        try:
                            from agents.run_control import add_tokens, estimate_tokens

                            prior = history[-1].get("content") if history else ""
                            add_tokens(
                                control_run_id,
                                estimate_tokens(str(prior)[:4000]),
                                estimate_tokens(raw_recovery or ""),
                            )
                        except Exception:
                            pass
            if not raw_recovery:
                break
            refused_same_file = False
            other_file = False
            handled: list[tuple[str, Any]] = []
            for call in _parse_tool_calls(raw_recovery):
                if _run_halt(control_run_id):
                    break
                args = call["args"] if isinstance(call.get("args"), dict) else {}
                repeat_error = None
                if call.get("tool") == "apply_patch":
                    repeat_error = _refused_apply_patch_error(args, failed_patches)
                elif call.get("tool") == "run_tests":
                    repeat_error = _refused_run_tests_error(args, failed_test_commands)
                elif call.get("tool") == "run_file":
                    repeat_error = _refused_run_file_error(args, failed_run_files)
                prior_bytes = None
                if repeat_error is not None:
                    if call.get("tool") == "run_tests":
                        result = _refused_run_tests_result(repeat_error)
                    elif call.get("tool") == "run_file":
                        result = _refused_run_file_result(repeat_error, args)
                    else:
                        result = {"ok": False, "error": repeat_error}
                    if call.get("tool") == "run_file":
                        # This path already failed twice. Do not dispatch it.
                        refused_same_file = True
                else:
                    if call.get("tool") in ("apply_patch", "write_file"):
                        prior_bytes = _overlay_text_bytes(ws, str(args.get("path") or ""))
                    result = dispatch(
                        ws,
                        call["tool"],
                        args,
                        run_id=run_id,
                        plan=plan,
                        allow_writes=not no_writes,
                        context_query=goal,
                        control_run_id=control_run_id,
                    )
                    if (
                        call.get("tool") == "apply_patch"
                        and isinstance(result, dict)
                        and not result.get("ok")
                    ):
                        _remember_failed_apply_patch(args, result, failed_patches)
                    if call.get("tool") == "run_tests" and isinstance(result, dict):
                        _remember_failed_run_tests(args, result, failed_test_commands)
                    if call.get("tool") == "run_file" and isinstance(result, dict):
                        _remember_failed_run_file(args, result, failed_run_files)
                    if call.get("tool") == "run_file":
                        other_file = True
                handled.append((str(call.get("tool") or ""), result))
                if _substantive_tool_write(str(call.get("tool") or ""), args, result):
                    failed_test_commands.clear()
                    failed_run_files.clear()
                    wrote_fix = True
                    writes += 1
                elif call.get("tool") in ("apply_patch", "write_file"):
                    _clear_run_files_if_bytes_changed(
                        ws,
                        str(args.get("path") or ""),
                        prior_bytes,
                        failed_run_files,
                    )
            reply_name = "suite-recovery-reply.txt" if _extra == 0 else f"suite-recovery-{_extra}-reply.txt"
            history.append({"role": "assistant", "content": _stored(raw_recovery, reply_name)})
            if (
                not wrote_fix
                and not _run_halt(control_run_id)
                and refused_same_file
                and not other_file
                and not same_file_refused
            ):
                # This path already failed twice. The refusal is the one
                # request. A later reply can carry a different path. Another
                # reply of this same path stops. A patch or a test command
                # does not take this branch.
                same_file_refused = True
                if handled:
                    history.append(
                        {
                            "role": "user",
                            "content": "\n\n".join(
                                f"Tool result for {tool_name}:\n"
                                + _stored(
                                    canonical_json(tool_result),
                                    f"suite-recovery-{_extra}-{tool_name}.json",
                                )
                                for tool_name, tool_result in handled
                            ),
                        }
                    )
                continue
            # A different path in this reply already ran, or the later
            # different path has run, or this reply is that same path again.
            # A patch or a test command still ends on this reply.
            break
        if wrote_fix and not _run_halt(control_run_id):
            follow_up_edit = True
            last_syntax = syntax_check_python(ws)
            last_lsp = _lsp_after_edit(ws)
            last_tests = run_python_tests(ws, run_id=control_run_id)
            last_tests = _with_baseline(ws, last_tests, baseline_cache, control_run_id)
    # A passing suite is already the check. Do not spend critic-retry model calls
    # after it. A red suite keeps the one repair above (suite_recovery_used). A
    # missing, skipped, or collection-only suite still uses this follow-up.
    if (
        critic
        and not critic.get("passed")
        and ws.changed_paths()
        and api_key
        and not no_writes
        and not suite_recovery_used
        and not _passed_suite(last_tests)
    ):
        history.append(
            {
                "role": "user",
                "content": (
                    "Critic rejected this result.\n"
                    + _clip(critic, 1500)
                    + "\nThe new behavior has to run from the existing code. "
                    "apply_patch that call site now. Do not write an empty file."
                ),
            }
        )
        patch_only = (
            system
            + "\n\nThe critic rejected the edit. Reply with apply_patch or write_file only. "
            "Search tools are rejected until that patch lands."
        )
        same_patch_refused = False
        same_tests_refused = False
        same_file_refused = False
        for _extra in range(6):
            if _run_halt(control_run_id):
                break
            try:
                history = fit_swe_messages(history, provider=provider, system=patch_only)
                raw = _llm_json(api_key, provider, patch_only, history, max_tokens=1800, model=editor_model)
            except Exception:
                break
            if _run_halt(control_run_id):
                break
            if control_run_id:
                try:
                    from agents.run_control import add_tokens, estimate_tokens

                    prior = history[-1].get("content") if history else ""
                    add_tokens(
                        control_run_id,
                        estimate_tokens(str(prior)[:4000]),
                        estimate_tokens(raw or ""),
                    )
                except Exception:
                    pass
            calls = _parse_tool_calls(raw)
            if not calls:
                break
            notes: list[str] = []
            patched = False
            substantive = False
            refused_same_patch = False
            other_edit = False
            refused_same_tests = False
            other_tests = False
            refused_same_file = False
            other_file = False
            for call in calls:
                if _run_halt(control_run_id):
                    break
                prior_bytes = None
                if call["tool"] in ("list_dir", "grep", "git_history"):
                    result = {
                        "ok": False,
                        "error": "You already read the source. apply_patch now. Do not search again until a patch is applied.",
                    }
                else:
                    follow_args = call["args"] if isinstance(call.get("args"), dict) else {}
                    repeat_error = None
                    if call.get("tool") == "apply_patch" and isinstance(call.get("args"), dict):
                        repeat_error = _refused_apply_patch_error(follow_args, failed_patches)
                    elif call.get("tool") == "run_tests":
                        repeat_error = _refused_run_tests_error(follow_args, failed_test_commands)
                    elif call.get("tool") == "run_file":
                        repeat_error = _refused_run_file_error(follow_args, failed_run_files)
                    if repeat_error is not None:
                        if call.get("tool") == "apply_patch":
                            # This body already failed twice. Do not dispatch it.
                            # A different edit in this reply still runs. A later
                            # reply can carry a different body. Another reply of
                            # this same payload stops.
                            refused_same_patch = True
                        elif call.get("tool") == "run_tests":
                            # This command already failed twice. Do not dispatch it.
                            # A different command in this reply still runs. A later
                            # reply can carry a different command. Another reply of
                            # this same command stops.
                            refused_same_tests = True
                        elif call.get("tool") == "run_file":
                            # This path already failed twice. Do not dispatch it.
                            # A different path in this reply still runs. A later
                            # reply can carry a different path. Another reply of
                            # this same path stops.
                            refused_same_file = True
                        if call.get("tool") == "run_tests":
                            result = _refused_run_tests_result(repeat_error)
                        elif call.get("tool") == "run_file":
                            result = _refused_run_file_result(repeat_error, follow_args)
                        else:
                            result = {"ok": False, "error": repeat_error}
                    else:
                        if call.get("tool") in ("apply_patch", "write_file"):
                            prior_bytes = _overlay_text_bytes(ws, str(follow_args.get("path") or ""))
                            other_edit = True
                        elif call.get("tool") == "run_tests":
                            other_tests = True
                        elif call.get("tool") == "run_file":
                            other_file = True
                        result = dispatch(
                            ws,
                            call["tool"],
                            call["args"],
                            run_id=run_id,
                            plan=plan,
                            allow_writes=not no_writes,
                            context_query=goal,
                            control_run_id=control_run_id,
                        )
                        if (
                            call.get("tool") == "apply_patch"
                            and isinstance(result, dict)
                            and not result.get("ok")
                            and isinstance(call.get("args"), dict)
                        ):
                            _remember_failed_apply_patch(follow_args, result, failed_patches)
                        if call.get("tool") == "run_tests" and isinstance(result, dict):
                            _remember_failed_run_tests(follow_args, result, failed_test_commands)
                        if call.get("tool") == "run_file" and isinstance(result, dict):
                            _remember_failed_run_file(follow_args, result, failed_run_files)
                notes.append(
                    f"Tool result for {call['tool']}:\n"
                    + _stored(canonical_json(result), f"fix-{_extra}-{call['tool']}.json")
                )
                args = call["args"] if isinstance(call.get("args"), dict) else {}
                if _substantive_tool_write(str(call.get("tool") or ""), args, result):
                    failed_test_commands.clear()
                    failed_run_files.clear()
                    substantive = True
                elif call.get("tool") in ("apply_patch", "write_file"):
                    _clear_run_files_if_bytes_changed(
                        ws,
                        str(args.get("path") or ""),
                        prior_bytes,
                        failed_run_files,
                    )
                wrote = str((call.get("args") or {}).get("content") or (call.get("args") or {}).get("new") or "")
                if call["tool"] in ("apply_patch", "write_file") and isinstance(result, dict) and result.get("ok") and wrote.strip():
                    patched = True
                    follow_up_edit = True
            history.append({"role": "assistant", "content": _stored(raw or "", f"fix-{_extra}-reply.txt")})
            history.append({"role": "user", "content": "\n\n".join(notes)})
            model_turns += 1
            if patched:
                # The stored suite ran before this follow-up. A substantive patch
                # is checked on the new text. No patch leaves that suite in place.
                if substantive and not _run_halt(control_run_id):
                    last_syntax = syntax_check_python(ws)
                    last_lsp = _lsp_after_edit(ws)
                    last_tests = run_python_tests(ws, run_id=control_run_id)
                    last_tests = _with_baseline(ws, last_tests, baseline_cache, control_run_id)
                break
            if refused_same_patch and other_edit:
                # A different edit in this reply already ran. Another model
                # turn would ask for the failed payload again.
                break
            if refused_same_patch:
                if same_patch_refused:
                    # This reply is that same payload again, with no different
                    # edit in it. Stop that request.
                    break
                # The refusal is the one request of this payload. A later
                # reply can still carry a different body.
                same_patch_refused = True
            elif other_edit and same_patch_refused:
                # The later different body has run. Do not ask for the
                # failed payload again.
                break
            if refused_same_tests and other_tests:
                # A different command in this reply already ran. Another model
                # turn would ask for the failed command again.
                break
            if refused_same_tests:
                if same_tests_refused:
                    # This reply is that same command again, with no different
                    # command in it. Stop that request.
                    break
                # The refusal is the one request of this command. A later
                # reply can still carry a different command.
                same_tests_refused = True
            elif other_tests and same_tests_refused:
                # The later different command has run. Do not ask for the
                # failed command again.
                break
            if refused_same_file and other_file:
                # A different path in this reply already ran. Another model
                # turn would ask for the failed path again.
                break
            if refused_same_file:
                if same_file_refused:
                    # This reply is that same path again, with no different
                    # path in it. Stop that request.
                    break
                # The refusal is the one request of this path. A later
                # reply can still carry a different path.
                same_file_refused = True
            elif other_file and same_file_refused:
                # The later different path has run. Do not ask for the
                # failed path again.
                break

    office_line = ""
    office_hold: set[str] = set()
    try:
        from tools.office_check import is_office_path, office_changed_reports

        office_reports = [] if _run_halt(control_run_id) else office_changed_reports(ws)
    except Exception as exc:
        office_reports = []
        office_line = f"\n\n**Office check:** failed ({type(exc).__name__}: {exc}). The run is not done."
        office_hold = set()
        try:
            from tools.office_check import is_office_path as _is_office_path

            office_hold = {p for p in ws.changed_paths() if _is_office_path(p)}
        except Exception:
            office_hold = set()
    if office_reports:
        failed = [item for item in office_reports if not item.get("ok")]
        if failed:
            office_hold = {str(item.get("path")) for item in failed if item.get("path")}
            office_line = (
                "\n\n**Office check:** failed. The run is not done.\n```\n"
                + json.dumps({"ok": False, "files": failed}, ensure_ascii=False)[:1800]
                + "\n```"
            )
        else:
            office_line = "\n\n**Office check:** passed."

    checkpoint_id = ""
    # F11 / TC-0272: critic rejection holds the overlay by default. Soft-apply is an
    # explicit reviewed override (PROMETHEUS_CRITIC_SOFT_APPLY=1), not silent commit.
    apply_writes, critic_soft = decide_overlay_apply_after_critic(
        apply_writes=apply_writes,
        critic=critic,
        follow_up_edit=follow_up_edit,
        last_tests=last_tests,
        last_syntax=last_syntax,
    )
    apply_conflict = ""
    swe_task = None
    if apply_writes and control_run_id:
        try:
            from agents.run_control import stop_reason

            if stop_reason(control_run_id):
                apply_writes = False
        except Exception:
            pass
    if apply_writes and ws.changed_paths():
        from agents.execution_policy import deny_if_blocked, force_hitl

        if deny_if_blocked("workspace_write") or force_hitl("workspace_write"):
            apply_writes = False
    if apply_writes and ws.changed_paths():
        try:
            from agents.run_control import current_run_id, record_checkpoint

            snap = record_checkpoint(
                current_run_id(),
                kind="overlay_turn",
                summary=f"overlay apply {len(ws.changed_paths())} files",
                payload=ws.originals_for_changed(),
            )
            if snap:
                checkpoint_id = str(snap.get("id") or "")
        except Exception:
            pass
        # QA-73: repro/debug scripts the agent wrote for itself (e.g. _repro_order.py) stay in the overlay.
        _scratch = {
            rel for rel in ws.changed_paths()
            if re.match(r"^_(repro|debug|dump|scratch|tmp|check)[\w-]*\.py$", Path(rel).name)
            and not (Path(ws.root) / rel).exists()
        }
        from config import coding_engine_v2_enabled

        if coding_engine_v2_enabled():
            from coding_v2.orchestrator import reset_task
            from tools.overlay_workspace import _mode_may_live_write

            swe_task, swe_token = _join_or_open_swe_task(str(ws.root), goal)
            try:
                if _mode_may_live_write() and swe_task is not None:
                    try:
                        swe_task.store.prepare_commit(swe_task.id, "")
                        swe_task.refresh()
                    except Exception:
                        pass
                    else:
                        ws.apply_to_root(skip=set(office_hold) | _scratch)
            finally:
                if swe_token is not None:
                    reset_task(swe_token)
        else:
            ws.apply_to_root(skip=set(office_hold) | _scratch)
        info = getattr(ws, "last_apply", None) or {}
        if info.get("status") not in ("", "committed"):
            apply_conflict = (
                f"\n\nCopy stopped on `{info.get('path')}` ({info.get('status')}). "
                "Files from this apply were restored."
            )

    if report_only and not finished and history and (not str(last_summary or "").strip() or str(last_summary).startswith("Stopped")):
        # QA-68: a lookup that spent its 10 turns on searches ended with "finished without a
        # summary" plus a raw JSON dump (S-03, S-04) even though the hits were in history.
        # Ask once more, tools off, for the answer from what was already found.
        try:
            closing = history + [
                {
                    "role": "user",
                    "content": (
                        "The tool budget is spent. Do not call search, grep or read_file. Reply only "
                        '{"tool":"finish","args":{"summary":"..."}} answering the question with the '
                        "file:line evidence already shown above. Say what is still unverified."
                    ),
                }
            ]
            if _run_halt(control_run_id):
                raw_close = ""
            else:
                raw_close = _llm_json(
                    api_key,
                    provider,
                    system,
                    fit_swe_messages(closing, provider=provider, system=system),
                    max_tokens=1800,
                    model=editor_model,
                )
                if control_run_id and raw_close:
                    try:
                        from agents.run_control import add_tokens, estimate_tokens

                        prior = closing[-1].get("content") if closing else ""
                        add_tokens(
                            control_run_id,
                            estimate_tokens(str(prior)[:4000]),
                            estimate_tokens(raw_close),
                        )
                    except Exception:
                        pass
            for _c in _parse_tool_calls(raw_close) or []:
                if _c.get("tool") == "finish":
                    _closing = str((_c.get("args") or {}).get("summary") or "").strip()
                    if _closing:
                        last_summary = _closing
                        finished = True
                    break
        except Exception:
            pass
    if (
        report_only
        and not lookup
        and last_tests is None
        and not _run_halt(control_run_id)
        and not (
            isinstance(last_run_file, dict)
            and str(last_run_file.get("stdout") or last_run_file.get("stderr") or "").strip()
        )
    ):
        # QA-35: a small local model can fail to emit tool JSON (4k context). A report-only ask
        # still gets real test results: run the suite directly (read-only) and report them.
        try:
            direct = dispatch(
                ws,
                "run_tests",
                {},
                run_id=run_id,
                plan=plan,
                allow_writes=False,
                context_query=goal,
                control_run_id=control_run_id,
            )
            if isinstance(direct, dict):
                last_tests = direct.get("tests") or direct
                if not isinstance(last_tests, dict):
                    last_tests = None
                elif str(last_summary or "").startswith("Stopped"):
                    last_summary = (
                        f"{last_summary}. The model could not drive the tools, so the tests were run directly."
                    )
        except Exception:
            pass
    if report_only:
        tests_part = ""
        if last_tests is not None:
            tests_part = "\n\n**Tests:** " + ("passed" if last_tests.get("passed") else "failed")
            if last_tests.get("summary"):
                tests_part += f"\n```\n{str(last_tests.get('summary'))[:1800]}\n```"
        run_part = ""
        if isinstance(last_run_file, dict) and str(last_run_file.get("stdout") or last_run_file.get("stderr") or "").strip():
            printed = str(last_run_file.get("stdout") or "") + str(last_run_file.get("stderr") or "")
            run_part = f"\n\n**Run:** {last_run_file.get('path') or 'script'}\n```\n{printed.strip()[:1800]}\n```"
        last_summary = _keep_index_answer(last_summary, presearch_answer) if lookup else last_summary
        record = completion_record(
            report_only=not lookup,
            lookup=lookup,
            last_tests=last_tests,
            last_run_file=last_run_file,
            summary=last_summary,
            evidence=(presearch_answer or "") + "\n" + (last_lookup or ""),
            model_turns=model_turns,
        )
        reply = (
            ("" if lookup else f"**Report:** {display_goal(goal)[:400]}\n\n")
            + (last_summary or "The run finished without a summary.")
            + run_part
            + tests_part
            + ("\n\nLast search result:\n```\n" + last_lookup[:1800] + "\n```" if lookup and not finished and last_lookup else "")
            + "\n\nNo files were changed (read-only report)."
        )
        if not record["verified"]:
            reply += f"\n\n**Verification:** {record['verification']}."
        if on_step:
            on_step(
                step_used + 1,
                last_summary or "Report complete.",
                "done" if record["verified"] else "error",
                reply[:500],
                None,
                True,
            )
        report_phase = "finished" if record["verified"] else "failed"
        report_tool = _annotate(
            {
                "name": "swe_loop",
                "input": display_goal(goal)[:4000],
                "result": json.dumps(
                    {
                        "verified": record["verified"],
                        "executed": record["executed"],
                        "attempted": record["attempted"],
                        "completion": record["completion"],
                        "verification": record["verification"],
                        "changed": [],
                        "report_only": True,
                        "tests": {"passed": (last_tests or {}).get("passed")} if last_tests else None,
                        "run_id": run_id,
                        "phase": report_phase,
                    },
                    ensure_ascii=False,
                ),
            },
            record,
        )
        report_tool.update(_swe_task_fields(swe_task))
        return reply, report_tool

    fences = ws.prometheus_file_fences()
    tests_line = ""
    run_line = ""
    if isinstance(last_run_file, dict) and str(last_run_file.get("stdout") or "").strip():
        printed = str(last_run_file.get("stdout") or "").strip()
        label = "passed" if last_run_file.get("ok") else "failed"
        run_line = (
            f"\n\n**Run:** {last_run_file.get('path') or 'script'} {label}\n```\n{printed[:800]}\n```"
        )
    if last_tests is not None:
        tests_line = "\n\n**Tests:** " + ("passed" if last_tests.get("passed") else "failed")
        if last_tests.get("summary"):
            tests_line += f"\n```\n{last_tests.get('summary')[:1800]}\n```"
    critic_line = ""
    if critic:
        critic_line = f"\n\n**Critic:** score={critic.get('score')} passed={critic.get('passed')}"
        if critic_soft:
            critic_line += (
                " (reviewed soft-apply override: the syntax check passed"
                + ("; tests are failing, which may predate this change" if isinstance(last_tests, dict) and not last_tests.get("passed") else "")
                + ". Review the diff; `/undo` restores it.)"
            )
        elif critic.get("passed") is False:
            critic_line += " (held: critic rejected — overlay not committed; set PROMETHEUS_CRITIC_SOFT_APPLY=1 for reviewed override)"
        if critic.get("issues"):
            critic_line += " — " + "; ".join(str(x) for x in critic["issues"][:4])

    architect_hold = False
    proposal_text = ""
    try:
        from agents.execution_policy import mode_label

        if mode_label() == "architect":
            # The proposal stays on the return value. Architect does not write the linked project.
            proposal_text = f"# Architect proposal\n\n{display_goal(goal)}\n\n{last_summary or ''}\n"
            architect_hold = True
    except Exception:
        pass

    intro = (
        f"**SWE task:** {display_goal(goal)}\n\n"
        f"Changed files: {', '.join(ws.changed_paths()) or '(none)'}\n"
        f"Steps: {step_used}. Isolation: overlay worktree"
        + (
            " applied to disk."
            if apply_writes and not apply_conflict
            else " — review diffs before apply."
            if not apply_writes
            else ""
        )
        + apply_conflict
        + (f"\nCheckpoint `{checkpoint_id}` — `/undo` restores this turn." if checkpoint_id else "")
        + run_line
        + tests_line
        + office_line
        + critic_line
        + (f"\n\n{last_summary}" if last_summary else "")
        + (
            "\n\n"
            + proposal_text
            + "The architect proposal is saved. The editor model will not write until you run `/editor`."
            if architect_hold
            else ""
        )
    )
    reply = intro
    if fences and not apply_writes:
        reply = intro + "\n\n" + fences
    elif fences and apply_writes:
        reply = intro + "\n\n_Edits written to the workspace._"

    if office_hold:
        finished = False
    record = completion_record(
        architect=bool(architect or architect_hold),
        substantive_writes=writes,
        changed=ws.changed_paths(),
        last_tests=last_tests,
        last_syntax=last_syntax,
        last_lsp=last_lsp,
        last_run_file=last_run_file,
        critic=critic,
        office_hold=bool(office_hold),
        summary=last_summary,
        model_turns=model_turns,
    )
    # Critic exhaustion still stops the loop (_CRITIC_RETRIES). It does not count as finished
    # unless the critic passed or the tests passed (verified).
    critic_passed = bool(isinstance(critic, dict) and critic.get("passed"))
    if record["verified"] and swe_phase == SwePhase.RUNNING:
        finished = True
    elif finished and not record["verified"] and not critic_passed and not (architect or architect_hold):
        finished = False
    if not record["verified"]:
        reply += f"\n\n**Verification:** {record['verification']}."
    if finished:
        if swe_phase == SwePhase.RUNNING:
            swe_phase = set_swe_phase(swe_phase, SwePhase.FINISHED)
    elif swe_phase == SwePhase.RUNNING:
        swe_phase = set_swe_phase(swe_phase, SwePhase.FAILED)

    if on_step:
        on_step(
            step_used + 1,
            last_summary or "SWE loop complete.",
            "done" if (record["verified"] or finished) and not office_hold else "error",
            reply[:500],
            None,
            not bool(office_hold),
        )

    tool_used = _annotate(
        {
            "name": "swe_loop",
            "input": goal[:4000],
            "result": json.dumps(
                {
                    "verified": record["verified"],
                    "executed": record["executed"],
                    "attempted": record["attempted"],
                    "completion": record["completion"],
                    "verification": record["verification"],
                    "critic_passed": record["critic_passed"],
                    "changed": ws.changed_paths(),
                    "tests": {"passed": (last_tests or {}).get("passed")} if last_tests else None,
                    "critic": critic,
                    "run_id": run_id,
                    "apply_writes": apply_writes,
                    "phase": swe_phase.value,
                    "ok": not bool(office_hold),
                },
                ensure_ascii=False,
            )[:8000],
        },
        record,
    )
    if proposal_text:
        tool_used["architect_proposal"] = proposal_text
    tool_used.update(_swe_task_fields(swe_task))
    return reply, tool_used
