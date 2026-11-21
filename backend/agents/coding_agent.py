"""Coding agent: LLM writes code for the goal, runs it in the sandbox, returns output (no GUI)."""
from __future__ import annotations

import json
import os
import re
from typing import Callable, Optional

from agents.models import chat_completion_limit_kwargs, get_llm_client, should_omit_temperature
from canonical_json import canonical_json
from observability.redact import redact_for_model
from tools.skills import display_goal
from tools.python_sandbox import extract_javascript_fences, extract_python_fences
from tools.sandbox_markdown import redact_sandbox_result_dict, redact_image_stdout, stdout_to_markdown_body

_MAX_PROJECT_CONTEXT_CHARS = 20_000
_MIN_CTX_FOR_WORKSPACE_PROPOSE = 80

_CODING_GEN_SYSTEM = """You are Prometheus's coding agent. The user gave a task that should be solved by code running in the coding sandbox—not by clicking the desktop.

**Role vs finance agent:** The finance agent fetches market **data** and short factual/market commentary. **You** run **code**: statistics, transforms, simulations, and **plots**. If they want charts, regressions, correlations, backtests, or custom analysis on prices/returns, do it here with numpy/pandas/matplotlib/yfinance as needed. Those tasks stay on **Python**.

If a **project repository snapshot** is included, use it to answer questions about that codebase or to mirror its patterns in your script. You still cannot open files on disk—only use what appears in the snapshot.

Output ONLY a JSON object, no markdown fences:
  {"language": "python" | "javascript", "code": "<source>"}

`language` may be omitted; it defaults to python.

Rules for the code:
- **python** (default): restricted worker. Use this for plots, numeric analysis, pandas, and yfinance.
- **javascript**: Node, with filesystem access limited to a scratch directory, no network, and no child processes. Print with console.log. Do not use javascript for charts or market data.
- Any other language is rejected by the runner.
- **Python imports** (stdlib + sandbox): math, json, itertools, functools, collections, statistics, datetime, decimal, fractions, string, random, re, operator, copy, io, base64, csv, hashlib, typing, warnings, plus **numpy**, **pandas**, **matplotlib**, **yfinance** and their usual dependencies (already whitelisted).
- **Office files:** `docx`, `pptx`, and `openpyxl` are allowlisted. Save `name.docx`, `name.pptx`, or `name.xlsx` in the working directory. Do not import `os`, `subprocess`, `socket`, or `fitz`. If `office_checks` says `ok` is false, fix the file. `render: skipped` means soffice did not render it.
- **Matplotlib:** call `import matplotlib; matplotlib.use("Agg")` before `pyplot`. To show a chart in the chat UI, save PNG to bytes and print **exactly one line**: `PROMETHEUS_IMAGE_PNG:` + base64 (no newlines inside), e.g. `print("PROMETHEUS_IMAGE_PNG:" + base64.b64encode(buf.getvalue()).decode())`. You may print other text before/after on separate lines; those appear as monospace. Raw single-line PNG base64 (starts with `iVBOR`) is also detected.
- **HTML/SVG/Mermaid preview:** print `PROMETHEUS_PREVIEW_HTML:<markup>`, `PROMETHEUS_PREVIEW_SVG:<markup>`, or `PROMETHEUS_PREVIEW_MERMAID:graph TD; A --> B` on one line (or a ```html / ```svg / ```mermaid fence). The UI shows a sandboxed live preview.
- **yfinance:** OK for pulling `Ticker(...).history(...)` or `fast_info` inside your analysis script when the task needs live series.
- Python: no `open()`, no `os`/`sys`/`subprocess`, no `input()`. Print with `print()`. JavaScript: print with `console.log`.
- Keep code focused; prefer small readable steps.

Example for "factorial of 10":
{"language": "python", "code": "import math\\nprint(math.factorial(10))"}
"""


def _coding_system() -> str:
    from harness.store import route_system

    return route_system("coding", _CODING_GEN_SYSTEM, include_decisions=False)


def coding_system(goal: str, root: str | None = None) -> str:
    """Sandbox instructions and the matching skill, then the decision tail."""
    from tools.product_asks import with_decisions

    system_prompt = _coding_system()
    try:
        from tools.skills import skills_for_prompt

        skill_block = skills_for_prompt(goal, root or None)
        if skill_block:
            system_prompt += "\n\n" + skill_block[:3500]
    except Exception:
        pass
    return with_decisions(system_prompt)

def coding_linked_project_note() -> str:
    """Sandbox note for a linked folder. The outside-write line follows the sandbox freeze."""
    from tools.coding_scope import outside_write_clause

    legacy = "File changes belong inside this folder unless the user names another location."
    chosen = outside_write_clause(legacy)
    if chosen == legacy:
        outside = legacy
    else:
        outside = "File changes belong inside this folder. " + chosen
    return (
        "**Linked project folder:** The snapshot below lists real paths and file bodies from the user's open folder (read-only to you).\n"
        "Sandbox code **cannot** modify those files on disk. "
        + outside
        + " When they ask you to fix, implement, or refactor **project** code, "
        "still output runnable JSON `{\"language\":\"python\",\"code\":\"...\"}` here for any analysis or helpers; a dedicated step will emit full updated "
        "files for their UI diff/apply flow—do not try to put file contents inside JSON.\n"
    )


def _likely_repo_edit_without_sandbox(goal: str) -> bool:
    """
    Heuristic: task is primarily editing/linking project files, without requiring sandbox plots/compute as the main ask.
    When True, we skip Python execution and go straight to workspace file proposals from the snapshot.
    """
    g = (goal or "").lower().strip()
    if not g:
        return False
    if g.startswith(("what is ", "what are ", "explain ", "describe ", "summarize ", "overview ", "list ")):
        if not any(x in g for x in ("fix", "bug", "change", "update", "implement", "refactor", "add ", "remove ")):
            return False
    analysis_first = (
        "plot ",
        "chart",
        "graph ",
        "histogram",
        "yfinance",
        "correlation",
        "simulate",
        "run a backtest",
        "dataframe",
        "numpy ",
        "matplotlib",
    )
    path_touch = any(
        x in g
        for x in (
            ".tsx",
            ".jsx",
            ".ts",
            ".js",
            ".mjs",
            ".cjs",
            ".py",
            ".css",
            ".scss",
            ".html",
            ".json",
            "src/",
            "app/",
            "components/",
            "pages/",
            "lib/",
            "backend/",
            "frontend/",
            "folder ",
            "repository",
            "codebase",
            "readme",
            "dockerfile",
            "package.json",
            "pyproject.toml",
        )
    )
    repo_signals = (
        "fix ",
        "bug",
        "refactor",
        "add ",
        "remove ",
        "delete ",
        "change ",
        "update ",
        "edit ",
        "modify ",
        "rename ",
        "create file",
        "new file",
        "file ",
        "component",
        "hook",
        "eslint",
        "typescript",
        "broken",
        "doesn't work",
        "does not work",
        "not working",
        "error in",
    )
    implement_touch = "implement" in g and (
        path_touch or "project" in g or "feature" in g or "file" in g or "component" in g or "ui" in g or "api" in g
    )
    has_repo = any(s in g for s in repo_signals) or implement_touch
    has_heavy_analysis = sum(1 for s in analysis_first if s in g) >= 2 and not has_repo
    if has_heavy_analysis:
        return False
    if any(s in g for s in analysis_first) and not has_repo:
        return False
    pure_algo = any(x in g for x in ("factorial", "fibonacci", "leetcode", "sorting algorithm", "binary search"))
    if pure_algo and not path_touch:
        return False
    return has_repo and (
        path_touch
        or implement_touch
        or any(s in g for s in ("fix ", "bug", "broken", "error", "refactor", "update ", "edit ", "add "))
    )


def fit_coding_messages(
    messages: list[dict] | None,
    *,
    provider: str,
    inference_plan: dict | None = None,
) -> list[dict]:
    """Clip a local or NPU coding chat so the text fits beside reply headroom.

    The first user message keeps its task at the front. Later follow-ups are
    dropped oldest-first, then clipped. A cut ends with ``[truncated]``.
    Cloud and an unreliable plan return the same list. A passed plan does not
    call ``inference_budget``.
    """
    if (provider or "").strip().lower() not in {"local", "npu"}:
        return messages or []
    if not messages:
        return messages or []
    from memory.task_brief import local_context_tokens
    from memory.tokens import clip_to_tokens, estimate_tokens

    window = local_context_tokens(inference_plan)
    if window <= 0:
        return messages
    budget = window - (window // 4)
    work = [dict(item) for item in messages]

    def total() -> int:
        return sum(estimate_tokens(str(item.get("content") or "")) for item in work)

    if total() <= budget:
        return messages
    first_user = next((i for i, item in enumerate(work) if item.get("role") == "user"), None)
    while total() > budget and len(work) > (2 if first_user == 1 else 1):
        drop_at = 2 if first_user == 1 and len(work) > 3 else len(work) - 1
        if drop_at <= (first_user or 0):
            break
        if len(work) <= drop_at:
            break
        # Drop the oldest follow-up, never the system or the first user message.
        if first_user == 1 and len(work) > 3:
            work.pop(2)
        else:
            break
    if total() <= budget:
        return work
    # Clip from the last message backward, leaving the first user task at the front.
    for index in range(len(work) - 1, -1, -1):
        if total() <= budget:
            break
        if index == 0 and work[0].get("role") == "system":
            continue
        content = str(work[index].get("content") or "")
        others = total() - estimate_tokens(content)
        room = budget - others
        if room < 32:
            room = 32
        work[index]["content"] = clip_to_tokens(content, room, suffix="\n[truncated]")
        if total() <= budget:
            break
    return work


def _propose_workspace_file_fences(
    goal: str,
    project_context: str,
    agent_reply: str,
    api_key: str,
    provider: str,
    run_id: Optional[str] = None,
) -> str:
    """
    LLM pass: emit ```prometheus-file:...``` blocks with full file bodies. Caller strips fences for chat and sends file_edits to UI.
    """
    ctx = (project_context or "").strip()
    if len(ctx) < _MIN_CTX_FOR_WORKSPACE_PROPOSE:
        return ""
    if run_id:
        try:
            from agents.run_control import stop_reason

            if stop_reason(run_id):
                return ""
        except Exception:
            pass
    mod = get_llm_client(provider)
    client = mod._client(api_key)
    model = getattr(mod, "CHAT_MODEL", "gpt-4o")
    from tools.coding_scope import outside_write_clause

    folder_rule = outside_write_clause(
        "Write outside that folder only when the user names the other location."
    )
    system = (
        "You are Prometheus's **workspace file writer**. The user has a project folder open in the app. You receive a markdown "
        "snapshot that lists relative paths and the current contents of many text files (excerpts may be truncated).\n\n"
        "**Job:** Produce the **actual file updates** the user asked for—not suggestions in prose. You must emit the "
        "**complete new text** for every file you change so the app can show a line diff and the user can apply it "
        "to their disk.\n\n"
        "**How to output updates (required format):**\n"
        "- For each file you modify or create, output one markdown fence.\n"
        "- **Opening line** is exactly: ```prometheus-file:relative/path/from/project/root.ext (then newline). Use forward slashes only.\n"
        "- Next lines: the **entire** file content after your edits (not a patch, not a snippet—full file).\n"
        "- **Closing line**: ``` (three backticks) alone.\n\n"
        "**Rules:**\n"
        "- Prefer paths that **already appear** in the snapshot. If the user asks for a **new** file, pick a sensible path "
        "next to related files, inside the open folder. " + folder_rule + "\n"
        "- If the snapshot shows only part of a file, **reconstruct** a consistent full file: keep unchanged regions as they "
        "appear in the snapshot and integrate edits; do not leave placeholders like TODO unless the user asked for them.\n"
        "- Small, purely informational questions about the repo with **no** requested code change → reply exactly: NO_EDITS\n"
        "- Tasks that are **only** Python/math/plots with no repo edit → NO_EDITS\n"
        "- Otherwise, when the user wants code/files fixed or added in their project, you **must** output prometheus-file blocks.\n\n"
        "Do not wrap prometheus-file fences inside another outer code fence. No prose before or after the fences except NO_EDITS."
    )
    try:
        from tools.coding_scope import scope_prompt_line

        folder_line = scope_prompt_line()
        if folder_line:
            system += "\n\n" + folder_line
    except Exception:
        pass
    user = (
        f"## User task (do this in the repo)\n{goal[:4000]}\n\n"
        f"## Repository snapshot (paths + file bodies; use as source of truth)\n{ctx[:20000]}\n\n"
        "## Context from the coding agent turn (may include sandbox output or a short summary)\n"
        f"{(agent_reply or '')[:12000]}\n\n"
        "Output NO_EDITS or only ```prometheus-file:...``` fences as specified."
    )
    create_kw: dict = {
        "model": model,
        "messages": fit_coding_messages(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            provider=provider,
        ),
        **chat_completion_limit_kwargs(provider, model, 24000),
    }
    if not should_omit_temperature(provider, model):
        create_kw["temperature"] = 0.1
    try:
        resp = client.chat.completions.create(**create_kw)
        raw = (resp.choices[0].message.content or "").strip()
    except Exception:
        return ""
    if run_id:
        try:
            from agents.run_control import charge_model_call

            if charge_model_call(run_id, user[:4000], raw or ""):
                return ""
        except Exception:
            pass
    if not raw or raw.upper() == "NO_EDITS" or raw.split("\n", 1)[0].strip().upper() == "NO_EDITS":
        return ""
    return "\n\n" + raw


def _workspace_proposals_append(
    goal: str,
    ctx_full: str,
    reply_so_far: str,
    api_key: str,
    provider: str,
    on_step: Optional[Callable] = None,
    *,
    notify_step_index: int = 2,
    run_id: Optional[str] = None,
) -> str:
    """Notify UI, run workspace proposal LLM, return markdown to append (may be empty)."""
    if len(ctx_full) < _MIN_CTX_FOR_WORKSPACE_PROPOSE:
        return ""
    if on_step:
        on_step(
            notify_step_index,
            "Preparing proposed file updates from your project snapshot…",
            "workspace_edits",
            "The model reads paths and bodies from the snapshot and emits full files for the diff panel.",
            None,
            False,
            screenshot_base64=None,
        )
    return _propose_workspace_file_fences(goal, ctx_full, reply_so_far, api_key, provider, run_id=run_id)


def _parse_code_from_llm(raw: str) -> Optional[tuple[str, str]]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    try:
        obj = json.loads(text)
        c = obj.get("code")
        if isinstance(c, str) and c.strip():
            lang = obj.get("language") or "python"
            if not isinstance(lang, str) or not lang.strip():
                lang = "python"
            return lang.strip().lower(), c.strip()
    except json.JSONDecodeError:
        pass
    blocks = extract_python_fences(raw or "")
    if blocks:
        return "python", "\n\n".join(blocks).strip()
    scripts = extract_javascript_fences(raw or "")
    if scripts:
        return "javascript", "\n\n".join(scripts).strip()
    return None


_NAMED_DIR = re.compile(r"(?<![\w])((?:[A-Za-z]:[\\/]|\\\\|/)[^\s\"'`<>|*?]+)")


def named_repo_root(user_goal: str, current_root: str = "") -> str:
    """QA-52: an absolute folder named in the prompt ("In the repo D:\\X, fix ...") wins over the linked one.

    Returns the folder (or the git root above a named file) when it exists and is not inside
    current_root; otherwise "".
    """
    from pathlib import Path

    cur = None
    if current_root:
        try:
            cur = Path(current_root).resolve()
        except OSError:
            cur = None
    for raw in _NAMED_DIR.findall(user_goal or ""):
        cand = raw.rstrip(".,;:)]}'\"")
        if os.name == "nt" and cand.startswith("/") and not cand.startswith("//"):
            continue
        try:
            p = Path(cand).expanduser()
            if not p.exists():
                continue
            p = p.resolve()
        except OSError:
            continue
        if p.is_file():
            top = next((a for a in [p.parent, *p.parents] if (a / ".git").exists()), None)
            if top is None:
                continue
            p = top
        if not p.is_dir() or p.parent == p:
            continue
        if cur is not None:
            try:
                p.relative_to(cur)
                continue  # already inside the linked folder
            except ValueError:
                pass
        return str(p)
    return ""


def _swe_workspace_root(explicit: Optional[str] = None) -> str:
    raw = (explicit or "").strip()
    if raw:
        from pathlib import Path

        p = Path(raw).expanduser()
        if p.is_dir():
            return str(p.resolve())
    try:
        from config import get_workspace_root

        linked = (get_workspace_root() or "").strip()
        if linked:
            from pathlib import Path

            p = Path(linked).expanduser()
            if p.is_dir():
                return str(p.resolve())
    except Exception:
        pass
    return ""


_SNIPPET_RUN = re.compile(r"\b(run|execute|evaluate|exec)\b[^\n]{0,60}?\b(this|the following|below|snippet|code|python|script|javascript|js)\b")
_SNIPPET_CODE = re.compile(r"```|(^|\n|:\s)\s*(def |class |import |from \w+ import |print\(|for \w+ in |console\.log\()")
_SNIPPET_FILE = re.compile(r"(?<![\w.])[\w./\\-]+\.(py|ipynb|js|mjs|cjs|ts|tsx|jsx|sh|ps1|toml|json|csv|md)\b")


def _inline_snippet_run(user_goal: str) -> bool:
    """The user pasted code and asked to run it: sandbox, never a repo patch (QA-15)."""
    text = user_goal or ""
    head = text[:240].lower()
    if not _SNIPPET_RUN.search(head) or not _SNIPPET_CODE.search(text):
        return False
    if any(word in head for word in ("fix ", "edit ", "change ", "refactor", "patch ", "implement ")):
        return False
    low = text.lower()
    # QA-72: a bug report that quotes "I run the following code" and asks to fix the repo
    # (SWE-Gym 6126) went to the sandbox and only re-ran the snippet.
    if any(cue in low for cue in ("fix this in the repo", "in the repository", "in this repo", "fix the bug", "regression")):
        return False
    return not _SNIPPET_FILE.search(low)


def _use_swe_loop(goal: str, workspace_root: str, project_context: str) -> bool:
    """Linked folder + edit/work intent → SWE. Plots/Q&A stay on the sandbox/chat path."""
    if not workspace_root:
        return False
    g = (goal or "").lower().strip()
    if not g:
        return False
    sandbox_first = (
        "in the sandbox",
        "plot ",
        "chart",
        "histogram",
        "yfinance",
        "matplotlib",
        "dataframe",
        "numpy ",
        "simulate",
        "run a backtest",
        "correlation",
    )
    if any(s in g for s in sandbox_first) and not _likely_repo_edit_without_sandbox(goal):
        return False
    if _likely_repo_edit_without_sandbox(goal):
        return True
    qa = g.startswith(("what is ", "what are ", "explain ", "describe ", "summarize ", "overview ", "why "))
    if qa and not any(x in g for x in ("fix", "bug", "change", "update", "implement", "refactor", "add ", "remove ", "edit ")):
        return False
    return True


def _sandbox_did_not_start(result: dict) -> bool:
    """True when the sandbox process never started. A finished snippet is not this."""
    if str(result.get("containment") or "") == "blocked":
        return True
    err = str(result.get("error") or "").lower()
    return any(
        phrase in err
        for phrase in (
            "was not started",
            "could not be armed",
            "could not be started",
            "could not be lowered",
            "sandbox is off",
        )
    )


def _coding_completion(*, executed: bool, verified: bool, verification: str) -> dict:
    """Same completion fields the SWE loop puts on its result object."""
    if verified:
        completion = "verified"
    elif executed:
        completion = "executed"
    else:
        completion = "attempted"
    return {
        "attempted": True,
        "executed": executed,
        "verified": verified,
        "completion": completion,
        "verification": verification,
    }


def run_coding_agent(
    goal: str,
    on_step: Optional[Callable] = None,
    api_key: Optional[str] = None,
    provider: str = "openai",
    *,
    project_context: Optional[str] = None,
    workspace_root: Optional[str] = None,
    apply_writes: bool = False,
    run_id: Optional[str] = None,
    coding_mode: bool = False,
    active_file: Optional[dict] = None,
) -> tuple[str, dict]:
    """
    Repo tasks: localize → patch → test → critic (overlay worktree).
    Compute/plot tasks: generate Python → sandbox → optional one retry.
    Returns (reply_text, tool_used for chat log / UI).
    """
    if api_key is None:
        from config import get_llm_api_key

        api_key = get_llm_api_key()

    if run_id:
        try:
            from agents.run_control import stop_reason

            halt = stop_reason(run_id)
            if halt:
                return halt, {}
        except Exception:
            pass

    goal = (goal or "").strip()
    if not goal:
        return "No task provided.", {}

    user_goal = goal
    chat_id = ""
    try:
        from agents.run_control import current_chat_id

        chat_id = (current_chat_id() or "").strip()
    except Exception:
        chat_id = ""
    if chat_id:
        from coding_v2.orchestrator import has_open_coding_task, queue_follow_up

        if has_open_coding_task(chat_id):
            queued = queue_follow_up(chat_id, user_goal)
            return (
                "That follow-up is queued until the current coding task finishes.",
                {
                    "name": "coding_harness",
                    "outcome": "unverified",
                    "verified": False,
                    "follow_ups": queued,
                },
            )
    from agents.execution_policy import get_run_mode
    from coding_v2.policy import begin_coding_turn

    # Mode decides the policy. Clipping the message and snapshot happens after.
    policy, goal, ctx_full = begin_coding_turn(get_run_mode(), goal, project_context or "")
    clipped_goal = goal

    root = _swe_workspace_root(workspace_root)
    retarget_note = ""
    named = named_repo_root(user_goal, root)
    if named:
        retarget_note = (
            f"_Working in `{named}`, the folder named in your request"
            + (f" (the linked folder is `{root}`; use `/cd` to switch it permanently)._\n\n" if root else "._\n\n")
        )
        root = named
    from agents.execution_policy import harness_script_scope, harness_write_scope

    # Coding desktop may direct-edit the open folder and run named scripts even
    # in Ask (composer writes stay mode-gated; SWE apply still needs Agent).
    harness_live = bool(coding_mode) and bool(root)
    may_write = harness_live
    swe_live = harness_live and bool(policy.modify_live_repo)
    task = None
    task_token = None
    blocked_script = False

    def _ensure_task() -> None:
        """Open the chat's coding task once. A later snippet joins this same record."""
        nonlocal task, task_token
        if task is not None:
            return
        try:
            from config import coding_engine_v2_enabled

            if not coding_engine_v2_enabled() or not root:
                return
            from coding_v2.orchestrator import bind_task, start_turn

            task = start_turn(user_goal, str(root), chat_id=chat_id, policy=policy)
            task.view = task.store.transition(
                task.id,
                "CLASSIFIED",
                attempt_id="classify",
                expected_seq=task.view.seq,
            )
            task.view = task.store.transition(
                task.id,
                "AUTHORIZED",
                attempt_id="authorize",
                expected_seq=task.view.seq,
            )
            task_token = bind_task(task)
        except Exception:
            task = None
            task_token = None

    if coding_mode and root:
        _ensure_task()
    try:
        from tools.coding_harness import harness_context

        prefix = harness_context(user_goal, active_file, root or None)
    except Exception:
        prefix = ""
    if task is not None:
        try:
            task.refresh()
        except Exception:
            pass
    if prefix:
        goal = prefix + "\n\nUser request:\n" + goal
    if coding_mode and ctx_full:
        try:
            from config import coding_engine_v2_enabled

            if coding_engine_v2_enabled():
                from coding_v2.search import omit_snapshot_file_body
                from tools.coding_harness import normalize_active_file

                opened = normalize_active_file(active_file)
                rel = str((opened or {}).get("path") or "")
                if rel:
                    ctx_full = omit_snapshot_file_body(ctx_full, rel)
        except Exception:
            pass

    def _attach_turn_contract(tool: dict) -> dict:
        """Record the turn's spec. A candidate is present only after a commit."""
        from coding_v2.contracts import Candidate, TaskSpec

        out = dict(tool or {})
        spec = TaskSpec(
            goal=(clipped_goal or user_goal)[:4000],
            requested_mode=str(policy.mode),
            live_write=bool(policy.modify_live_repo),
        )
        out["task_spec"] = spec.model_dump()
        result = out.get("commit_result") or {}
        proposal = out.get("proposal") or {}
        edits = proposal.get("edits") or []
        if result.get("status") == "committed" and edits:
            edit = edits[0]
            out["candidate"] = Candidate(
                path=str(edit.get("path") or ""),
                id=str(proposal.get("id") or (task.id if task is not None else "")),
                snapshot_id=str(proposal.get("snapshot_id") or ""),
                digest=str(edit.get("write_hash") or ""),
            ).model_dump()
        return out

    def _end_task() -> None:
        if task is None:
            return
        try:
            from coding_v2.orchestrator import _TERMINAL

            task.refresh()
            if task.view.state not in _TERMINAL:
                if blocked_script:
                    task.store.block(task.id)
                else:
                    task.store.finish_without_commit(task.id)
        finally:
            from coding_v2.orchestrator import reset_task

            reset_task(task_token)

    def _payload(tool: dict) -> dict:
        """Attach the task outcome word. A conflict is never reported as verified."""
        _end_task()
        out = dict(tool or {})
        if task is None:
            return out
        try:
            from config import coding_engine_v2_enabled

            if not coding_engine_v2_enabled():
                return out
        except Exception:
            return out
        try:
            task.refresh()
        except Exception:
            out["outcome"] = "unverified"
            out["verified"] = False
            return _attach_turn_contract(out)
        recorded = str(getattr(task.view, "outcome", "") or "")
        state = str(task.view.state or "")
        if state == "CONFLICT" or recorded == "conflict":
            word = "conflict"
        elif state == "BLOCKED" or recorded == "blocked":
            word = "blocked"
        elif state == "CANCELLED" or recorded == "cancelled":
            word = "cancelled"
        elif state == "FAILED" or recorded == "failed":
            word = "failed"
        elif state == "COMPLETED" and recorded == "verified":
            word = "verified"
        else:
            word = "unverified"
        out["outcome"] = word
        if word != "verified":
            out["verified"] = False
        try:
            out["task_id"] = task.id
            out["events"] = task.store.events(task.id)
        except Exception:
            out["task_id"] = task.id
            out["events"] = []
        return _attach_turn_contract(out)

    if coding_mode and root:
        from pathlib import Path

        from tools.coding_harness import (
            direct_edit,
            format_script_run,
            iterate_script,
            scripts_to_run,
            terminal_record,
            terminal_runs_json,
            wants_fix,
        )
        targets = scripts_to_run(user_goal, active_file)
        fixing = wants_fix(user_goal)
        with harness_write_scope(may_write):
            edited = direct_edit(user_goal, root, active_file, write=may_write)
        runs: list[dict] = []
        repairs: list[str] = []
        if targets and not (edited and not edited.get("ok")):
            if run_id:
                try:
                    from agents.run_control import stop_reason

                    halt = stop_reason(run_id)
                except Exception:
                    halt = None
                if halt:
                    return halt, _payload({})
            for rel in targets:
                # iterate_script writes the project file. Ask, Plan, Architect, and
                # Draft may run the script, but they must not get that repair —
                # only Agent (modify_live_repo) may iterate. Always wrap the run
                # so Ask host_exec is allowed for the named script only.
                allow_repair = fixing and may_write and bool(policy.modify_live_repo)
                with harness_script_scope(True):
                    if allow_repair:
                        outcome = iterate_script(Path(root), rel, run_id=run_id)
                        runs.extend(outcome.get("runs") or [])
                        repairs.extend(outcome.get("repairs") or [])
                    else:
                        from coding_v2.commands import ScriptRequest, as_run_record, run_script

                        ran = run_script(
                            ScriptRequest(cwd=str(root), rel_path=rel, timeout_sec=45),
                            run_id=run_id,
                        )
                        if ran.status == "blocked":
                            blocked_script = True
                        runs.append(as_run_record(ran))
        run_names = {Path(rel).name.casefold() for rel in targets}
        if edited and edited.get("ok") and edited.get("wrote"):
            paths = edited.get("paths") or [edited.get("path") or ""]
            listed = ", ".join(f"`{path}`" for path in paths)
            reply = (
                f"Edited {listed} ({edited.get('via') or 'path'}). "
                "The change is written to the open folder.\n\n"
                "Located the file with a path match and grep, then applied the edit."
            )
            missed = [
                str(item)
                for item in (edited.get("errors") or [])
                if not any(name in str(item).casefold() for name in run_names)
            ]
            if missed:
                reply += "\n\nSkipped: " + "; ".join(missed)
            if repairs:
                reply += "\n\n" + "\n".join(repairs)
            if runs:
                reply += "\n\n" + "\n\n".join(format_script_run(item) for item in runs)
            still_failing = bool(runs) and any(not item.get("ok") for item in runs)
            if still_failing and fixing and api_key:
                goal = (
                    goal
                    + "\n\nThe script failed. Patch it and call run_file until it exits 0.\n"
                    + reply
                )
            else:
                if on_step:
                    on_step(
                        1,
                        reply[:500],
                        "edit",
                        "run" if runs else "edit",
                        terminal_runs_json(runs) if runs else None,
                        True,
                        screenshot_base64=None,
                    )
                ran_ok = bool(runs) and all(item.get("ok") for item in runs)
                word = str(edited.get("outcome") or "unverified")
                payload = {
                    "name": "coding_harness",
                    "input": user_goal[:500],
                    "result": ", ".join(paths),
                    "outcome": word,
                    **_coding_completion(
                        executed=True,
                        verified=word == "verified" and not still_failing,
                        verification="script_ok" if ran_ok and not still_failing else ("script_failed" if runs else "direct_edit"),
                    ),
                }
                if runs:
                    payload["runs"] = [terminal_record(item) for item in runs]
                if edited.get("proposal"):
                    payload["proposal"] = edited.get("proposal")
                if edited.get("commit_result"):
                    payload["commit_result"] = edited.get("commit_result")
                return reply, _payload(payload)
        if edited and not edited.get("ok"):
            reply = str(edited.get("error") or "Could not edit that file.")
            return reply, _payload({
                "name": "coding_harness",
                "input": user_goal[:500],
                "result": reply,
                **_coding_completion(executed=False, verified=False, verification="edit_failed"),
            })
        if runs:
            reply = "\n\n".join(format_script_run(item) for item in runs)
            if repairs:
                reply = "\n".join(repairs) + "\n\n" + reply
            still_failing = any(not item.get("ok") for item in runs)
            from tools.coding_harness import report_only_goal

            if report_only_goal(user_goal) and api_key and not fixing:
                # Terminal analysis: the script ran; let the read-only SWE pass explain it.
                goal = goal + "\n\nThe script already ran in the terminal. Its output:\n" + reply
            elif still_failing and fixing and api_key:
                goal = (
                    goal
                    + "\n\nThe script failed. Patch it and call run_file until it exits 0.\n"
                    + reply
                )
            else:
                if on_step:
                    on_step(1, reply[:500], "run", "run", terminal_runs_json(runs), True, screenshot_base64=None)
                ran = ", ".join(str(item.get("path") or "") for item in runs)
                ran_ok = all(item.get("ok") for item in runs)
                return reply, _payload({
                    "name": "coding_harness",
                    "input": user_goal[:500],
                    "result": ran,
                    "runs": [terminal_record(item) for item in runs],
                    **_coding_completion(
                        executed=True,
                        verified=ran_ok and not still_failing,
                        verification="script_ok" if ran_ok and not still_failing else "script_failed",
                    ),
                })
    from agents.lifecycles.coding import CodingRoute, classify_coding_route

    # Route on the user's own words. The harness prefix says "edit the one the user asked to
    # change" and lists grep hits, which made every request look like a repo edit (QA-23).
    coding_route = classify_coding_route(
        snippet=_inline_snippet_run(user_goal),
        swe=_use_swe_loop(user_goal, root, ctx_full),
        workspace_propose=len(ctx_full) > 100 and _likely_repo_edit_without_sandbox(user_goal),
    )
    if coding_route == CodingRoute.SNIPPET:
        from tools.python_sandbox import extract_javascript_fences, extract_python_fences

        py_blocks = extract_python_fences(user_goal)
        js_blocks = [] if py_blocks else extract_javascript_fences(user_goal)
        if py_blocks:
            language, code = "python", "\n\n".join(py_blocks)
        elif js_blocks:
            language, code = "javascript", "\n\n".join(js_blocks)
        else:
            language, code = "", ""
        _ensure_task()
        if not code:
            return "No snippet to run.", _payload({
                "name": "python_sandbox",
                "input": user_goal[:500],
                "outcome": "unverified",
                **_coding_completion(executed=False, verified=False, verification="no_code"),
            })
        from coding_v2.orchestrator import admit_task_action

        if not admit_task_action("run_script"):
            return "The task budget was exceeded.", _payload({
                "name": "python_sandbox",
                "input": code[:500],
                "outcome": "failed",
                **_coding_completion(executed=False, verified=False, verification="budget"),
            })
        from tools.code_exec import run_sandboxed_code

        result = run_sandboxed_code(language, code, timeout_sec=45.0, run_id=run_id)
        if _sandbox_did_not_start(result):
            blocked_script = True
            word = "blocked"
            verification = "sandbox_blocked"
            reply = "The sandbox did not start, so the snippet was not run."
        else:
            word = "unverified"
            verification = "sandbox_ran" if result.get("ok") else "sandbox_failed"
            printed = (result.get("stdout") or "").strip()
            reply = "The snippet ran in the sandbox.\n\n" + (printed or str(result.get("error") or ""))
        snippet_tool = {
            "name": "python_sandbox",
            "input": code[:4000],
            "result": (result.get("stdout") or result.get("error") or "")[:2000],
            "outcome": word,
            **_coding_completion(executed=word != "blocked", verified=False, verification=verification),
        }
        if word != "blocked" and result.get("ok"):
            try:
                from cross_modal.product_wire import attach_preview_candidate_to_tool

                snippet_tool = attach_preview_candidate_to_tool(
                    snippet_tool,
                    task_id=(run_id or "coding"),
                    run_id=run_id or "",
                    stdout=(result.get("stdout") or ""),
                )
            except Exception:
                pass
        return reply, _payload(snippet_tool)
    if coding_route == CodingRoute.SWE:
        from agents.swe_loop import run_swe_loop

        with harness_write_scope(swe_live):
            reply, tool_used = run_swe_loop(
                goal,
                root,
                on_step=on_step,
                api_key=api_key,
                provider=provider,
                apply_writes=apply_writes or swe_live,
                project_context=ctx_full,
                control_run_id=run_id,
                active_file=active_file,
            )
            return retarget_note + (reply or ""), _payload(tool_used or {})

    if coding_route == CodingRoute.WORKSPACE_PROPOSE:
        plan = (
            "Plan:\n"
            "  1. Use the repository snapshot (from the user's currently open folder) to find paths and current file bodies.\n"
            "  2. Emit **complete updated files** as prometheus-file markdown fences for the in-app diff and apply flow.\n"
            "  3. Skip the Python sandbox—this task does not require executed analysis code.\n"
        )
        if on_step:
            on_step(0, plan, "plan", plan, None, False, screenshot_base64=None)
        intro = (
            f"**Coding task:** {goal}\n\n"
            "Generating **concrete file updates** from your linked project. When proposals appear, use "
            "**Review file changes** to preview diffs and **apply** them to your folder.\n\n"
        )
        extra = _workspace_proposals_append(
            goal, ctx_full, intro, api_key, provider, on_step, notify_step_index=1, run_id=run_id
        )
        reply = intro + (
            extra
            if extra
            else "_No file proposals were returned. Name the path, paste the error, or describe the change more specifically._\n"
        )
        if on_step:
            on_step(
                2,
                "Workspace proposals ready." if extra else "No automatic proposals.",
                "done",
                reply[:500] + ("…" if len(reply) > 500 else ""),
                None,
                True,
                screenshot_base64=None,
            )
        return reply, _payload({
            "name": "workspace_file_proposal",
            "input": goal[:4000],
            "result": "prometheus-file proposals" if extra else "NO_EDITS",
            **_coding_completion(
                executed=bool(extra),
                verified=False,
                verification="proposal" if extra else "no_edits",
            ),
        })

    mod = get_llm_client(provider)
    client = mod._client(api_key)
    model = getattr(mod, "CHAT_MODEL", "gpt-4o")

    plan = (
        "Plan:\n"
        "  1. Interpret the task as computation, data analysis, or visualization (sandbox).\n"
        "  2. Generate Python for plots and numeric work, or JavaScript when the task is JavaScript.\n"
        "  3. Execute in the coding sandbox and return stdout.\n"
        "  4. If a project snapshot is linked, a follow-up step proposes full-file updates for the diff UI.\n"
    )
    if on_step:
        on_step(0, plan, "plan", plan, None, False, screenshot_base64=None)

    user_msg = f"Task:\n{goal}\n\n"
    if ctx_full:
        user_msg += (
            f"Project repository snapshot (read-only; your code cannot open these paths):\n{ctx_full}\n\n"
            f"{coding_linked_project_note().strip()}\n\n"
        )
    user_msg += 'Output ONLY JSON: {"language":"python","code":"..."}'
    system_prompt = coding_system(goal, root or None)

    def call_llm(follow_ups: Optional[list[dict]] = None) -> str:
        messages: list[dict] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
        ]
        if follow_ups:
            messages.extend(follow_ups)
        messages = fit_coding_messages(messages, provider=provider)
        create_kw: dict = {
            "model": model,
            "messages": messages,
            **chat_completion_limit_kwargs(provider, model, 2500),
        }
        if not should_omit_temperature(provider, model):
            create_kw["temperature"] = 0.2
        resp = client.chat.completions.create(**create_kw)
        return (resp.choices[0].message.content or "").strip()

    def _stopped() -> Optional[str]:
        rid = run_id
        if not rid:
            try:
                from agents.run_control import current_run_id

                rid = current_run_id()
            except Exception:
                rid = None
        if not rid:
            return None
        try:
            from agents.run_control import stop_reason

            return stop_reason(rid)
        except Exception:
            return None

    raw = call_llm()
    if run_id:
        try:
            from agents.run_control import charge_model_call

            halt = charge_model_call(run_id, user_msg[:4000], raw or "")
            if halt:
                return halt, _payload({})
        except Exception:
            pass
    parsed = _parse_code_from_llm(raw)
    if not parsed:
        halt = _stopped()
        if halt:
            return halt, _payload({})
        raw_retry = call_llm(
            [
                {"role": "assistant", "content": (raw or "")[:1500]},
                {
                    "role": "user",
                    "content": (
                        "That did not include runnable code. "
                        'Output ONLY JSON: {"language":"python"|"javascript","code":"..."}.'
                    ),
                },
            ]
        )
        if run_id:
            try:
                from agents.run_control import charge_model_call

                halt = charge_model_call(run_id, "code retry", raw_retry or "")
                if halt:
                    return halt, _payload({})
            except Exception:
                pass
        parsed = _parse_code_from_llm(raw_retry)
        if parsed:
            raw = raw_retry
    if not parsed:
        reply = (
            f"Coding task (goal: {display_goal(goal)}).\n\n"
            "I could not extract valid sandbox code from the model output. Raw response (truncated):\n"
            f"{raw[:1500]}"
        )
        tool_used = {
            "name": "python_sandbox",
            "input": goal[:500],
            "result": raw[:2000],
            **_coding_completion(executed=False, verified=False, verification="no_code"),
        }
        extra = ""
        if len(ctx_full) >= _MIN_CTX_FOR_WORKSPACE_PROPOSE:
            extra = _workspace_proposals_append(
                goal, ctx_full, reply, api_key, provider, on_step, notify_step_index=1, run_id=run_id
            )
        if extra:
            reply = reply + extra
            tool_used["workspace_proposals"] = "appended"
        err_step = 2 if len(ctx_full) >= _MIN_CTX_FOR_WORKSPACE_PROPOSE else 1
        if on_step:
            on_step(err_step, "Parse failed", "error", raw[:200], None, True, screenshot_base64=None)
        return reply, _payload(tool_used)

    language, code = parsed
    if on_step:
        on_step(
            1,
            f"Generated {language}; executing in sandbox.",
            "sandbox",
            code[:500] + ("…" if len(code) > 500 else ""),
            None,
            False,
            screenshot_base64=None,
        )

    halt = _stopped()
    if halt:
        return halt, _payload({})

    import shutil
    import tempfile
    from pathlib import Path

    from tools.code_exec import run_sandboxed_code

    _ensure_task()
    from coding_v2.orchestrator import admit_task_action

    if not admit_task_action("run_script"):
        return "The task budget was exceeded.", _payload({
            "name": "python_sandbox",
            "input": code[:500],
            "outcome": "failed",
            **_coding_completion(executed=False, verified=False, verification="budget"),
        })

    office_dir = Path(tempfile.mkdtemp(prefix="prometheus-office-"))
    result = run_sandboxed_code(language, code, timeout_sec=45.0, run_id=run_id, office_dest=office_dir)
    if _sandbox_did_not_start(result):
        blocked_script = True
        shutil.rmtree(office_dir, ignore_errors=True)
        return "The sandbox did not start.", _payload({
            "name": "python_sandbox",
            "input": code[:4000],
            "result": str(result.get("error") or ""),
            "outcome": "blocked",
            **_coding_completion(executed=False, verified=False, verification="sandbox_blocked"),
        })
    if not result.get("ok"):
        halt = _stopped()
        if halt:
            shutil.rmtree(office_dir, ignore_errors=True)
            return halt, _payload({})
        fix_msg = (
            "Your previous code failed in the sandbox. Fix it.\n\n"
            f"Language was: {language}\n"
            f"Code was:\n```\n{code[:3000]}\n```\n\n"
            f"Sandbox result:\n{redact_for_model(canonical_json(redact_sandbox_result_dict(result)), 4000)}\n\n"
            'Output ONLY JSON: {"language":"python"|"javascript","code":"..."}.'
        )
        raw2 = call_llm(
            [
                {"role": "assistant", "content": raw[:8000]},
                {"role": "user", "content": fix_msg},
            ]
        )
        if run_id:
            try:
                from agents.run_control import charge_model_call

                halt = charge_model_call(run_id, fix_msg[:4000], raw2 or "")
                if halt:
                    shutil.rmtree(office_dir, ignore_errors=True)
                    return halt, _payload({})
            except Exception:
                pass
        parsed2 = _parse_code_from_llm(raw2)
        if parsed2:
            halt = _stopped()
            if halt:
                shutil.rmtree(office_dir, ignore_errors=True)
                return halt, _payload({})
            language, code = parsed2
            if not admit_task_action("run_script"):
                shutil.rmtree(office_dir, ignore_errors=True)
                return "The task budget was exceeded.", _payload({
                    "name": "python_sandbox",
                    "input": code[:500],
                    "outcome": "failed",
                    **_coding_completion(executed=False, verified=False, verification="budget"),
                })
            for child in office_dir.iterdir():
                if child.is_file():
                    child.unlink()
            result = run_sandboxed_code(language, code, timeout_sec=45.0, run_id=run_id, office_dest=office_dir)
            if _sandbox_did_not_start(result):
                blocked_script = True

    tool_used = {
        "name": "python_sandbox",
        "input": code[:4000] + ("…" if len(code) > 4000 else ""),
        "result": json.dumps(redact_sandbox_result_dict(result), ensure_ascii=False)[:8000],
    }

    stdout = (result.get("stdout") or "").strip()
    stderr = (result.get("stderr") or "").strip()
    office_failed = any(
        isinstance(item, dict) and item.get("ok") is False
        for item in (result.get("office_checks") or [])
    )
    if result.get("ok"):
        body = "**Sandbox output:**\n\n" + stdout_to_markdown_body(stdout)
        if stderr:
            body += f"\n\n**stderr:**\n```\n{stderr}\n```"
        if language == "python":
            note = "_Executed in the restricted Python sandbox (no desktop automation)._"
        else:
            note = "_Executed with Node in the coding sandbox (directory jail, no network, no child processes)._"
        reply = f"Coding task (goal: {display_goal(goal)}).\n\n{body}\n\n{note}"
        extra = ""
        if len(ctx_full) >= _MIN_CTX_FOR_WORKSPACE_PROPOSE:
            extra = _workspace_proposals_append(
                goal, ctx_full, reply, api_key, provider, on_step, notify_step_index=2, run_id=run_id
            )
        if extra:
            reply = reply + extra
        if on_step:
            _preview = redact_image_stdout(stdout)
            done_idx = 3 if len(ctx_full) >= _MIN_CTX_FOR_WORKSPACE_PROPOSE else 2
            on_step(
                done_idx,
                (
                    "Sandbox ran, but the office check failed."
                    if office_failed
                    else "Sandbox run succeeded."
                    + (" Proposed project file updates were added—check the file review panel." if extra else "")
                ),
                "done" if not office_failed else "error",
                _preview[:300] + ("…" if len(_preview) > 300 else ""),
                _preview[:1200] + ("…" if len(_preview) > 1200 else ""),
                not office_failed,
                screenshot_base64=None,
            )
    else:
        err = result.get("error") or "unknown error"
        tb = (result.get("traceback") or "")[:2000]
        reply = (
            f"Coding task (goal: {display_goal(goal)}).\n\n"
            f"Sandbox run failed: **{err}**\n\n"
            f"```\n{tb}\n```"
        )
        extra = ""
        if len(ctx_full) >= _MIN_CTX_FOR_WORKSPACE_PROPOSE:
            extra = _workspace_proposals_append(
                goal, ctx_full, reply, api_key, provider, on_step, notify_step_index=2, run_id=run_id
            )
        if extra:
            reply = reply + extra
        if on_step:
            done_idx = 3 if len(ctx_full) >= _MIN_CTX_FOR_WORKSPACE_PROPOSE else 2
            on_step(
                done_idx,
                (
                    "Sandbox ran, but the office check failed."
                    if office_failed
                    else f"Sandbox failed: {err}"
                    + (
                        " — file-change proposals were still generated from the snapshot when possible."
                        if extra
                        else ""
                    )
                ),
                "error",
                err,
                None,
                not office_failed,
                screenshot_base64=None,
            )

    office_note = ""
    checks = result.get("office_checks") if isinstance(result, dict) else None
    if checks:
        kept = {"saved": [], "blocked": False, "reason": ""}
        if result.get("ok"):
            from tools.office_check import keep_passing_office_files

            kept = keep_passing_office_files(office_dir, root, checks)
        office_note = "\n\n**Office check:**\n```\n" + json.dumps(checks, ensure_ascii=False)[:2000] + "\n```"
        if kept.get("saved"):
            office_note += "\n\nSaved " + ", ".join(kept["saved"]) + "."
        elif kept.get("blocked"):
            office_note += "\n\nThe check finished and the file was not written: " + str(kept.get("reason") or "")
        elif not result.get("ok"):
            office_note += "\n\nThe run is not done until this check passes."
    shutil.rmtree(office_dir, ignore_errors=True)
    if office_note:
        reply += office_note
    # A sandbox exit is not a baseline check of a project candidate.
    if blocked_script:
        verification = "sandbox_blocked"
        word = "blocked"
    elif office_failed:
        verification = "office_failed"
        word = "unverified"
    elif result.get("ok"):
        verification = "sandbox_exit_0"
        word = "unverified"
    else:
        verification = "sandbox_failed"
        word = "unverified"
    tool_used["outcome"] = word
    tool_used.update(_coding_completion(executed=not blocked_script, verified=False, verification=verification))
    # S3 product wire: stamp preview candidate when sandbox emitted live-preview markup.
    try:
        from cross_modal.product_wire import attach_preview_candidate_to_tool

        tool_used = attach_preview_candidate_to_tool(
            tool_used,
            task_id=(run_id or "coding"),
            run_id=run_id or "",
            stdout=stdout if result.get("ok") else "",
        )
    except Exception:
        pass

    return reply, _payload(tool_used)
