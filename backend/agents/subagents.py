"""Subagents for context isolation: explore (read-only) and evaluate (critic)."""
from __future__ import annotations

from typing import Any, Optional

from agents.swe_loop import _llm_json, critic_evaluate, fit_swe_messages
from agents.swe_tools import catalog_prompt, dispatch
from tools.overlay_workspace import OverlayWorkspace

_EXPLORE_PREAMBLE = """You are Prometheus's read-only explore subagent.
Find the files and functions that matter. Do not edit.
Tools allowed: list_dir, grep, read_file, write_note, finish.
Output ONLY JSON: {"tool":"...","args":{}}
When you know the localization, finish with a summary of files, suspected cause, and test command.

"""


def explore_system() -> str:
    """Explore instructions, the current catalog, then the decision tail.

    Decisions stay after the reusable prefix so a new decision does not
    rewrite the tool list in front of them.
    """
    from harness.store import _cached_text, active_root, route_system, safe_join
    from tools.product_asks import with_decisions

    text = route_system("explore", _EXPLORE_PREAMBLE, include_decisions=False)
    text += "\n\n" + catalog_prompt()
    try:
        note = (_cached_text(safe_join(active_root(), "subagents/explore/AGENT.md")) or "")[:2500]
    except Exception:
        note = ""
    if note.strip():
        text += "\n\nHARNESS SUBAGENT:\n" + note.strip()
    return with_decisions(text)


def _trim_explore_history(history: list[dict], files: list[str]) -> list[dict]:
    """Keep the goal and the latest tool results. Older file dumps leave the prompt."""
    keep = 6
    if len(history) <= 1 + keep:
        return history
    note = "Earlier tool output was dropped."
    if files:
        note += " Files already seen: " + ", ".join(files[:8])
    goal = str(history[0].get("content") or "")
    return [{"role": "user", "content": goal + "\n\n" + note}, *history[-keep:]]


def run_explore(
    goal: str,
    workspace: OverlayWorkspace,
    api_key: str,
    provider: str,
    *,
    run_id: str,
    max_steps: int = 8,
    control_run_id: str | None = None,
    chat_id: str = "",
    inference_plan: dict | None = None,
) -> dict[str, Any]:
    system = explore_system()
    cid = (chat_id or "").strip()
    if cid and "TASK STATE (canonical brief" not in (goal or ""):
        try:
            from memory.task_brief import is_empty_brief, render_task_brief

            brief = render_task_brief(cid, max_chars=1200)
            if brief and not is_empty_brief(brief):
                system = system + "\n\n" + brief.strip()
        except Exception:
            pass
    history = [{"role": "user", "content": f"Explore this repo for:\n{goal}\nFirst tool call now."}]
    plan: list[dict[str, Any]] = []
    summary = ""
    files: list[str] = []
    for _ in range(max_steps):
        if control_run_id:
            try:
                from agents.run_control import stop_reason

                if stop_reason(control_run_id):
                    break
            except Exception:
                pass
        # Char trim stays on `history`. This fit is the copy the model sees.
        # Cloud and an unreliable plan come back unchanged.
        fitted = fit_swe_messages(
            history,
            provider=provider,
            system=system,
            inference_plan=inference_plan,
        )
        raw = _llm_json(api_key, provider, system, fitted, max_tokens=900)
        if control_run_id:
            from agents.run_control import add_tokens, estimate_tokens, stop_reason

            prior = history[-1].get("content") if history else ""
            add_tokens(
                control_run_id,
                estimate_tokens(str(prior)[:4000]),
                estimate_tokens(raw or ""),
            )
            if stop_reason(control_run_id):
                break
        from agents.swe_loop import _parse_tool_call, _clip

        call = _parse_tool_call(raw)
        if not call:
            history.append({"role": "user", "content": 'Invalid JSON. Use {"tool":"...","args":{}}'})
            continue
        if call["tool"] in ("apply_patch", "write_file", "run_tests"):
            result = {"ok": False, "error": "explore is read-only"}
        else:
            result = dispatch(
                workspace,
                call["tool"],
                call["args"],
                run_id=run_id,
                plan=plan,
                allow_writes=False,
            )
        if call["tool"] == "grep":
            for m in (result.get("matches") or [])[:20]:
                p = str(m.get("path") or "")
                if p and p not in files and len(files) < 8:
                    files.append(p)
        if call["tool"] == "read_file" and result.get("ok") and result.get("path"):
            p = str(result.get("path"))
            if p and p not in files and len(files) < 8:
                files.append(p)
        if call["tool"] == "finish":
            summary = str((call["args"] or {}).get("summary") or "")
            break
        history.append({"role": "assistant", "content": raw[:1500]})
        # The label is how the shared fitter recognizes a tool dump. The JSON
        # body is still the 4,000-character clip. The task text is unchanged.
        history.append(
            {"role": "user", "content": f"Tool result for {call['tool']}:\n" + _clip(result, 4000)}
        )
        history = _trim_explore_history(history, files)
    return {"ok": True, "summary": summary or "Explore finished without a summary.", "files": files[:8]}


def run_evaluate(
    goal: str,
    changed: list[str],
    last_tests: Optional[dict[str, Any]],
    syntax: Optional[dict[str, Any]],
    summary: str,
    api_key: str,
    provider: str,
) -> dict[str, Any]:
    return critic_evaluate(api_key, provider, goal, changed, last_tests, syntax, summary)
