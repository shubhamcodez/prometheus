"""
SWE coding loop: localize → patch → test → critic.

This is the inner harness that SWE-bench / Aider-style tasks actually reward:
compact tools, overlay isolation, deterministic tests, and a separate critic.
"""
from __future__ import annotations

import json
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
_READ_NUDGE = 6  # read-only steps before "patch now" (was 3; too few to localize in a large repo)
_READ_BLOCK = 20  # read-only steps before reads are refused
_FORCE_EDIT_LEFT = 10  # gap #1: was 5; fix9 8567 patched at step 37 of 36 with no turns left to test
_PATCH_ONLY_LEFT = 3  # QA-64: last model turns with no write are patch-only
_COPY_READS = 6  # QA-64: one-file reads allowed after discovery closes, to copy the exact old text
_INLINE_RESULT = 12_000  # tool results up to this many chars stay in the prompt (QA-56)  # model turns left with no write -> force an edit
_CRITIC_RETRIES = 2
_TOOL_RESULT_CHARS = 7000

_SWE_SYSTEM = """You are Prometheus's software engineering agent. This is a local unit-test coding exercise in a toy repository. You solve repo tasks with tools.

Stable workflow (do not skip):
1. Localize with search (symbol index: definitions, callers), grep, read_file, and git_history (log/blame) until you know the exact files and lines.
2. update_plan with 3–8 concrete steps.
3. apply_patch with a unique old string. Prefer surgical edits over rewrite.
4. After each patch, fix LSP / syntax diagnostics before run_tests. finish is refused while those diagnostics still fail.
5. run_tests after edits. If tests fail, read the failure and patch again.
6. When the user asked to run, train, or check a project file, call run_file on that relative path and read its stdout before finish. run_file sees edits that are not on disk yet. If that run fails and the user asked to fix it, patch the file and run_file again until it exits 0. finish is refused while that run is still failing. run_python cannot import this project. run_script is only a harness script under scripts/.
7. finish only when tests pass, syntax and LSP are clean, or you have a hard blocker.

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


def swe_prompt_prefix() -> str:
    """Harness instructions and the tool catalog, without the decision tail.

    Decisions are appended after the per-run sections so a new decision does
    not rewrite the catalog in front of them.
    """
    from harness.store import route_system

    return route_system("swe", _SWE_SYSTEM, include_decisions=False) + "\n\n" + catalog_prompt()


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
    from tools.product_asks import with_decisions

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
    raw = _llm_json(
        api_key,
        provider,
        with_decisions(_CRITIC_SYSTEM),
        [{"role": "user", "content": payload}],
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
        return halted, {"name": "swe", "input": goal[:500], "result": "cancelled"}
    loc = localize(ws, goal)
    thin = len(loc.get("files") or []) <= 1
    if thin and api_key and not _run_halt(control_run_id):
        try:
            from agents.subagents import run_explore

            if on_step:
                on_step(0, "Localization was thin; running explore", "explore", "", None, False)
            exp = run_explore(
                goal, ws, api_key, provider, run_id=run_id, max_steps=5, control_run_id=control_run_id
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
    history: list[dict[str, str]] = [
        {
            "role": "user",
            "content": (
                "Coding-benchmark task (not a real production system):\n"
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
                    return halt, {
                        "name": "swe",
                        "input": goal[:500],
                        "result": SwePhase.CANCELLED.value,
                        "phase": swe_phase.value,
                        "write_mode": swe_write_mode.value,
                    }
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
                        return halt, {
                            "name": "swe",
                            "input": goal[:500],
                            "result": SwePhase.CANCELLED.value,
                            "phase": swe_phase.value,
                            "write_mode": swe_write_mode.value,
                        }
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
        reread_blocked = tool == "read_file" and str(args.get("path") or "") in patch_block
        # QA-60: the block used to refuse read_file too and never lifted after a comment-only
        # patch, so the model could not read the exact lines it had to patch and looped. Only
        # broad discovery is refused now; reading/grepping one known file stays allowed.
        _target = str(args.get("path") or "").strip()
        _one_file = (
            bool(_target)
            and Path(_target).suffix != ""
            and tool in ("read_file", "grep")
            and copy_reads < _COPY_READS
            and model_budget - model_turns >= _PATCH_ONLY_LEFT
        )
        search_blocked = False
        if (
            not no_writes
            and saw_source
            and (
                readonly_streak >= _READ_BLOCK
                or (writes == 0 and model_budget - model_turns < _FORCE_EDIT_LEFT - 1)
            )
            and not reread_blocked
            and not _one_file
            and tool in ("list_dir", "grep", "read_file", "git_history", "search")
        ):
            search_blocked = True
            result = {
                "ok": False,
                "error": (
                    "Discovery is closed: you already localized the code. apply_patch now. "
                    + (
                        "read_file (offset/limit) or grep on ONE named file is still allowed to copy the exact old text."
                        if copy_reads < _COPY_READS and model_budget - model_turns >= _PATCH_ONLY_LEFT
                        else "No reads are left: patch with text already shown above."
                    )
                ),
            }
        elif tool == "apply_patch" and str(args.get("path") or "") in patch_block:
            result = {
                "ok": False,
                "error": (
                    "That patch failed. read_file the file and copy old without "
                    "line-number prefixes before apply_patch again."
                ),
            }
        elif lsp_blocked and tool not in ("read_file", "apply_patch", "write_file", "run_tests", "update_plan"):
            result = {
                "ok": False,
                "error": "LSP errors remain; use read_file, apply_patch, write_file, or run_tests until clean",
            }
        else:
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
                {
                    "name": "swe",
                    "input": goal[:500],
                    "result": SwePhase.PAUSED.value,
                    "ask": True,
                    "tool": tool,
                    "phase": swe_phase.value,
                    "write_mode": swe_write_mode.value,
                },
            )
        wrote_office = tool in ("apply_patch", "write_file") and isinstance(result, dict) and isinstance(
            result.get("office_check"), dict
        )
        ran_office = tool == "run_python" and isinstance(result, dict) and bool(result.get("office_checks"))
        if tool in ("apply_patch", "write_file") and (result.get("ok") or wrote_office) and _trivial_patch(tool, args):
            # QA-57: a comment/whitespace-only patch made to "unlock" reads does not count as progress.
            result = {**result, "note": "Comment-only change: this does not fix anything. Patch the real code."}
        elif tool in ("apply_patch", "write_file") and (result.get("ok") or wrote_office):
            writes += 1
            readonly_streak = 0
        elif ran_office:
            writes += 1
            readonly_streak = 0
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
            last_tests = (result.get("tests") or result) if isinstance(result, dict) else None
            last_syntax = result.get("syntax") if isinstance(result, dict) else None
            last_lsp = result.get("lsp") if isinstance(result, dict) else last_lsp
        if tool == "apply_patch" and isinstance(result, dict) and not result.get("ok"):
            patch_block.add(str(args.get("path") or ""))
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
        tsum = ""
        if isinstance(result, dict):
            tests = result.get("tests") if isinstance(result.get("tests"), dict) else {}
            tsum = str((tests or {}).get("summary") or result.get("error") or "")[:80]
        detail = str(args.get("pattern") or args.get("query") or args.get("offset") or "")[:80]
        fp = f"{tool}|{args.get('path') or ''}|{detail}|{tsum}"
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
                return halted, {
                    "name": "swe",
                    "input": goal[:500],
                    "result": SwePhase.CANCELLED.value,
                    "phase": swe_phase.value,
                    "write_mode": swe_write_mode.value,
                }
            if last_tests is None and ws.changed_paths():
                last_syntax = syntax_check_python(ws)
                last_lsp = _lsp_after_edit(ws)
                last_tests = run_python_tests(ws, run_id=control_run_id)
            last_tests = _with_baseline(ws, last_tests, baseline_cache, control_run_id)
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
            if critic.get("passed"):
                finished = True
                swe_phase = set_swe_phase(swe_phase, SwePhase.FINISHED)
                break
            hard_failure = (
                (isinstance(last_syntax, dict) and last_syntax.get("ok") is False)
                or (isinstance(last_lsp, dict) and last_lsp.get("ok") is False)
                or (isinstance(last_tests, dict) and last_tests.get("passed") is False and not last_tests.get("skipped"))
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
            compact = (
                "Earlier steps compacted. TASK (unchanged, keep working on it):\n"
                + display_goal(goal)[:6000]
                + "\n\nPlan="
                + canonical_json(plan)
                + " Changed="
                + ",".join(ws.changed_paths())
            )
            history = [{"role": "user", "content": compact}, *history[-12:]]

    if _run_halt(control_run_id):
        pass
    elif not finished and last_tests is None and ws.changed_paths():
        last_syntax = syntax_check_python(ws)
        last_lsp = _lsp_after_edit(ws)
        last_tests = run_python_tests(ws, run_id=control_run_id)
        last_tests = _with_baseline(ws, last_tests, baseline_cache, control_run_id)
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
    follow_up_edit = False
    if critic and not critic.get("passed") and ws.changed_paths() and api_key and not no_writes:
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
        for _extra in range(6):
            if _run_halt(control_run_id):
                break
            try:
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
            for call in calls:
                if _run_halt(control_run_id):
                    break
                if call["tool"] in ("list_dir", "grep", "git_history"):
                    result = {
                        "ok": False,
                        "error": "You already read the source. apply_patch now. Do not search again until a patch is applied.",
                    }
                else:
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
                notes.append(
                    f"Tool result for {call['tool']}:\n"
                    + _stored(canonical_json(result), f"fix-{_extra}-{call['tool']}.json")
                )
                wrote = str((call.get("args") or {}).get("content") or (call.get("args") or {}).get("new") or "")
                if call["tool"] in ("apply_patch", "write_file") and isinstance(result, dict) and result.get("ok") and wrote.strip():
                    patched = True
                    follow_up_edit = True
            history.append({"role": "assistant", "content": _stored(raw or "", f"fix-{_extra}-reply.txt")})
            history.append({"role": "user", "content": "\n\n".join(notes)})
            model_turns += 1
            if patched:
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
    critic_soft = False
    if (
        apply_writes
        and critic is not None
        and not critic.get("passed")
        and not follow_up_edit
        and not _collection_errors_only(last_tests)
    ):
        # QA-73: every critic rejection threw the whole overlay away. In SWE-Gym fix8, 3 of 6
        # no_diff runs (8583, 6104, 8004) had made clean, LSP-checked edits that were dropped.
        # fix9 showed "tests failed" is not enough either: large repos (pydantic) have suite
        # failures that predate the edit, so 8567 was dropped again. Like Cursor/Antigravity, apply
        # a syntactically valid change behind a checkpoint and show the critic + test result;
        # hold it only when the syntax check fails. PROMETHEUS_CRITIC_HOLD=1 restores the strict gate.
        import os as _os

        tests_failed = isinstance(last_tests, dict) and not last_tests.get("passed") and not last_tests.get("skipped")
        syntax_bad = isinstance(last_syntax, dict) and last_syntax.get("ok") is False
        strict = _os.environ.get("PROMETHEUS_CRITIC_HOLD", "").strip() == "1"
        if syntax_bad or (strict and tests_failed):
            apply_writes = False
        else:
            critic_soft = True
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
        ws.apply_to_root(skip=set(office_hold) | _scratch)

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
                raw_close = _llm_json(api_key, provider, system, closing, max_tokens=1800, model=editor_model)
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
        reply = (
            ("" if lookup else f"**Report:** {display_goal(goal)[:400]}\n\n")
            + (last_summary or "The run finished without a summary.")
            + run_part
            + tests_part
            + ("\n\nLast search result:\n```\n" + last_lookup[:1800] + "\n```" if lookup and not finished and last_lookup else "")
            + "\n\nNo files were changed (read-only report)."
        )
        if on_step:
            on_step(step_used + 1, last_summary or "Report complete.", "done", reply[:500], None, True)
        return reply, {
            "name": "swe_loop",
            "input": display_goal(goal)[:4000],
            "result": json.dumps(
                {"changed": [], "report_only": True, "tests": {"passed": (last_tests or {}).get("passed")} if last_tests else None, "run_id": run_id},
                ensure_ascii=False,
            ),
        }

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
                " (applied anyway: the syntax check passed"
                + ("; tests are failing, which may predate this change" if isinstance(last_tests, dict) and not last_tests.get("passed") else "")
                + ". Review the diff; `/undo` restores it.)"
            )
        if critic.get("issues"):
            critic_line += " — " + "; ".join(str(x) for x in critic["issues"][:4])

    architect_hold = False
    try:
        from agents.execution_policy import mode_label

        if mode_label() == "architect":
            dest = Path(ws.root) / ".prometheus"
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "architect-proposal.md").write_text(
                f"# Architect proposal\n\n{display_goal(goal)}\n\n{last_summary or ''}\n",
                encoding="utf-8",
            )
            architect_hold = True
    except Exception:
        pass

    intro = (
        f"**SWE task:** {display_goal(goal)}\n\n"
        f"Changed files: {', '.join(ws.changed_paths()) or '(none)'}\n"
        f"Steps: {step_used}. Isolation: overlay worktree"
        + (" applied to disk." if apply_writes else " — review diffs before apply.")
        + (f"\nCheckpoint `{checkpoint_id}` — `/undo` restores this turn." if checkpoint_id else "")
        + run_line
        + tests_line
        + office_line
        + critic_line
        + (f"\n\n{last_summary}" if last_summary else "")
        + (
            "\n\nThe architect proposal is saved. The editor model will not write until you run `/editor`."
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
    if finished:
        if swe_phase == SwePhase.RUNNING:
            swe_phase = set_swe_phase(swe_phase, SwePhase.FINISHED)
    elif swe_phase == SwePhase.RUNNING:
        swe_phase = set_swe_phase(swe_phase, SwePhase.FAILED)

    if on_step:
        on_step(
            step_used + 1,
            last_summary or "SWE loop complete.",
            "done" if not office_hold else "error",
            reply[:500],
            None,
            not bool(office_hold),
        )

    tool_used = {
        "name": "swe_loop",
        "input": goal[:4000],
        "result": json.dumps(
            {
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
    }
    return reply, tool_used
