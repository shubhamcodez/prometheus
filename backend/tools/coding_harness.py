"""Coding-mode harness context.

The file open in the editor is part of the turn. A named file is located
with a path match and a grep before the agent edits it. Naming a script
with run or train executes that file and returns its output.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Optional

_EDIT = re.compile(
    r"\b(?:fix|edit|change|update|rewrite|implement|refactor|delete|remove|rename|add|write|set|make)\b",
    re.IGNORECASE,
)
_WORK = re.compile(r"\b(?:train|run|plot|debug|test|refactor)\b", re.IGNORECASE)
_THIS_FILE = re.compile(r"\b(?:this file|open file|current file|the editor|middle window)\b", re.IGNORECASE)
_NAME = re.compile(
    r"[\w./\\-]+\.(?:py|pyi|md|txt|pdf|docx|pptx|xlsx|png|jpe?g|gif|webp|bmp|js|jsx|ts|tsx|json|toml|yml|yaml|csv|html|css|ipynb|rs|go|c|h|cpp)\b",
    re.IGNORECASE,
)
_TEXT_CAP = 12_000
_SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    "target",
}


def _safe_rel(raw: Any) -> str:
    path = str(raw or "").replace("\\", "/").strip().lstrip("/")
    if not path or path.startswith("..") or "/../" in f"/{path}/":
        return ""
    parts = [part for part in path.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def _normalize_selection(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    try:
        start = int(raw.get("start_line") if raw.get("start_line") is not None else raw.get("startLine"))
        end_raw = raw.get("end_line") if raw.get("end_line") is not None else raw.get("endLine")
        end = int(end_raw) if end_raw is not None else start
    except (TypeError, ValueError):
        return None
    if start < 1:
        return None
    if end < start:
        end = start
    text = raw.get("text")
    if not isinstance(text, str):
        text = ""
    if len(text) > 4_000:
        text = text[:4_000]
    return {"start_line": start, "end_line": end, "text": text, "empty": not text.strip()}


def _normalize_open_tabs(raw: Any, active_path: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or len(out) >= 12:
            continue
        path = _safe_rel(item.get("path"))
        if not path or path == active_path or path in seen:
            continue
        seen.add(path)
        kind = str(item.get("kind") or "text").strip().lower()
        if kind not in ("text", "image"):
            kind = "text"
        tab: dict[str, Any] = {"path": path, "kind": kind, "dirty": bool(item.get("dirty"))}
        if tab["dirty"] and kind != "image":
            text = item.get("text")
            if not isinstance(text, str):
                text = ""
            if len(text) > 4_000:
                text = text[:4_000]
                tab["truncated"] = True
            tab["text"] = text
        out.append(tab)
    return out


def normalize_active_file(raw: Any) -> Optional[dict[str, Any]]:
    """The open editor tab, capped, or None."""
    if not isinstance(raw, dict):
        return None
    path = _safe_rel(raw.get("path"))
    if not path:
        return None
    kind = str(raw.get("kind") or "text").strip().lower()
    if kind not in ("text", "image"):
        kind = "text"
    text = raw.get("text")
    if not isinstance(text, str):
        text = ""
    truncated = len(text) > _TEXT_CAP
    if truncated:
        text = text[:_TEXT_CAP]
    file: dict[str, Any] = {
        "path": path,
        "kind": kind,
        "dirty": bool(raw.get("dirty")),
        "text": text,
        "truncated": truncated,
    }
    selection = _normalize_selection(raw.get("selection"))
    if selection:
        file["selection"] = selection
    tabs = _normalize_open_tabs(raw.get("open_tabs"), path)
    if tabs:
        file["open_tabs"] = tabs
    return file


def coding_mode_routes_to_agent(message: str) -> bool:
    """True when coding mode should run the harness instead of a plain chat reply."""
    from tools.workspace_read import workspace_read_kind

    text = (message or "").strip()
    if not text or workspace_read_kind(text):
        return False
    if _EDIT.search(text) or _WORK.search(text) or _THIS_FILE.search(text):
        return True
    return bool(mention_tokens(text))


_RUN_WORD = re.compile(r"\b(?:run|train|execute)\b", re.IGNORECASE)
_FIX_WORD = re.compile(r"\b(?:fix|debug|repair)\b", re.IGNORECASE)
_SCRIPT_NAME = r"([\w./\\-]+\.(?:py|pyw|js|mjs|cjs|ts|mts|cts))\b"
_RUN_TARGET = re.compile(
    r"\b(?:run|train|execute)\b\s+(?:[\w./\\-]+\s+){0,4}" + _SCRIPT_NAME,
    re.IGNORECASE,
)
_FIX_TARGET = re.compile(
    r"\b(?:fix|debug|repair)\b\s+(?:[\w./\\-]+\s+){0,6}" + _SCRIPT_NAME,
    re.IGNORECASE,
)
_RUN_OPEN = re.compile(r"\b(?:run|execute)\s+it\b", re.IGNORECASE)
_ENTRY_SCRIPT = re.compile(r"(?:^|/)(?:train_|test_|run_|main\.)", re.IGNORECASE)
_NAME_ERR = re.compile(r"NameError: name '([A-Za-z_][A-Za-z0-9_]*)' is not defined")


def wants_fix(message: str) -> bool:
    return bool(_FIX_WORD.search(message or ""))


_REPORT_ASK = re.compile(
    r"\b(?:explain|report|tell me|summari[sz]e|what (?:does|do|did)|which (?:ones?|tests?)|why|how many|"
    r"interpret|analy[sz]e|what (?:the )?output)\b",
    re.IGNORECASE,
)
_REPORT_RUN = re.compile(r"\b(?:run|execute|rerun|re-run)\b|\b(?:tests?|pytest|unittest|output|terminal)\b", re.IGNORECASE)
# "set value to 2" is an assignment. A bare "set" is not: "the set of tests" stays a question.
_SET_TO_EDIT = re.compile(
    r"\bset\s+(?!of\b)(?:\S+\s+){1,8}to\s+\S+",
    re.IGNORECASE,
)
# "turn the flag into true" is an edit. A bare "turn" is not: "the turn of the century" stays a question.
_TURN_INTO_EDIT = re.compile(
    r"\bturn\s+(?:\S+\s+){1,8}into\s+\S+",
    re.IGNORECASE,
)
# "switch the default to dark" is an edit. A bare "switch" is not: "explain the switch in parser.py" stays a question.
_SWITCH_TO_EDIT = re.compile(
    r"\bswitch\s+(?:\S+\s+){1,8}to\s+\S+",
    re.IGNORECASE,
)
# "bump the version" is an edit. A bare "bump" is not: "explain the bump in the chart" stays a question.
_BUMP_THE_VERSION_EDIT = re.compile(
    r"\bbump\s+the\s+version\b",
    re.IGNORECASE,
)
# "make a.py return 2" is an edit: one word, then return, then one word.
# "make a list of the callers" stays a question. A bare "make" is not an edit.
_MAKE_RETURN_EDIT = re.compile(
    r"\bmake\s+\S+\s+return\s+\S+",
    re.IGNORECASE,
)
# "convert the flag into true" is an edit. A bare "convert" is not: "explain the convert function in parser.py" stays a question.
_CONVERT_INTO_EDIT = re.compile(
    r"\bconvert\s+(?:\S+\s+){1,8}into\s+\S+",
    re.IGNORECASE,
)
# "swap the flag for true" is an edit. A bare "swap" is not: "what is a swap file" stays a question.
_SWAP_FOR_EDIT = re.compile(
    r"\bswap\s+(?:\S+\s+){1,8}for\s+\S+",
    re.IGNORECASE,
)
# "flip the flag to true" is an edit. A bare "flip" is not: "explain the flip in the animation" stays a question.
_FLIP_TO_EDIT = re.compile(
    r"\bflip\s+(?:\S+\s+){1,8}to\s+\S+",
    re.IGNORECASE,
)
# "toggle the flag" is an edit. A bare "toggle" is not: "what is a toggle" and
# "explain the toggle in the settings" stay questions. "the toggle" is not this phrase.
_TOGGLE_THE_EDIT = re.compile(
    r"\btoggle\s+the\s+\S+",
    re.IGNORECASE,
)
# "enable the flag" is an edit. A bare "enable" is not: "explain the enable function" stays a question.
# "the enable" is not this phrase.
_ENABLE_THE_EDIT = re.compile(
    r"\benable\s+the\s+\S+",
    re.IGNORECASE,
)
# "disable the flag" is an edit. A bare "disable" is not: "what is a disable switch" stays a question.
# "the disable" is not this phrase.
_DISABLE_THE_EDIT = re.compile(
    r"\bdisable\s+the\s+\S+",
    re.IGNORECASE,
)
_EDIT_ASK = re.compile(
    r"\b(?:fix|fixes|repair|debug|patch|change|edit|modify|update|implement|add|refactor|rename|remove|delete|"
    r"rewrite|write|create|make (?:it|them|the tests?) pass|resolve|correct|"
    # QA-74: "replace every call of X with Y" / "continue the rename" are edits, not reports.
    r"replace|renamed?|renaming|migrate|extract|inline|move)\b"
    r"|" + _SET_TO_EDIT.pattern + r"|" + _TURN_INTO_EDIT.pattern + r"|" + _SWITCH_TO_EDIT.pattern
    + r"|" + _BUMP_THE_VERSION_EDIT.pattern + r"|" + _MAKE_RETURN_EDIT.pattern
    + r"|" + _CONVERT_INTO_EDIT.pattern + r"|" + _SWAP_FOR_EDIT.pattern
    + r"|" + _FLIP_TO_EDIT.pattern + r"|" + _TOGGLE_THE_EDIT.pattern
    + r"|" + _ENABLE_THE_EDIT.pattern + r"|" + _DISABLE_THE_EDIT.pattern,
    re.IGNORECASE,
)


_NEGATED_EDIT = re.compile(
    r"\b(?:don['\u2019]?t|do not|dont|never|without|no need to|please don['\u2019]?t)\s+"
    r"(?:\w+\s+){0,2}?(?:change|edit|modify|touch|fix|patch|write|update|rewrite)\w*"
    r"(?:\s+(?:any|the|my)?\s*(?:files?|code|anything|it|them))?",
    re.IGNORECASE,
)


def report_only_goal(message: str) -> bool:
    """Run-and-explain requests ("run the tests and tell me which fail and why") are read-only (QA-18/QA-23).

    Only the user's own words count: the harness prefix and any appended tool output are ignored.
    """
    from tools.skills import display_goal

    text = display_goal(message or "").strip()
    first = text.split("\n\n", 1)[0]
    # QA-42: "don't change any files" is a read-only instruction, not edit intent.
    first = _NEGATED_EDIT.sub(" ", first)
    if not first.strip() or _EDIT_ASK.search(first):
        return False
    return bool(_REPORT_ASK.search(first) and _REPORT_RUN.search(first))


_LOOKUP_ASK = re.compile(
    r"^\s*(?:where|which|what|who|how (?:is|are|does|do)|find|locate|list|show me|trace|search(?: for)?|grep|"
    r"give (?:me )?(?:the )?(?:file|path|line)s?)\b|\bfile:line\b|\bdefined\b|\bcall(?:er|ers|ed| sites?)\b",
    re.IGNORECASE,
)


_LOOKUP_START = re.compile(
    r"^\s*(?:where|which|what|who|how (?:is|are|does|do)|find|locate|list|show me|trace|search(?: for)?|grep)\b",
    re.IGNORECASE,
)
_EDIT_IMPERATIVE = re.compile(
    r"(?:^|[.;!?]\s*|,\s*|\b(?:and|then|also|please|so)\s+)(?:fix|repair|patch|change|edit|modify|update|implement|"
    r"add|refactor|rename|remove|delete|rewrite|create|make)\b(?!\s+sites?\b)",
    re.IGNORECASE,
)


def lookup_goal(message: str) -> bool:
    """Code search questions ("where is X defined", "find every caller of Y") read and answer (QA-54).

    The inspect-only nudge must not push them into apply_patch. Long bug reports never count.
    """
    from tools.skills import display_goal

    text = display_goal(message or "").strip()
    first = text.split("\n\n", 1)[0].strip()
    if not first or len(first) > 400 or "```" in text or "Traceback" in text:
        return False
    first = _NEGATED_EDIT.sub(" ", first)
    # QA-63: in a where/which/find question, "write site", "read and written" or "the update path"
    # are nouns, not edit asks. Only an imperative edit clause ("... and fix it") makes it an edit.
    if _LOOKUP_START.search(first):
        return not _EDIT_IMPERATIVE.search(first)
    if _EDIT_ASK.search(first):
        return False
    return bool(_LOOKUP_ASK.search(first))


def _script_matches(pattern: re.Pattern[str], text: str) -> list[str]:
    named: list[str] = []
    seen: set[str] = set()
    for match in pattern.finditer(text or ""):
        token = match.group(1).replace("\\", "/").lstrip("./")
        key = token.casefold()
        if key in seen:
            continue
        seen.add(key)
        named.append(token)
    return named


def _entry_script(token: str) -> bool:
    return bool(_ENTRY_SCRIPT.search(token.replace("\\", "/")))


def scripts_to_run(message: str, active: Any = None) -> list[str]:
    """Script paths named after run, train, or fix. A bare train request stays with the agent."""
    text = message or ""
    named = _script_matches(_RUN_TARGET, text) if _RUN_WORD.search(text) else []
    if not named and wants_fix(text):
        named = [token for token in _script_matches(_FIX_TARGET, text) if _entry_script(token)]
    if named:
        return named
    if not _RUN_WORD.search(text):
        return []
    opened = normalize_active_file(active)
    if not opened or Path(opened["path"]).suffix.lower() not in {".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts"}:
        return []
    if _THIS_FILE.search(text) or _RUN_OPEN.search(text):
        return [opened["path"]]
    return []


def diagnostics_block_finish(syntax: Any, lsp: Any) -> str:
    """Refuse finish while a syntax or LSP error is still on the edited files."""
    parts: list[str] = []
    if isinstance(syntax, dict) and syntax.get("ok") is False:
        from canonical_json import canonical_json

        parts.append("Syntax check failed:\n" + canonical_json(syntax.get("errors") or [])[:800])
    if isinstance(lsp, dict) and lsp.get("ok") is False:
        from canonical_json import canonical_json

        rows = [row for row in (lsp.get("diagnostics") or []) if isinstance(row, dict)]
        errors = [row for row in rows if row.get("severity") == "error"] or rows
        if errors:
            parts.append("LSP check failed:\n" + canonical_json(errors)[:800])
    if not parts:
        return ""
    return (
        "finish refused: diagnostics are still failing. Patch the file and check again.\n"
        + "\n".join(parts)
    )


def failed_run_blocks_finish(goal: str, last_run: Any) -> str:
    """Refuse finish while a fix request's last script run is still failing."""
    if not isinstance(last_run, dict) or last_run.get("ok") or not wants_fix(goal):
        return ""
    detail = str(last_run.get("stderr") or last_run.get("error") or "").strip()
    line = "finish refused: the script failed. Patch the file and run_file again until it exits 0."
    if detail:
        line += "\n" + detail[:500]
    return line


def _one_edit_away(left: str, right: str) -> bool:
    if left == right or abs(len(left) - len(right)) > 1:
        return False
    if len(left) > len(right):
        left, right = right, left
    i = j = diffs = 0
    while i < len(left) and j < len(right):
        if left[i] == right[j]:
            i += 1
            j += 1
            continue
        diffs += 1
        if diffs > 1:
            return False
        if len(left) == len(right):
            i += 1
        j += 1
    if j < len(right) or i < len(left):
        diffs += 1
    return diffs == 1


def _adjacent_swap(left: str, right: str) -> bool:
    if len(left) != len(right) or len(left) < 4:
        return False
    diffs = [i for i, (a, b) in enumerate(zip(left, right)) if a != b]
    if len(diffs) != 2:
        return False
    i, j = diffs
    return j == i + 1 and left[i] == right[j] and left[j] == right[i]


def _repair_name_error(root: Path, stderr: str) -> str:
    """Replace one misspelled name when the file contains exactly one close identifier."""
    found = _NAME_ERR.search(stderr or "")
    if not found:
        return ""
    bad = found.group(1)
    base = root.resolve()
    files: list[Path] = []
    for match in re.finditer(r'File "([^"]+)"', stderr or ""):
        try:
            path = Path(match.group(1)).resolve()
            path.relative_to(base)
        except (OSError, ValueError):
            continue
        if path.suffix.lower() == ".py" and path.is_file() and path not in files:
            files.append(path)
    if not files:
        return ""
    names: set[str] = set()
    for path in files:
        try:
            names.update(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b", path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    names.discard(bad)
    close = [
        name
        for name in names
        if len(name) >= 4 and (_adjacent_swap(bad, name) or _one_edit_away(bad, name))
    ]
    if len(close) != 1:
        return ""
    good = close[0]
    target = files[-1]
    text = target.read_text(encoding="utf-8")
    replaced, count = re.subn(rf"\b{re.escape(bad)}\b", good, text, count=1)
    if count != 1:
        return ""
    rel = str(target.relative_to(base)).replace("\\", "/")
    payload = replaced.encode("utf-8")
    if os.linesep != "\n":
        payload = replaced.replace("\n", os.linesep).encode("utf-8")
    from coding_v2.patches import commit, stage
    from coding_v2.verify import live_verification_report

    try:
        expected = hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError:
        return ""
    staged = stage(base, rel, payload, expected, text_patch=True)
    if staged.get("status") != "staged":
        return ""
    report = live_verification_report(base, staged)
    done = commit(
        staged,
        live_write=True,
        digest=str(staged.get("new_hash") or ""),
        report=report,
    )
    if done.get("status") != "committed":
        return ""
    return f"Replaced `{bad}` with `{good}` in `{rel}`."


_TASK_FINGERPRINTS: dict[str, dict[str, int]] = {}


def failure_fingerprint(result: dict[str, Any]) -> str:
    """Command, exit code, and the first error line (or the stderr tail)."""
    command = str(result.get("display") or result.get("path") or "")
    code = result.get("returncode")
    text = str(result.get("stderr") or result.get("error") or "")
    line = ""
    for row in text.splitlines():
        stripped = row.strip()
        if "Error" in stripped:
            line = stripped
            break
    if not line:
        rows = [row.strip() for row in text.splitlines() if row.strip()]
        line = rows[-1] if rows else text[-180:]
    return f"{command}|{code}|{line}"


def _bound_task_id() -> str:
    try:
        from coding_v2.orchestrator import current_task

        task = current_task()
    except Exception:
        return ""
    return str(getattr(task, "id", "") or "")


def iterate_script(root: Path, rel: str, *, max_tries: int = 3, run_id: str | None = None) -> dict[str, Any]:
    """Run a project script. On a new failure, patch one close NameError and run again.

    The same fingerprint twice for one task stops the loop. That failure is not
    patched again. A different failure can still be tried, up to `max_tries`.
    """
    from coding_v2.commands import ScriptRequest, as_run_record, run_script

    base = Path(root)
    runs: list[dict[str, Any]] = []
    repairs: list[str] = []
    task_id = _bound_task_id()
    seen = _TASK_FINGERPRINTS.setdefault(task_id, {}) if task_id else {}
    repeated = False
    cap = max(1, max_tries)
    for index in range(cap):
        result = as_run_record(
            run_script(ScriptRequest(cwd=str(base), rel_path=rel, timeout_sec=45), run_id=run_id)
        )
        runs.append(result)
        if result.get("ok"):
            break
        fingerprint = failure_fingerprint(result)
        seen[fingerprint] = seen.get(fingerprint, 0) + 1
        if seen[fingerprint] >= 2:
            repeated = True
            break
        if index + 1 >= cap:
            break
        from coding_v2.orchestrator import admit_task_action, current_task

        if not admit_task_action("repair"):
            bound = current_task()
            if bound is not None and bound.view.outcome == "failed":
                repeated = True
            break
        note = _repair_name_error(base, f"{result.get('stderr') or ''}\n{result.get('error') or ''}")
        if not note:
            break
        repairs.append(note)
    outcome = "failed" if repeated else ""
    if repeated and task_id:
        try:
            from coding_v2.orchestrator import note_outcome

            note_outcome("failed")
        except Exception:
            pass
    return {"runs": runs, "repairs": repairs, "outcome": outcome, "repeated_failure": repeated}


_TERM_STDOUT = 700
_TERM_STDERR = 180


def terminal_record(result: dict[str, Any]) -> dict[str, Any]:
    """Compact run result for the coding terminal. Stays under the step-event size cap."""
    error = result.get("error")
    return {
        "terminal": True,
        "ok": bool(result.get("ok")),
        "display": str(result.get("display") or result.get("path") or "run")[:240],
        "stdout": str(result.get("stdout") or "")[:_TERM_STDOUT],
        "stderr": str(result.get("stderr") or "")[:_TERM_STDERR],
        "error": (str(error)[:240] if error else None),
        "returncode": result.get("returncode"),
        "runtime": result.get("runtime"),
    }


def terminal_from_tool(tool: str, result: dict[str, Any]) -> Optional[dict[str, Any]]:
    """A terminal line for run_file or a real test run. A folder with no suite stays quiet."""
    if tool == "run_file":
        return terminal_record(result)
    if tool != "run_tests":
        return None
    tests = result.get("tests") if isinstance(result.get("tests"), dict) else {}
    if tests.get("skipped"):
        return None
    passed = tests.get("passed")
    ok = bool(passed) if passed is not None else bool(result.get("ok"))
    return terminal_record(
        {
            "ok": ok,
            "display": "tests",
            "stdout": str(tests.get("stdout") or tests.get("summary") or ""),
            "stderr": str(tests.get("stderr") or ""),
            "error": tests.get("error"),
            "returncode": tests.get("returncode"),
            "runtime": "tests",
        }
    )


def terminal_runs_json(runs: list[dict[str, Any]]) -> str:
    from canonical_json import canonical_json

    return canonical_json({"terminal": True, "runs": [terminal_record(item) for item in runs[:6]]})


def format_script_run(result: dict[str, Any]) -> str:
    """Stdout of a project script, for the chat reply."""
    label = str(result.get("display") or result.get("path") or "script")
    stdout = str(result.get("stdout") or "").strip()
    stderr = str(result.get("stderr") or "").strip()
    if result.get("ok"):
        body = stdout or "(no output)"
        return f"Ran `{label}`.\n\n```\n{body[:4000]}\n```"
    detail = str(result.get("error") or stderr or "The script failed.")
    extra = ""
    blob = "\n".join(part for part in (stdout, stderr) if part)
    if blob:
        extra = f"\n\n```\n{blob[:4000]}\n```"
    return f"`{label}` failed: {detail}{extra}"


def mention_tokens(message: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _NAME.finditer(message or ""):
        token = match.group(0).replace("\\", "/").lstrip("./")
        key = token.casefold()
        if key in seen:
            continue
        seen.add(key)
        found.append(token)
    return found


def active_file_block(active: Optional[dict[str, Any]]) -> str:
    file = normalize_active_file(active)
    if not file:
        return ""
    state = "unsaved editor buffer" if file.get("dirty") else "saved"
    lines = [
        "Open editor file. This is the file in the middle window. Edit it when the user says this file or does not name another.",
        f"Path: {file['path']}",
        f"Kind: {file['kind']} ({state})",
    ]
    if file.get("truncated"):
        lines.append("The buffer below is truncated.")
    if file["kind"] == "image":
        lines.append("This is an image. read_file describes it. edit_image stamps text onto it.")
        if file.get("text"):
            lines.append(str(file["text"]))
    elif file.get("text"):
        lines.append("Buffer:")
        lines.append(str(file["text"]))
    selection = file.get("selection") if isinstance(file.get("selection"), dict) else None
    if selection and not selection.get("empty"):
        lines.append(
            f"Selection: lines {selection['start_line']}-{selection['end_line']}. "
            "Edit this span when the user says this, the selection, or does not name another place."
        )
        if selection.get("text"):
            lines.append(str(selection["text"]))
    elif selection:
        lines.append(f"Cursor: line {selection['start_line']}.")
    tabs = file.get("open_tabs") if isinstance(file.get("open_tabs"), list) else []
    if tabs:
        lines.append("Other open tabs. An unsaved tab is the text to edit, not the copy on disk.")
        for tab in tabs:
            state = "unsaved" if tab.get("dirty") else "saved"
            lines.append(f"- {tab['path']} ({tab.get('kind') or 'text'}, {state})")
            if tab.get("text"):
                lines.append(str(tab["text"])[:1500])
    return "\n".join(lines)


def locate_mentions(message: str, root: str | Path | None) -> list[dict[str, Any]]:
    """Path match, then grep, for every filename the user wrote."""
    tokens = mention_tokens(message)
    if not tokens:
        return []
    try:
        base = Path(root or "").expanduser().resolve()
    except OSError:
        return []
    if not base.is_dir():
        return []
    files = _walk(base)
    from tools.file_grep import grep_files

    hits: list[dict[str, Any]] = []
    for token in tokens:
        base_name = token.split("/")[-1]
        paths = [
            rel
            for rel in files
            if rel.casefold() == token.casefold() or rel.split("/")[-1].casefold() == base_name.casefold()
        ]
        needle = base_name if len(base_name) >= 3 else token
        snippets: list[str] = []
        via = "path" if paths else ""
        try:
            found = grep_files(base, Path(needle).stem if "." in needle else needle, max_results=6)
        except Exception:
            found = {}
        for match in (found.get("matches") or [])[:4]:
            abs_path = str(match.get("path") or "")
            try:
                rel = str(Path(abs_path).resolve().relative_to(base)).replace("\\", "/")
            except (OSError, ValueError):
                rel = Path(abs_path).name
            if rel.startswith(".prometheus/"):
                # Prometheus' own notes (architect proposals, plans) are not project code.
                continue
            if rel and rel not in paths:
                paths.append(rel)
                via = via or "grep"
            snippet = str(match.get("snippet") or "").strip()
            if snippet:
                snippets.append(f"{rel}:{match.get('line')}: {snippet[:160]}")
        if not paths:
            continue
        hits.append(
            {
                "token": token,
                "path": paths[0],
                "paths": paths[:8],
                "via": via or "grep",
                "snippets": snippets[:4],
            }
        )
    return hits


def harness_context(message: str, active: Any = None, root: str | Path | None = None) -> str:
    parts: list[str] = []
    file = normalize_active_file(active)
    opened = active_file_block(file)
    if opened:
        parts.append(opened)
    use_evidence = False
    try:
        from config import coding_engine_v2_enabled

        use_evidence = coding_engine_v2_enabled()
    except Exception:
        use_evidence = False
    if use_evidence:
        evidence = _evidence_block(message, root, file)
        if evidence:
            parts.append(evidence)
    else:
        mentions = locate_mentions(message, root)
        if mentions:
            lines = ["Mentioned files. Located by filename and grep. Read these, then edit the one the user asked to change."]
            for item in mentions:
                extra = ""
                if len(item["paths"]) > 1:
                    extra = " also " + ", ".join(item["paths"][1:4])
                lines.append(f"- {item['path']} ({item['via']}) from {item['token']}{extra}")
                lines.extend(f"  {snip}" for snip in item["snippets"])
            parts.append("\n".join(lines))
    if not parts:
        return ""
    return (
        "Coding harness:\n"
        + "\n\n".join(parts)
        + "\n\nEdit only when the user asked to change something. A question is read-only."
    )


def _buffer_specs(file: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dirty tabs the search must prefer, including a truncated open buffer."""
    if not file:
        return []
    specs: list[dict[str, Any]] = []
    if file.get("kind") != "image" and file.get("path"):
        specs.append(
            {
                "path": file["path"],
                "text": str(file.get("text") or ""),
                "dirty": bool(file.get("dirty")),
                "truncated": bool(file.get("truncated")),
            }
        )
    for tab in file.get("open_tabs") or []:
        if tab.get("kind") == "image" or not tab.get("path"):
            continue
        specs.append(
            {
                "path": tab["path"],
                "text": str(tab.get("text") or ""),
                "dirty": bool(tab.get("dirty")),
                "truncated": bool(tab.get("truncated")),
            }
        )
    return specs


def _evidence_block(message: str, root: str | Path | None, file: Optional[dict[str, Any]]) -> str:
    """Cite path, line span, and hash. Disk hits stay when the open buffer is short."""
    try:
        from coding_v2.search import evidence_for_message
    except Exception:
        return ""
    try:
        hits = evidence_for_message(root, message, buffers=_buffer_specs(file))
    except Exception:
        return ""
    if not hits:
        return ""
    open_rel = str((file or {}).get("path") or "").replace("\\", "/")
    lines = [
        "Mentioned files. Each hit is a path, a line span, and the SHA-256 of that file. "
        "The open editor buffer is the hint for the file already on screen."
    ]
    for hit in hits:
        lines.append(
            f"- {hit['path']} sha256={hit['sha256']} lines {hit['line_start']}-{hit['line_end']}"
        )
        snippet = str(hit.get("snippet") or "")
        if snippet and hit.get("path") != open_rel:
            lines.append(f"  {snippet}")
    return "\n".join(lines)


def _seed_text(workspace, path: str, text: str) -> None:
    if not path or not text:
        return
    try:
        workspace.write(path, text)
    except Exception:
        return


def seed_open_buffer(workspace, active: Any) -> None:
    """Dirty editor buffers are the text the patch must see, including other open tabs."""
    file = normalize_active_file(active)
    if not file:
        return
    if file.get("dirty") and file.get("kind") != "image" and file.get("text"):
        _seed_text(workspace, file["path"], file["text"])
    for tab in file.get("open_tabs") or []:
        if tab.get("dirty") and tab.get("kind") != "image" and tab.get("text"):
            _seed_text(workspace, tab["path"], tab["text"])


_QUOTED = re.compile(
    r"(?:replace|change)\s+([`'\"])(.+?)\1\s+(?:to|with)\s+([`'\"])(.+?)\3",
    re.IGNORECASE | re.DOTALL,
)
_SET = re.compile(r"\bset\s+([A-Za-z_][\w]*)\s+to\s+([^\s,;]+)", re.IGNORECASE)
_SWAP = re.compile(r"\b(?:change|replace)\s+(\S+)\s+(?:to|with)\s+(\S+)", re.IGNORECASE)
_STAMP = re.compile(
    r"\b(?:stamp|label)\s+([`'\"])(.+?)\1\s+(?:on|onto)\b|\b(?:stamp|label)\s+(\S+)\s+(?:on|onto)\b",
    re.IGNORECASE,
)
_TEXT_SUFFIXES = {
    ".py",
    ".pyi",
    ".md",
    ".txt",
    ".json",
    ".toml",
    ".yml",
    ".yaml",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".css",
    ".html",
    ".csv",
    ".rs",
    ".go",
    ".c",
    ".h",
    ".cpp",
    ".ipynb",
}


def parse_direct_edit(message: str) -> Optional[dict[str, str]]:
    """A concrete replace, assignment, or image stamp. Anything vaguer stays with the model."""
    text = (message or "").strip()
    if not text:
        return None
    stamp = _STAMP.search(text)
    if stamp:
        label = stamp.group(2) or stamp.group(3) or ""
        return {"kind": "stamp", "text": label.strip()}
    quoted = _QUOTED.search(text)
    if quoted:
        return {"kind": "replace", "old": quoted.group(2), "new": quoted.group(4)}
    assign = _SET.search(text)
    if assign:
        return {"kind": "assign", "name": assign.group(1), "value": assign.group(2).strip("`'\"")}
    swap = _SWAP.search(text)
    if swap:
        old, new = swap.group(1).strip("`'\""), swap.group(2).strip("`'\",.")
        if old.casefold() in {"the", "this", "that", "a", "an", "file", "it"}:
            return None
        if not re.search(r"[\d_.=]|[A-Za-z]\w*", old):
            return None
        return {"kind": "replace", "old": old, "new": new}
    return None


def locate_assignment(root: Path, name: str) -> list[str]:
    """Files where `name` is assigned. A prose mention of the word does not count."""
    ident = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z_][\w]*", ident):
        return []
    from tools.file_grep import grep_files

    try:
        found = grep_files(root, ident, max_results=40)
    except Exception:
        return []
    pattern = re.compile(rf"\b{re.escape(ident)}\s*=")
    hits: list[str] = []
    seen: set[str] = set()
    for match in found.get("matches") or []:
        abs_path = str(match.get("path") or "")
        try:
            rel = str(Path(abs_path).resolve().relative_to(root.resolve())).replace("\\", "/")
        except (OSError, ValueError):
            continue
        if not rel or rel in seen or Path(rel).suffix.lower() not in _TEXT_SUFFIXES:
            continue
        seen.add(rel)
        target = root / rel
        try:
            if target.stat().st_size > 200_000:
                continue
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if pattern.search(text):
            hits.append(rel)
    return hits


def direct_edit(
    message: str,
    root: str | Path | None,
    active: Any = None,
    *,
    write: bool = True,
) -> Optional[dict[str, Any]]:
    """Locate the named file (path match and grep) and apply one concrete edit."""
    spec = parse_direct_edit(message)
    if spec is None:
        return None
    if write:
        from agents.execution_policy import get_run_mode

        if str(get_run_mode() or "").strip().lower() == "draft":
            write = False
    try:
        base = Path(root or "").expanduser().resolve()
    except OSError:
        return None
    if not base.is_dir():
        return None
    chosen: list[tuple[str, str, list[str]]] = []
    seen: set[str] = set()
    for item in locate_mentions(message, base):
        rel = str(item.get("path") or "")
        if not rel or rel in seen:
            continue
        seen.add(rel)
        chosen.append((rel, str(item.get("via") or "path"), list(item.get("snippets") or [])))
    if not chosen and spec.get("kind") == "assign":
        hits = locate_assignment(base, spec.get("name") or "")
        opened = normalize_active_file(active)
        open_path = str(opened.get("path") or "") if opened else ""
        if len(hits) > 1 and open_path in hits:
            hits = [open_path]
        if len(hits) == 1:
            chosen.append((hits[0], "grep", []))
        elif len(hits) > 1:
            listed = ", ".join(hits[:6])
            return {
                "ok": False,
                "error": f"{spec.get('name')} is assigned in several files: {listed}. Name the file to edit.",
                "paths": hits[:6],
            }
    if not chosen:
        opened = normalize_active_file(active)
        rel = str(opened.get("path") or "") if opened else ""
        if rel:
            chosen.append((rel, "open editor", []))
    if not chosen:
        return {"ok": False, "error": "Name the file to edit, or open it in the editor."}
    opened = normalize_active_file(active)
    written: list[dict[str, Any]] = []
    errors: list[str] = []
    for rel, via, snippets in chosen:
        target = (base / rel).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            errors.append(f"{rel}: that path leaves the open folder.")
            continue
        if not target.is_file():
            errors.append(f"{rel}: file not found.")
            continue
        try:
            updated = _apply_spec(target, spec, _open_buffer(opened, rel))
        except (ValueError, UnicodeError) as exc:
            errors.append(f"{rel}: {exc}")
            continue
        previous_hash = ""
        new_hash = ""
        proposal = None
        commit_result = None
        if write:
            from tools.product_asks import resolved_decisions_reason

            reason = resolved_decisions_reason(rel, target, base)
            if reason:
                errors.append(f"{rel}: {reason}")
                continue
            from coding_v2.patches import commit, stage
            from coding_v2.verify import live_verification_report

            # coding_v2 commit requires a dirty buffer to match the staged
            # bytes (post-edit). Passing the pre-edit editor text always
            # conflicted. Binary/office payloads skip the buffer pin.
            buffer = None
            if opened and opened.get("dirty") and str(opened.get("path") or "") == rel:
                try:
                    post = updated.decode("utf-8")
                except UnicodeDecodeError:
                    post = None
                if post is not None:
                    buffer = {"path": rel, "text": post, "dirty": True}
            staged = stage(
                base,
                rel,
                updated,
                None,
                text_patch=spec.get("kind") != "stamp",
                buffer=buffer,
            )
            if staged.get("status") != "staged":
                errors.append(f"{rel}: {staged.get('status') or 'rejected'}")
                continue
            report = live_verification_report(base, staged)
            from coding_v2.orchestrator import current_task
            from coding_v2.verify import outcome_for_report

            task = current_task()
            attempt = None
            if task is not None:
                attempt = task.store.prepare_commit(task.id, str(staged.get("new_hash") or ""))
                task.refresh()
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
                buffer=buffer,
                task_id=task.id if task is not None else None,
                attempt_id=attempt,
            )
            if task is not None and attempt:
                task.view = task.store.observe_commit(
                    task.id,
                    attempt,
                    str(done.get("status") or ""),
                    str(staged.get("new_hash") or ""),
                    outcome=outcome_for_report(report),
                )
            if done.get("status") != "committed":
                errors.append(f"{rel}: {done.get('status') or 'failed'}")
                continue
            previous_hash = str(done.get("previous_hash") or "")
            new_hash = str(done.get("new_hash") or "")
            proposal = done.get("proposal")
            commit_result = done.get("commit_result")
        written.append(
            {
                "path": rel,
                "via": via,
                "bytes": len(updated),
                "snippets": snippets[:4],
                "previous_hash": previous_hash,
                "new_hash": new_hash,
                "proposal": proposal,
                "commit_result": commit_result,
            }
        )
    if not written:
        return {"ok": False, "error": errors[0] if errors else "Could not edit that file.", "errors": errors}
    return {
        "ok": True,
        "path": written[0]["path"],
        "paths": [item["path"] for item in written],
        "via": written[0]["via"],
        "kind": spec["kind"],
        "bytes": written[0]["bytes"],
        "snippets": written[0]["snippets"],
        "wrote": bool(write),
        "errors": errors,
        "previous_hash": written[0].get("previous_hash") or "",
        "new_hash": written[0].get("new_hash") or "",
        "proposal": written[0].get("proposal"),
        "commit_result": written[0].get("commit_result"),
        "outcome": "unverified" if write else "",
    }


def _open_buffer(opened: Optional[dict[str, Any]], rel: str) -> Optional[bytes]:
    """Unsaved middle-window text replaces the bytes on disk for this edit."""
    if not opened or opened.get("path") != rel or not opened.get("dirty") or opened.get("truncated"):
        return None
    if opened.get("kind") == "image":
        return None
    text = str(opened.get("text") or "")
    if not text:
        return None
    suffix = Path(rel).suffix.lower()
    if suffix in {".docx", ".pdf", ".pptx", ".xlsx"}:
        from tools.format_edit import write_rich_bytes

        return write_rich_bytes(suffix, text)
    if suffix not in _TEXT_SUFFIXES:
        return None
    return text.encode("utf-8")


def _apply_spec(target: Path, spec: dict[str, str], data: Optional[bytes] = None) -> bytes:
    from tools.format_edit import (
        _IMAGE_SUFFIXES,
        replace_docx_text,
        replace_pdf_text,
        replace_pptx_text,
        replace_xlsx_text,
        stamp_image,
    )

    if data is None:
        data = target.read_bytes()
    suffix = target.suffix.lower()
    if spec["kind"] == "stamp":
        if suffix not in _IMAGE_SUFFIXES:
            raise ValueError(f"{target.name} is not an image.")
        return stamp_image(data, spec.get("text") or "", suffix)
    old = spec.get("old") or ""
    new = spec.get("new") or ""
    if spec["kind"] == "assign":
        if suffix not in _TEXT_SUFFIXES:
            raise ValueError(f"Set a value in source or markdown, not in {target.name}.")
        text = data.decode("utf-8")
        name = spec["name"]
        value = spec["value"]
        pattern = re.compile(rf"({re.escape(name)}\s*=\s*)([^\s,)]+)")
        if not pattern.search(text):
            raise ValueError(f"{name} is not assigned in {target.name}.")
        return pattern.sub(lambda match: match.group(1) + value, text, count=1).encode("utf-8")
    if suffix == ".docx":
        return replace_docx_text(data, old, new)
    if suffix == ".pdf":
        return replace_pdf_text(data, old, new)
    if suffix == ".pptx":
        return replace_pptx_text(data, old, new)
    if suffix == ".xlsx":
        return replace_xlsx_text(data, old, new)
    if suffix in _IMAGE_SUFFIXES:
        raise ValueError(f"Stamp text onto {target.name} instead of replacing characters in the image.")
    if suffix not in _TEXT_SUFFIXES and b"\x00" in data[:8000]:
        raise ValueError(f"{target.name} is not a text file.")
    text = data.decode("utf-8")
    if old not in text:
        raise ValueError(f"Text not found in {target.name}: {old}")
    return text.replace(old, new, 1).encode("utf-8")


def _walk(root: Path) -> list[str]:
    out: list[str] = []
    from tools.workspace_io import walk_tree

    for dirpath, dirnames, filenames in walk_tree(root):
        dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS and not name.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            rel = os.path.relpath(os.path.join(dirpath, name), root).replace("\\", "/")
            out.append(rel)
            if len(out) >= 4000:
                return out
    return out
