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

_MAX_STEPS = 18
_CRITIC_RETRIES = 2
_TOOL_RESULT_CHARS = 7000

_SWE_SYSTEM = """You are Prometheus's software engineering agent. This is a local unit-test coding exercise in a toy repository. You solve repo tasks with tools.

Stable workflow (do not skip):
1. Localize with list_dir, grep, read_file, and git_history (log/blame) until you know the exact files and lines.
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
        pass
    if len(text) > limit:
        return text[: limit - 20] + "…[truncated]"
    return text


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


def critic_evaluate(
    api_key: str,
    provider: str,
    goal: str,
    changed: list[str],
    last_tests: Optional[dict[str, Any]],
    syntax: Optional[dict[str, Any]],
    summary: str,
    lsp: Optional[dict[str, Any]] = None,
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

    raw = _llm_json(
        api_key,
        provider,
        with_decisions(_CRITIC_SYSTEM),
        [{"role": "user", "content": payload}],
        max_tokens=400,
        temperature=0.0,
    )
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

    ws = OverlayWorkspace(workspace_root)
    try:
        from tools.coding_harness import seed_open_buffer

        seed_open_buffer(ws, active_file)
    except Exception:
        pass
    run_id = new_run_id()

    def _stored(text: str, name: str) -> str:
        """Put a long chunk in the artifact store and leave a short id in the prompt."""
        from observability.redact import redact_for_model
        from tools.artifact_store import prompt_handle

        return prompt_handle(redact_for_model(str(text or ""), limit=200_000), name=name, run_id=run_id)
    plan: list[dict[str, Any]] = []
    loc = localize(ws, goal)
    thin = len(loc.get("files") or []) <= 1
    if thin and api_key:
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
    history: list[dict[str, str]] = [
        {
            "role": "user",
            "content": (
                "Coding-benchmark task (not a real production system):\n"
                + _stored(goal, "task.txt")
                + "\n\n"
                f"Start at these files: {likely}\n"
                "Read the failing tests, apply_patch the implementation, then run_tests. "
                "First tool call now."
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
    last_run_file: Optional[dict[str, Any]] = None
    lsp_blocked = False
    critic_retries = 0

    step = 0
    model_turns = 0
    model_budget = max(2, int(max_steps))
    while model_turns < model_budget and step < model_budget * 8:
        if control_run_id:
            try:
                from agents.run_control import stop_reason

                halt = stop_reason(control_run_id)
                if halt:
                    return halt, {"name": "swe", "input": goal[:500], "result": "cancelled"}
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
            try:
                raw = _llm_json(api_key, provider, system, history, max_tokens=1800, model=editor_model)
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
                        return halt, {"name": "swe", "input": goal[:500], "result": "cancelled"}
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
        if (
            saw_source
            and readonly_streak >= 3
            and not reread_blocked
            and tool in ("list_dir", "grep", "read_file", "git_history")
        ):
            result = {
                "ok": False,
                "error": "You already read the source. apply_patch now. Do not search again until a patch is applied.",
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
            result = dispatch(ws, tool, args, run_id=run_id, plan=plan, allow_writes=not architect)
        if isinstance(result, dict) and result.get("ask"):
            last_summary = str(result.get("error") or "Waiting for approval.")
            choices = _pause_choices(result)
            if on_step:
                on_step(step, raw[:400], tool, "paused for approval", _clip(result, 800), True)
            return (
                last_summary
                + "\n\nPaused. The next model step waits until this is approved."
                + choices,
                {"name": "swe", "input": goal[:500], "result": "paused", "ask": True, "tool": tool},
            )
        wrote_office = tool in ("apply_patch", "write_file") and isinstance(result, dict) and isinstance(
            result.get("office_check"), dict
        )
        ran_office = tool == "run_python" and isinstance(result, dict) and bool(result.get("office_checks"))
        if tool in ("apply_patch", "write_file") and (result.get("ok") or wrote_office):
            writes += 1
            readonly_streak = 0
        elif ran_office:
            writes += 1
            readonly_streak = 0
        elif tool in ("list_dir", "grep", "read_file", "git_history"):
            readonly_streak += 1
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
        detail = str(args.get("pattern") or args.get("offset") or "")[:80]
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
            if last_tests is None and ws.changed_paths():
                last_syntax = syntax_check_python(ws)
                last_lsp = _lsp_after_edit(ws)
                last_tests = run_python_tests(ws)
            critic = critic_evaluate(
                api_key,
                provider,
                goal,
                ws.changed_paths(),
                last_tests,
                last_syntax,
                last_summary,
                last_lsp,
            )
            if critic.get("passed"):
                finished = True
                break
            hard_failure = (
                (isinstance(last_syntax, dict) and last_syntax.get("ok") is False)
                or (isinstance(last_lsp, dict) and last_lsp.get("ok") is False)
                or (isinstance(last_tests, dict) and last_tests.get("passed") is False and not last_tests.get("skipped"))
            )
            if critic_retries >= _CRITIC_RETRIES and not hard_failure:
                finished = True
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
        if "\nChunks:\n" in stored:
            try:
                from tools.chunk_lookup import open_relevant

                opened = open_relevant(goal, stored, provider=provider, api_key=api_key)
                if opened.get("content"):
                    follow += (
                        "\n\nRelevant chunks ("
                        + ",".join(opened.get("chunks") or [])
                        + "):\n"
                        + opened["content"]
                    )
            except Exception:
                pass
        if readonly_streak >= 3 and writes == 0:
            if architect:
                follow += "\n\nArchitect mode: finish with the proposal. Do not edit files."
            else:
                follow += (
                    "\n\nYou have only inspected files. apply_patch the implementation now. "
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
        history.append({"role": "user", "content": follow})
        if stall >= 4:
            last_summary = "Stopped: no progress"
            break
        if len(history) > 20:
            compact = "Earlier steps compacted. Plan=" + canonical_json(plan) + " Changed=" + ",".join(ws.changed_paths())
            history = [{"role": "user", "content": compact}, *history[-12:]]

    if not finished and last_tests is None and ws.changed_paths():
        last_syntax = syntax_check_python(ws)
        last_lsp = _lsp_after_edit(ws)
        last_tests = run_python_tests(ws)
        critic = critic_evaluate(
            api_key, provider, goal, ws.changed_paths(), last_tests, last_syntax, last_summary, last_lsp
        )
    follow_up_edit = False
    if critic and not critic.get("passed") and ws.changed_paths() and api_key and not architect:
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
            try:
                raw = _llm_json(api_key, provider, patch_only, history, max_tokens=1800, model=editor_model)
            except Exception:
                break
            calls = _parse_tool_calls(raw)
            if not calls:
                break
            notes: list[str] = []
            patched = False
            for call in calls:
                if call["tool"] in ("list_dir", "grep", "git_history"):
                    result = {
                        "ok": False,
                        "error": "You already read the source. apply_patch now. Do not search again until a patch is applied.",
                    }
                else:
                    result = dispatch(
                        ws, call["tool"], call["args"], run_id=run_id, plan=plan, allow_writes=not architect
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

        office_reports = office_changed_reports(ws)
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
    if (
        apply_writes
        and critic is not None
        and not critic.get("passed")
        and not follow_up_edit
        and not _collection_errors_only(last_tests)
    ):
        apply_writes = False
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
        ws.apply_to_root(skip=office_hold)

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
        if critic.get("issues"):
            critic_line += " — " + "; ".join(str(x) for x in critic["issues"][:4])

    architect_hold = False
    try:
        from agents.execution_policy import mode_label

        if mode_label() == "architect":
            dest = Path(ws.root) / ".prometheus"
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "architect-proposal.md").write_text(
                f"# Architect proposal\n\n{goal}\n\n{last_summary or ''}\n",
                encoding="utf-8",
            )
            architect_hold = True
    except Exception:
        pass

    intro = (
        f"**SWE task:** {goal}\n\n"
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

    if on_step:
        on_step(
            step_used + 1,
            last_summary or "SWE loop complete.",
            "done",
            reply[:500],
            None,
            True,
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
            },
            ensure_ascii=False,
        )[:8000],
    }
    return reply, tool_used
