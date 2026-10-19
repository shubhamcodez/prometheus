"""Subagents for context isolation: explore (read-only) and evaluate (critic)."""
from __future__ import annotations

from typing import Any, Optional

from agents.swe_loop import _llm_json, critic_evaluate
from agents.swe_tools import catalog_prompt, dispatch
from tools.overlay_workspace import OverlayWorkspace

_EXPLORE_SYSTEM = """You are Prometheus's read-only explore subagent.
Find the files and functions that matter. Do not edit.
Tools allowed: list_dir, grep, read_file, write_note, finish.
Output ONLY JSON: {"tool":"...","args":{}}
When you know the localization, finish with a summary of files, suspected cause, and test command.

""" + catalog_prompt()


def run_explore(
    goal: str,
    workspace: OverlayWorkspace,
    api_key: str,
    provider: str,
    *,
    run_id: str,
    max_steps: int = 8,
    control_run_id: str | None = None,
) -> dict[str, Any]:
    from harness.store import route_system

    system = route_system("explore", _EXPLORE_SYSTEM)
    explore_note = ""
    try:
        from harness.store import safe_join, active_root

        path = safe_join(active_root(), "subagents/explore/AGENT.md")
        if path.is_file():
            explore_note = path.read_text(encoding="utf-8", errors="replace")[:2500]
    except Exception:
        explore_note = ""
    if explore_note:
        system += "\n\nHARNESS SUBAGENT:\n" + explore_note
    history = [{"role": "user", "content": f"Explore this repo for:\n{goal}\nFirst tool call now."}]
    plan: list[dict[str, Any]] = []
    summary = ""
    files: list[str] = []
    for _ in range(max_steps):
        raw = _llm_json(api_key, provider, system, history, max_tokens=900)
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
                if p and p not in files:
                    files.append(p)
        if call["tool"] == "read_file" and result.get("ok") and result.get("path"):
            p = str(result.get("path"))
            if p not in files:
                files.append(p)
        if call["tool"] == "finish":
            summary = str((call["args"] or {}).get("summary") or "")
            break
        history.append({"role": "assistant", "content": raw[:1500]})
        history.append({"role": "user", "content": _clip(result, 4000)})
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
