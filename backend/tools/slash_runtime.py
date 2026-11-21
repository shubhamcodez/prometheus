"""Local slash commands that do not start an agent turn."""
from __future__ import annotations

from collections import OrderedDict
from typing import Any, Optional

from tools.agents_init import draft_agents_md, write_agents_md
from tools.doctor import doctor_markdown
from tools.git_history import git_diff, git_status, is_git_repo
from tools.slash_commands import catalog, resolve_named

_CHAT_SHELL: OrderedDict[str, str] = OrderedDict()
_CHAT_SHELL_MAX = 8


def _remember_chat_shell(chat_id: str, session_id: str) -> None:
    """Keep a few chat shells. The oldest chat's process is stopped."""
    from tools.shell_runner import stop_shell_session

    _CHAT_SHELL.pop(chat_id, None)
    _CHAT_SHELL[chat_id] = session_id
    while len(_CHAT_SHELL) > _CHAT_SHELL_MAX:
        old_chat, old_id = next(iter(_CHAT_SHELL.items()))
        if old_chat == chat_id:
            break
        _CHAT_SHELL.pop(old_chat, None)
        stop_shell_session(old_id)


def _usage_markdown() -> str:
    from observability.trace import list_traces

    traces = list_traces(limit=80)
    tin = sum(int(t.get("token_input") or 0) for t in traces)
    tout = sum(int(t.get("token_output") or 0) for t in traces)
    finished = sum(1 for t in traces if t.get("success") is not False)
    from tools.product_wave2 import task_cost

    window = task_cost(tin, tout)
    per_finished = (window["usd"] / finished) if finished > 0 else None
    last = traces[-1] if traces else {}
    lines = [
        "# Usage",
        "",
        f"- Window: last {len(traces)} traces",
        f"- Tokens in: {tin}",
        f"- Tokens out: {tout}",
        f"- Estimated cost: ${window['usd']:.4f}",
    ]
    if per_finished is not None:
        lines.append(f"- Cost per finished task: ${per_finished:.4f} ({finished} finished)")
    if last:
        last_cost = task_cost(int(last.get("token_input") or 0), int(last.get("token_output") or 0))
        lines.append(
            f"- Last: route=`{last.get('route') or '?'}` in={last.get('token_input') or 0} "
            f"out={last.get('token_output') or 0} cost=${last_cost['usd']:.4f} ({last.get('duration_sec') or 0}s)"
        )
    return "\n".join(lines)


def _diff_markdown(workspace_root: str) -> str:
    if not workspace_root:
        return "No workspace folder is linked."
    if not is_git_repo(workspace_root):
        return "Linked folder is not a git repository, so `/diff` has nothing to compare."
    st = git_status(workspace_root)
    unstaged = git_diff(workspace_root, staged=False)
    staged = git_diff(workspace_root, staged=True)
    parts = [
        "# Diff",
        "",
        "## Status",
        "```",
        (st.get("output") or "(clean)").strip() or "(clean)",
        "```",
        "",
        "## Unstaged",
        "```diff",
        (unstaged.get("diff") or "(none)")[:8000],
        "```",
    ]
    if staged.get("diff") and "no staged" not in (staged.get("diff") or ""):
        parts.extend(["", "## Staged", "```diff", staged["diff"][:4000], "```"])
    return "\n".join(parts)


def _review_markdown(workspace_root: str) -> str:
    if not workspace_root:
        return "No workspace folder is linked."
    if not is_git_repo(workspace_root):
        return "Linked folder is not a git repository."
    unstaged = git_diff(workspace_root, staged=False)
    diff = unstaged.get("diff") or ""
    flags: list[str] = []
    for needle, label in (
        ("eval(", "eval()"),
        ("exec(", "exec()"),
        ("subprocess", "subprocess"),
        ("os.system", "os.system"),
        ("innerHTML", "innerHTML"),
        ("dangerouslySetInnerHTML", "dangerouslySetInnerHTML"),
        ("TODO", "TODO left in"),
        ("password", "password literal"),
        ("api_key", "api_key"),
    ):
        if needle in diff:
            flags.append(label)
    lines = [
        "# Review",
        "",
        "Read-only pass over the current git diff (no model).",
        "",
        f"**Stat:** {(unstaged.get('stat') or 'n/a').strip() or 'n/a'}",
        "",
    ]
    if flags:
        lines.append("**Flags:** " + ", ".join(flags))
    else:
        lines.append("**Flags:** none of the cheap risk needles.")
    lines.extend(["", "```diff", diff[:6000] or "(clean working tree)", "```"])
    return "\n".join(lines)


def _catalog_markdown(workspace_root: Optional[str]) -> str:
    data = catalog(workspace_root)
    lines = ["# Commands & skills", ""]
    cmds = data.get("commands") or []
    skills = data.get("skills") or []
    if cmds:
        lines.append("## File-based commands")
        for c in cmds:
            hint = f" {c['argument_hint']}" if c.get("argument_hint") else ""
            lines.append(f"- `/{c['name']}{hint}` — {c.get('description') or ''}")
        lines.append("")
    if skills:
        lines.append("## Skills")
        for s in skills:
            lines.append(f"- `/{s['name']}` — {s.get('description') or ''}")
    if not cmds and not skills:
        lines.append("None in this workspace. Add `SKILL.md` under `.agents/skills/` or a `.md` under `.agents/commands/`.")
    return "\n".join(lines)


_PLAN_SHOW_MAX = 20_000


def run_slash(
    name: str,
    args: str = "",
    *,
    chat_id: str = "",
    workspace_root: Optional[str] = None,
) -> dict[str, Any]:
    from config import get_workspace_root

    cmd = (name or "").strip().lstrip("/").lower()
    extra = (args or "").strip()
    root = (workspace_root or get_workspace_root() or "").strip()

    if cmd == "improve":
        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat. Open a chat with a completed turn, then run `/improve`."}
        from harness.improve import run_improve

        try:
            markdown = run_improve(chat_id)
        except Exception as exc:
            return {"ok": False, "kind": "local", "markdown": f"/improve failed: {exc}"}
        return {"ok": True, "kind": "local", "markdown": markdown}
    if cmd in {"usage", "cost", "stats"}:
        return {"ok": True, "kind": "local", "markdown": _usage_markdown()}
    if cmd == "doctor":
        return {"ok": True, "kind": "local", "markdown": doctor_markdown()}
    if cmd == "diff":
        return {"ok": True, "kind": "local", "markdown": _diff_markdown(root)}
    if cmd == "review":
        parts = extra.split(maxsplit=3)
        if parts and parts[0].lower() in {"gitlab", "bitbucket", "azure", "azuredevops"}:
            if len(parts) < 4:
                return {
                    "ok": False,
                    "kind": "local",
                    "markdown": "Usage: `/review gitlab group/repo 7 comment`.",
                }
            from tools.product_wave2 import post_review

            result = post_review(parts[0], parts[1], parts[2], parts[3])
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "Review was not posted."}
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"Posted the review to {result.get('host')} ({result.get('status')}).",
            }
        return {"ok": True, "kind": "local", "markdown": _review_markdown(root)}
    if cmd in {"commands", "skills"}:
        return {"ok": True, "kind": "local", "markdown": _catalog_markdown(root)}
    if cmd == "handoff":
        parts = extra.split()
        if parts and parts[0].lower() in {"push", "pull"}:
            if len(parts) < 2:
                return {"ok": False, "kind": "local", "markdown": "Usage: `/handoff push <remote> [branch]`."}
            if not root:
                return {"ok": False, "kind": "local", "markdown": "Link a workspace before handing off a branch."}
            from tools.remaining import pull_handoff_branch, push_handoff_branch

            branch = parts[2] if len(parts) > 2 else "prometheus/handoff"
            action = push_handoff_branch if parts[0].lower() == "push" else pull_handoff_branch
            result = action(root, parts[1], branch)
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "Handoff failed."}
            verb = "Pushed" if parts[0].lower() == "push" else "Pulled"
            skipped = result.get("skipped") or []
            extra_note = f" Left out denied files: {', '.join(skipped)}." if skipped else ""
            return {"ok": True, "kind": "local", "markdown": f"{verb} `{branch}` via {parts[1]}.{extra_note}"}
        from memory.chat_search import handoff_markdown

        return {"ok": True, "kind": "local", "markdown": handoff_markdown(chat_id, extra)}
    if cmd == "init":
        force = extra.lower() in {"force", "--force", "overwrite"}
        if force:
            out = write_agents_md(force=True, workspace_root=root or None)
        else:
            out = write_agents_md(force=False, workspace_root=root or None)
            if not out.get("written") and out.get("ok") and out.get("exists"):
                return {
                    "ok": True,
                    "kind": "local",
                    "markdown": (
                        "AGENTS.md already exists. Not overwritten.\n\n"
                        "Send `/init force` to replace it.\n\n"
                        + (out.get("markdown") or "")
                    ),
                }
        if not out.get("ok"):
            return {"ok": False, "kind": "local", "markdown": out.get("error") or "init failed"}
        title = "Wrote `AGENTS.md`." if out.get("written") else "Draft only."
        return {"ok": True, "kind": "local", "markdown": f"{title}\n\n{out.get('markdown') or ''}"}
    if cmd == "rewind":
        from memory.chat_log import rewind_chat

        keep = None
        if extra.isdigit():
            keep = int(extra)
        result = rewind_chat(chat_id, keep_count=keep)
        if not result.get("ok"):
            return {"ok": False, "kind": "local", "markdown": result.get("error") or "rewind failed"}
        return {
            "ok": True,
            "kind": "local",
            "markdown": (
                f"Rewound chat. Kept {result.get('kept')} messages "
                f"(dropped {result.get('dropped')})."
            ),
            "reload": True,
        }
    if cmd == "undo":
        if extra.lower() in {"prompt", "edit", "prompt apply", "edit apply"}:
            from memory.chat_log import undo_to_prompt

            if not chat_id:
                return {"ok": False, "kind": "local", "markdown": "No active chat to undo."}
            apply = extra.lower().endswith("apply")
            result = undo_to_prompt(chat_id, apply=apply)
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "undo failed"}
            files = ", ".join(result.get("files") or result.get("restored") or []) or "no files"
            skipped = ", ".join(result.get("skipped") or [])
            if not apply:
                lines = [
                    f"Preview: this would restore {files} (including reversible shell edits) and put the prompt back in the composer.",
                    "",
                    result.get("prompt") or "",
                ]
                if skipped:
                    lines.extend(
                        [
                            "",
                            f"Left alone (irreversible shell or unrelated): {skipped}",
                        ]
                    )
                lines.extend(["", "Run `/undo prompt apply` to restore those files and edit the prompt."])
                return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
            restored = ", ".join(result.get("restored") or []) or "no files"
            skipped_note = ""
            if result.get("skipped"):
                skipped_note = f" Skipped irreversible shell: {', '.join(result.get('skipped') or [])}."
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"Restored {restored}.{skipped_note} The prompt is back in the composer.",
                "restore_prompt": result.get("prompt") or "",
                "reload": True,
            }
        from agents.run_control import list_checkpoints, restore_checkpoint

        cps = list_checkpoints(limit=1)
        if not cps:
            return {
                "ok": True,
                "kind": "local",
                "markdown": "No server checkpoints. If you edited files in the workbench, use the workbench Undo.",
            }
        rec = restore_checkpoint(str(cps[0].get("id") or ""))
        if not rec.get("ok"):
            return {"ok": False, "kind": "local", "markdown": rec.get("error") or "undo failed"}
        return {
            "ok": True,
            "kind": "local",
            "markdown": f"Restored checkpoint `{rec.get('id')}` ({rec.get('kind')}) — `{rec.get('restored') or ''}`.",
        }
    if cmd == "rename":
        from memory.chat_log import rename_chat

        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat to rename."}
        out = rename_chat(chat_id, extra)
        if not out.get("ok"):
            return {"ok": False, "kind": "local", "markdown": out.get("error") or "rename failed"}
        return {
            "ok": True,
            "kind": "local",
            "markdown": f"Renamed this chat to **{out.get('title')}**.",
            "reload": True,
            "title": out.get("title"),
        }
    if cmd == "status":
        from agents.run_control import current_run_id, get_run, set_live_status

        rid = current_run_id()
        if not extra:
            if not rid:
                return {"ok": True, "kind": "local", "markdown": "No run is active."}
            live = (get_run(rid) or {}).get("live_status") or "running"
            return {"ok": True, "kind": "local", "markdown": f"Live status: {live}"}
        if not rid:
            return {"ok": False, "kind": "local", "markdown": "No run is active, so the status cannot be shown."}
        set_live_status(rid, extra)
        return {"ok": True, "kind": "local", "markdown": f"Live status: {extra}"}
    if cmd == "export":
        from memory.chat_log import export_chat_markdown

        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat to export."}
        out = export_chat_markdown(chat_id)
        if not out.get("ok"):
            return {"ok": False, "kind": "local", "markdown": out.get("error") or "export failed"}
        return {
            "ok": True,
            "kind": "export",
            "markdown": f"Exported **{out.get('message_count')}** messages as `{out.get('filename')}` (also copied when the browser allowed it).",
            "filename": out.get("filename"),
            "text": out.get("markdown"),
        }
    if cmd == "copy":
        from memory.chat_log import last_assistant_text

        nth = 1
        if extra.isdigit():
            nth = int(extra)
        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat."}
        out = last_assistant_text(chat_id, nth)
        if not out.get("ok"):
            return {"ok": False, "kind": "local", "markdown": out.get("error") or "nothing to copy"}
        return {
            "ok": True,
            "kind": "copy",
            "markdown": f"Copied assistant reply #{out.get('nth')} of {out.get('total')} to the clipboard.",
            "text": out.get("text"),
        }
    if cmd == "context":
        from memory.chat_log import chat_context_stats

        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat."}
        stats = chat_context_stats(chat_id)
        roles = stats.get("by_role") or {}
        role_line = ", ".join(f"{k}={v}" for k, v in roles.items()) or "n/a"
        usage = _usage_markdown()
        md = (
            "# Context\n\n"
            f"- Messages: {stats.get('messages')}\n"
            f"- Estimated tokens in this chat: {stats.get('tokens')}\n"
            f"- By role: {role_line}\n\n"
            + usage
        )
        return {"ok": True, "kind": "local", "markdown": md}
    if cmd == "ask":
        from config import set_run_mode

        set_run_mode("ask")
        return {
            "ok": True,
            "kind": "local",
            "markdown": "Run mode is now **Ask**. Writes stay blocked. New chats open here.",
            "set_mode": "ask",
        }
    if cmd == "plan":
        low = extra.lower()
        if low in {"show", "open"}:
            from pathlib import Path

            from config import get_workspace_root
            from tools.artifact_store import read_artifact
            from tools.product_asks import plan_file_name

            plan_name = plan_file_name(get_workspace_root())
            repo_plan = Path(root) / plan_name if root else None
            if repo_plan is not None and repo_plan.is_file():
                with repo_plan.open("r", encoding="utf-8", errors="replace") as handle:
                    body = handle.read(_PLAN_SHOW_MAX)
                    more = handle.read(1)
                if more:
                    body += "\n…[truncated]"
            else:
                art = read_artifact(plan_name)
                body = art.get("content") if art.get("ok") else f"_No saved plan yet. The SWE agent writes `{plan_name}` when it calls update_plan._"
            if isinstance(body, str) and len(body) > _PLAN_SHOW_MAX:
                body = body[:_PLAN_SHOW_MAX] + "\n…[truncated]"
            return {"ok": True, "kind": "local", "markdown": f"# Saved plan\n\n{body}"}
        if extra.lower().startswith("name "):
            if not root:
                return {"ok": False, "kind": "local", "markdown": "Link a workspace before naming the plan file."}
            from pathlib import Path

            from tools.product_asks import plan_file_name

            wanted = extra[5:].strip()
            folder = Path(root) / ".prometheus"
            folder.mkdir(parents=True, exist_ok=True)
            name_file = folder / "plan-name"
            name_file.write_text(wanted + "\n", encoding="utf-8")
            chosen = plan_file_name(root)
            if chosen != wanted:
                name_file.unlink(missing_ok=True)
                return {"ok": False, "kind": "local", "markdown": "Use a single file name ending in .md, such as ROADMAP.md."}
            return {"ok": True, "kind": "local", "markdown": f"Plans in this repo will be saved as `{chosen}`."}
        from config import set_run_mode

        set_run_mode("plan")
        if extra:
            return {
                "ok": True,
                "kind": "prompt",
                "prompt": extra,
                "set_mode": "plan",
            }
        return {
            "ok": True,
            "kind": "local",
            "markdown": "Run mode is now **Plan** (no writes). `/plan show` prints the last saved SWE plan. `/plan fix the auth bug` starts a planning turn.",
            "set_mode": "plan",
        }
    if cmd == "architect":
        from config import set_run_mode

        set_run_mode("architect")
        if extra:
            return {
                "ok": True,
                "kind": "prompt",
                "prompt": extra,
                "set_mode": "architect",
            }
        return {
            "ok": True,
            "kind": "local",
            "markdown": "Run mode is now **Architect**. The proposal is saved and the editor model waits until you run `/editor`.",
            "set_mode": "architect",
        }
    if cmd == "editor":
        if not root:
            return {"ok": False, "kind": "local", "markdown": "Link a workspace before starting the editor pass."}
        from config import get_editor_model, get_llm_provider, set_run_mode
        from tools.remaining import arm_editor_pass

        model = get_editor_model()
        architect_model = ""
        try:
            from agents.models import get_llm_client

            architect_model = str(getattr(get_llm_client(get_llm_provider()), "CHAT_MODEL", "") or "")
        except Exception:
            architect_model = ""
        if not model:
            return {
                "ok": False,
                "kind": "local",
                "markdown": "Set `models.editor` or `PROMETHEUS_EDITOR_MODEL` to a model other than the architect model, then run `/editor`.",
            }
        if architect_model and model == architect_model:
            return {
                "ok": False,
                "kind": "local",
                "markdown": f"`{model}` is the architect model. Name a different editor model, then run `/editor`.",
            }
        armed = arm_editor_pass(root, model)
        if not armed.get("ok"):
            return {"ok": False, "kind": "local", "markdown": armed.get("error") or "The editor pass is not armed."}
        set_run_mode("agent")
        note = extra or "Apply the architect proposal."
        return {
            "ok": True,
            "kind": "prompt",
            "prompt": note,
            "set_mode": "agent",
            "markdown": f"Editor model `{model}` will write now. The architect pass has stopped.",
        }
    if cmd == "repos":
        if not root:
            return {"ok": False, "kind": "local", "markdown": "Link a workspace before adding another repo."}
        from tools.remaining import add_extra_root, extra_roots

        if extra.lower() in {"", "list", "ls"}:
            rows = extra_roots(root)
            if not rows:
                return {
                    "ok": True,
                    "kind": "local",
                    "markdown": "No extra repos. `/repos add api path` links one. Read it as `api:src/main.py`.",
                }
            lines = ["# Repos", ""]
            for name, folder in rows:
                lines.append(f"- `{name}` · `{folder}`")
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        if extra.lower().startswith("add "):
            parts = extra[4:].strip().split(None, 1)
            if len(parts) < 2:
                return {"ok": False, "kind": "local", "markdown": "Usage: `/repos add name path`."}
            added = add_extra_root(root, parts[0], parts[1])
            if not added.get("ok"):
                return {"ok": False, "kind": "local", "markdown": added.get("error") or "Could not add that repo."}
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"Linked `{added.get('name')}`. Read its files as `{added.get('name')}:path`.",
            }
        return {"ok": False, "kind": "local", "markdown": "Usage: `/repos` or `/repos add name path`."}
    if cmd in {"worktree", "worktrees", "wt"}:
        if not root:
            return {"ok": False, "kind": "local", "markdown": "Link a workspace (a git repo) before using worktrees."}
        from tools.worktrees import worktree_slash

        return worktree_slash(root, extra)
    if cmd == "fan":
        if not root:
            return {"ok": False, "kind": "local", "markdown": "Link a workspace before fanning worktrees."}
        from tools.remaining import fan_git_worktrees, fan_prompt, open_fan_panes, parse_fan_args, write_fan_brief

        count, task = parse_fan_args(extra)
        paths = fan_git_worktrees(root, count)
        if not paths:
            return {"ok": False, "kind": "local", "markdown": "No worktrees were created."}
        write_fan_brief(paths, task)
        panes = open_fan_panes(paths, chat_id=chat_id or "", task=task)
        if task:
            from tools.park_lifecycle import ParkWake
            from tools.product_asks import park_prompt

            for path in paths:
                park_prompt(chat_id or "", fan_prompt(path, task), delay_sec=1, reason=ParkWake.FAN.value)
        lines = [f"Created {len(paths)} isolated worktree(s), each in its own pane.", ""]
        if task:
            lines.append(f"Task: {task}")
            lines.append("")
        lines.extend(f"- `{pane.get('agent')}` · `{pane.get('line')}`" for pane in panes)
        return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
    if cmd == "decision":
        if not root:
            return {"ok": False, "kind": "local", "markdown": "Link a workspace before recording a decision."}
        from tools.product_asks import append_decision, load_decisions

        if not extra:
            body = load_decisions(root) or "No decisions yet. `/decision use FastAPI` appends one line."
            return {"ok": True, "kind": "local", "markdown": body}
        result = append_decision(root, extra)
        if not result.get("ok"):
            return {"ok": False, "kind": "local", "markdown": result.get("error") or "Could not append the decision."}
        return {"ok": True, "kind": "local", "markdown": f"Appended: {result.get('entry')}"}
    if cmd == "hook":
        if not root:
            return {"ok": False, "kind": "local", "markdown": "Link a workspace before adding a hook."}
        if extra.lower() == "approve":
            from agents.swe_tools import dispatch
            from tools.overlay_workspace import OverlayWorkspace
            from tools.product_asks import take_hook_pending

            pending = take_hook_pending(root)
            if not pending:
                return {"ok": False, "kind": "local", "markdown": "No hooked tool call is waiting."}
            result = dispatch(
                OverlayWorkspace(root),
                str(pending.get("tool") or ""),
                pending.get("args") if isinstance(pending.get("args"), dict) else {},
                run_id="hook",
                plan=[],
                allow_writes=True,
                skip_hook_ask=True,
            )
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "The hooked tool did not run."}
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"Ran `{pending.get('tool')}` with the rewritten arguments.",
            }
        parts = extra.split(maxsplit=2)
        if len(parts) < 2 or parts[1].lower() not in {"ask", "set"}:
            return {"ok": False, "kind": "local", "markdown": "Usage: `/hook write_file ask Confirm the write`."}
        from tools.product_asks import add_hook

        if parts[1].lower() == "ask":
            result = add_hook(root, parts[0], ask=True, hint=parts[2] if len(parts) > 2 else "")
        else:
            assignment = parts[2] if len(parts) > 2 else ""
            key, _, value = assignment.partition("=")
            if not key or not value:
                return {"ok": False, "kind": "local", "markdown": "Usage: `/hook write_file set reason=reviewed`."}
            result = add_hook(root, parts[0], set_args={key.strip(): value.strip()})
        if not result.get("ok"):
            return {"ok": False, "kind": "local", "markdown": result.get("error") or "Could not add the hook."}
        return {"ok": True, "kind": "local", "markdown": f"Hook added for `{result.get('tool')}`."}
    if cmd == "schedule":
        from agents.orchestrator_schedule import defer_message, schedules_markdown, stop_schedules

        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat."}
        low = extra.lower()
        if low in {"", "list", "ls"}:
            return {"ok": True, "kind": "local", "markdown": schedules_markdown(chat_id)}
        if low in {"stop", "clear", "off"}:
            n = stop_schedules(chat_id)
            return {"ok": True, "kind": "local", "markdown": f"Stopped {n} schedule(s) for this chat."}
        if low.startswith("stop "):
            n = stop_schedules(chat_id, low.split(None, 1)[1].strip())
            if not n:
                return {"ok": False, "kind": "local", "markdown": "No matching schedule in this chat."}
            return {"ok": True, "kind": "local", "markdown": "Stopped that schedule."}
        phrase = extra
        first, _, rest = extra.partition(" ")
        token = first.lower()
        if (
            rest
            and len(token) >= 2
            and token[-1] in "smh"
            and token[:-1].replace(".", "", 1).isdigit()
        ):
            phrase = f"in {first} {rest}"
        saved = defer_message(
            phrase,
            chat_id=chat_id,
            coding_mode=False,
        )
        if not saved:
            return {
                "ok": False,
                "kind": "local",
                "markdown": (
                    "Say when to run it. Examples: `/schedule in 30m check the build`, "
                    "`/schedule every day at 8am run the tests`."
                ),
            }
        return {"ok": True, "kind": "local", "markdown": saved.get("reply") or "Scheduled."}
    if cmd in {"loop", "proactive"}:
        from tools.session_loops import list_loops, loops_markdown, parse_interval, start_loop, stop_loops

        if extra.lower() in {"stop", "clear", "off"}:
            n = stop_loops(chat_id)
            return {"ok": True, "kind": "local", "markdown": f"Stopped {n} loop(s) for this chat."}
        if extra.lower() in {"list", "ls", ""}:
            return {"ok": True, "kind": "local", "markdown": loops_markdown(chat_id)}
        first, _, rest = extra.partition(" ")
        sec = parse_interval(first)
        prompt = rest.strip() if sec else extra
        batch = False
        if prompt.lower().startswith("batch "):
            batch = True
            prompt = prompt[6:].strip()
        elif prompt.lower() == "batch":
            batch = True
            prompt = ""
        if sec is None:
            sec = 300
        out = start_loop(chat_id, sec, prompt, batch=batch)
        if not out.get("ok"):
            return {"ok": False, "kind": "local", "markdown": out.get("error") or "loop failed"}
        return {
            "ok": True,
            "kind": "loop",
            "markdown": (
                f"Loop started: every **{out.get('interval_sec')}s** — {out.get('prompt')}\n\n"
                f"First fire in that interval while the backend is up. `/loop stop` cancels. "
                + ("This loop is sent through the batch API.\n\n" if batch else "")
                + "Check-ins are chat-only. Prompts that mention tests also run workspace tests read-only."
            ),
            "interval_sec": out.get("interval_sec"),
            "loop_id": out.get("id"),
        }
    if cmd == "dream":
        from config import set_dreaming_settings
        from memory.dreaming import revert_last_dream, run_dream, status as dreaming_status

        arg = (extra or "").strip().lower()
        if arg in {"", "status"}:
            st = dreaming_status()
            lines = [
                "# Nightly dreaming",
                "",
                f"- Enabled: {'yes' if st.get('enabled') else 'no'} (memory stays on either way)",
                f"- Cloud consent: {'yes' if st.get('cloud_consent') else 'no'} (local heuristic only when no)",
                f"- Local hour: {st.get('hour_local')}",
                f"- Last run: {st.get('last_run_at') or 'never'}",
                f"- Mode: {st.get('mode') or '—'}",
                f"- Summary: {st.get('summary') or '—'}",
                "",
                "`/dream now` runs a pass. `/dream off` keeps memory without the nightly rewrite. "
                "`/dream cloud on` allows sending chats/facts to the cloud model. `/dream revert` undoes the last dream.",
            ]
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        if arg in {"on", "enable", "enabled"}:
            set_dreaming_settings(enabled=True)
            return {"ok": True, "kind": "local", "markdown": "Nightly dreaming is on. Memory was already on."}
        if arg in {"off", "disable", "disabled"}:
            set_dreaming_settings(enabled=False)
            return {
                "ok": True,
                "kind": "local",
                "markdown": "Nightly dreaming is off. Facts and identity files stay active.",
            }
        if arg in {"cloud on", "cloud-on", "cloud_on"}:
            set_dreaming_settings(cloud_consent=True)
            return {
                "ok": True,
                "kind": "local",
                "markdown": "Dreaming may send recent chats and facts to the configured cloud model.",
            }
        if arg in {"cloud off", "cloud-off", "cloud_off"}:
            set_dreaming_settings(cloud_consent=False)
            return {
                "ok": True,
                "kind": "local",
                "markdown": "Dreaming stays local-only. No chats or facts are sent to a cloud model.",
            }
        if arg in {"now", "run"}:
            result = run_dream(force=True)
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "Dream failed."}
            lines = [
                f"Dream finished ({result.get('mode') or 'pass'}).",
                "",
                result.get("summary") or "",
                f"- Chats scanned: {result.get('chats_scanned') or 0}",
                f"- Facts added: {result.get('facts_added') or 0}",
                f"- Facts removed: {result.get('facts_removed') or 0}",
                f"- MEMORY.md rewritten: {'yes' if result.get('memory_rewritten') else 'no'}",
                "",
                "`/dream revert` restores the snapshot from before this pass.",
            ]
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        if arg in {"revert", "undo"}:
            result = revert_last_dream()
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "Nothing to revert."}
            return {
                "ok": True,
                "kind": "local",
                "markdown": (
                    f"Reverted the last dream ({result.get('restored_facts') or 0} facts, "
                    "MEMORY.md restored)."
                ),
            }
        return {
            "ok": False,
            "kind": "local",
            "markdown": "Usage: `/dream`, `/dream on|off`, `/dream now`, or `/dream revert`.",
        }
    if cmd == "facts":
        from memory.facts import list_facts, revert_last_facts

        if extra.lower() in {"diff", "preview"}:
            from memory.facts import preview_fact_diff

            preview = preview_fact_diff()
            rows = preview.get("diff") or []
            if not rows:
                return {"ok": True, "kind": "local", "markdown": "No fact change to diff. `/facts revert` restores the last snapshot."}
            lines = ["# Fact diff", ""]
            for row in rows:
                if row.get("op") == "change":
                    lines.append(f"- change `{row.get('before')}` → `{row.get('text')}`")
                else:
                    lines.append(f"- {row.get('op')} `{row.get('text')}`")
            lines.append("")
            lines.append("`/facts revert` restores the list from before this change.")
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        if extra.lower() in {"revert", "undo"}:
            result = revert_last_facts()
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "Nothing to revert."}
            lines = ["Reverted the last fact change.", ""]
            for row in result.get("diff") or []:
                lines.append(f"- {row.get('op')} {row.get('text')}")
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        facts = list_facts(limit=40)
        if not facts:
            return {"ok": True, "kind": "local", "markdown": "No facts yet. `/facts revert` undoes the last add or delete."}
        lines = ["# Facts", ""]
        for item in facts:
            lines.append(f"- {item.get('text') or item.get('id')}")
        lines.append("")
        lines.append("`/facts revert` restores the list from before the last change.")
        return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
    if cmd == "queue":
        from tools.product_asks import enqueue_issues, list_issue_queue

        if extra.lower() in {"", "list", "ls"}:
            items = list_issue_queue()
            if not items:
                return {"ok": True, "kind": "local", "markdown": "The issue queue is empty. `/queue fix login | fix logout` adds items."}
            lines = ["# Issue queue", ""]
            for item in items:
                lines.append(f"- `{item.get('status')}` {item.get('text')}")
            lines.append("")
            lines.append("`/queue next` starts the first queued item.")
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        if extra.lower() == "next":
            from tools.product_asks import start_next_issue

            started = start_next_issue(chat_id)
            if not started.get("ok"):
                return {"ok": False, "kind": "local", "markdown": started.get("error") or "Nothing queued."}
            text = (started.get("item") or {}).get("text")
            return {"ok": True, "kind": "local", "markdown": f"Started: {text}"}
        parts = [part.strip() for part in extra.split("|") if part.strip()]
        added = enqueue_issues(parts)
        return {
            "ok": True,
            "kind": "local",
            "markdown": f"Queued {added.get('added')} item(s). {added.get('queued')} waiting.",
        }
    if cmd == "profile":
        from config import data_root
        from tools.remaining import save_profile, switch_profile

        folder = data_root() / "profiles"
        if extra.lower().startswith("save "):
            result = save_profile(extra[5:].strip())
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "Could not save the profile."}
            return {"ok": True, "kind": "local", "markdown": f"Saved profile **{result.get('profile')}**."}
        if extra.lower() in {"", "list", "ls"}:
            names = sorted(p.stem for p in folder.glob("*.yaml")) if folder.is_dir() else []
            if not names:
                return {"ok": True, "kind": "local", "markdown": "No profiles yet. `/profile save work` stores the current settings."}
            return {"ok": True, "kind": "local", "markdown": "Profiles: " + ", ".join(names)}
        result = switch_profile(extra.strip())
        if not result.get("ok"):
            return {"ok": False, "kind": "local", "markdown": result.get("error") or "Unknown profile."}
        return {
            "ok": True,
            "kind": "local",
            "markdown": f"Switched to **{result.get('profile')}** without restarting.",
            "reload_runtime": True,
        }
    if cmd == "encrypt":
        from memory.chat_log import _chats_encrypted, set_chat_encryption

        word = extra.lower()
        if word in {"on", "enable", "true"}:
            result = set_chat_encryption(True)
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"Chat files are encrypted ({result.get('rewritten')} rewritten).",
            }
        if word in {"off", "disable", "false"}:
            result = set_chat_encryption(False)
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"Chat files are stored in plain text ({result.get('rewritten')} rewritten).",
            }
        state = "on" if _chats_encrypted() else "off"
        return {"ok": True, "kind": "local", "markdown": f"Chat encryption is **{state}**. `/encrypt on` or `/encrypt off`."}
    if cmd == "ci":
        from tools.ci_watch import add_watch, list_watches, remove_watch

        parts = (extra or "").strip().split()
        sub = (parts[0].lower() if parts else "list")
        if sub in {"list", "ls", "status"} or not parts:
            rows = list_watches(chat_id=chat_id or None)
            if not rows:
                return {
                    "ok": True,
                    "kind": "local",
                    "markdown": (
                        "No CI watches yet. `/ci watch owner/repo` wakes this chat when a run fails "
                        "(needs `gh`). Backoff notifies on the 1st, 3rd, and 9th failure in a streak."
                    ),
                }
            lines = ["# CI watches", ""]
            for row in rows:
                state = "on" if row.get("enabled", True) else "off"
                branch = f" · `{row.get('branch')}`" if row.get("branch") else ""
                wf = f" · workflow `{row.get('workflow')}`" if row.get("workflow") else ""
                last = row.get("last_status") or "—"
                lines.append(
                    f"- `{row.get('id')}` **{row.get('repo')}**{branch}{wf} · {state} · last `{last}`"
                )
            lines.extend(["", "`/ci stop <id>` removes a watch."])
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        if sub in {"stop", "rm", "remove", "delete"}:
            wid = parts[1] if len(parts) > 1 else ""
            out = remove_watch(wid)
            if not out.get("ok"):
                return {"ok": False, "kind": "local", "markdown": out.get("error") or "Unknown watch."}
            return {"ok": True, "kind": "local", "markdown": f"Removed CI watch `{wid}`."}
        if sub in {"watch", "add", "on"}:
            repo = parts[1] if len(parts) > 1 else ""
            branch = ""
            workflow = ""
            for token in parts[2:]:
                if token.startswith("branch="):
                    branch = token.split("=", 1)[1]
                elif token.startswith("workflow="):
                    workflow = token.split("=", 1)[1]
            created = add_watch(chat_id or "", repo, branch=branch, workflow=workflow)
            if not created.get("ok"):
                return {"ok": False, "kind": "local", "markdown": created.get("error") or "Could not watch."}
            lines = [
                f"Watching **{created.get('repo')}** for failing Actions runs.",
                f"Id: `{created.get('id')}`",
            ]
            if branch:
                lines.append(f"Branch: `{branch}`")
            if workflow:
                lines.append(f"Workflow: `{workflow}`")
            lines.append(
                "The scheduler polls with `gh`. The first seen run is a baseline (no wake); "
                "a later failure parks a prompt in this chat."
            )
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
        return {
            "ok": False,
            "kind": "local",
            "markdown": "Usage: `/ci watch owner/repo [branch=main] [workflow=CI]`, `/ci list`, or `/ci stop <id>`.",
        }
    if cmd == "wake":
        from tools.product_asks import create_webhook

        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat to wake."}
        created = create_webhook(chat_id, extra or "Webhook fired")
        token = created.get("token")
        return {
            "ok": True,
            "kind": "local",
            "markdown": (
                f"Webhook ready. POST `/automation/webhooks/{token}` to wake this chat.\n\n"
                "A clock wake is `/loop 8h batch …`."
            ),
        }
    if cmd == "hunk":
        from tools.remaining import approve_hunk, list_open_hunks

        parts = extra.split()
        if parts and parts[0].lower() == "approve" and len(parts) >= 3:
            result = approve_hunk(parts[1], parts[2])
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": f"No hunk {parts[2]} on {parts[1]}."}
            waiting = ", ".join(result.get("open") or []) or "none"
            if not result.get("open"):
                from tools.remaining import apply_approved_hunks

                done = apply_approved_hunks(parts[1])
                if done.get("ok"):
                    from tools.remaining import take_paused_goal

                    out = {"ok": True, "kind": "local", "markdown": f"Approved hunk {parts[2]} and applied the change to `{parts[1]}`. `/undo` restores it."}
                    goal = take_paused_goal(parts[1])
                    if goal and not list_open_hunks():
                        # QA-70: resume the paused task; the frontend sends this as the next turn.
                        out["markdown"] += " Resuming the task."
                        out["resume_prompt"] = (
                            f"Continue the task below. The approved change to `{parts[1]}` is already on disk; "
                            f"do not redo it, finish the remaining files.\n\nTask: {goal}"
                        )
                    return out
                if done.get("error") not in ("hunks still open", "no staged change"):
                    return {"ok": False, "kind": "local", "markdown": f"Approved hunk {parts[2]} of {parts[1]}, but it could not be applied: {done.get('error')}"}
            return {"ok": True, "kind": "local", "markdown": f"Approved hunk {parts[2]} of {parts[1]}. Still open: {waiting}."}
        open_rows = list_open_hunks()
        if not open_rows:
            return {"ok": True, "kind": "local", "markdown": "No hunks are waiting. A write is blocked only after a diff is staged."}
        lines = ["# Open hunks", ""]
        for row in open_rows:
            lines.append(f"- `{row['path']}` hunk {row['id']} — `/hunk approve {row['path']} {row['id']}`")
        return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
    if cmd == "mcp":
        from tools.remaining import approve_mcp_tool, mcp_block_reason

        parts = extra.split()
        if len(parts) >= 3 and parts[0].lower() == "approve":
            result = approve_mcp_tool(parts[1], parts[2])
            if not result.get("ok"):
                return {"ok": False, "kind": "local", "markdown": result.get("error") or "Could not approve that tool."}
            return {"ok": True, "kind": "local", "markdown": f"Approved `{parts[1]}/{parts[2]}`. Other tools on that server stay blocked."}
        if len(parts) >= 2:
            reason = mcp_block_reason(parts[0], parts[1])
            if reason:
                return {"ok": True, "kind": "local", "markdown": reason}
            return {"ok": True, "kind": "local", "markdown": f"`{parts[0]}/{parts[1]}` is approved."}
        return {"ok": True, "kind": "local", "markdown": "Usage: `/mcp approve github create_issue`."}
    if cmd == "shell":
        from tools.shell_runner import start_shell_session, write_shell_session

        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat for a shell session."}

        def open_shell() -> tuple[str, dict]:
            started = start_shell_session()
            if not started.get("ok"):
                return "", started
            _remember_chat_shell(chat_id, started["id"])
            return str(started["id"]), started

        if extra.lower() in {"", "start"}:
            session_id, started = open_shell()
            if not session_id:
                return {"ok": False, "kind": "local", "markdown": started.get("error") or "Could not start a shell."}
            return {"ok": True, "kind": "local", "markdown": f"Shell session `{started['id']}` is open ({started.get('shell')})."}
        session_id = _CHAT_SHELL.get(chat_id) or ""
        if not session_id:
            session_id, started = open_shell()
            if not session_id:
                return {"ok": False, "kind": "local", "markdown": started.get("error") or "Could not start a shell."}
        written = write_shell_session(session_id, extra)
        if not written.get("ok") and "unknown shell session" in str(written.get("error") or ""):
            _CHAT_SHELL.pop(chat_id, None)
            session_id, started = open_shell()
            if not session_id:
                return {"ok": False, "kind": "local", "markdown": started.get("error") or "Could not start a shell."}
            written = write_shell_session(session_id, extra)
        if not written.get("ok"):
            return {"ok": False, "kind": "local", "markdown": written.get("error") or "The shell rejected that line."}
        output = (written.get("output") or "").strip() or "(no output yet)"
        return {"ok": True, "kind": "local", "markdown": f"```\n{output[-2000:]}\n```"}
    if cmd in {"tasks", "bashes"}:
        from agents.run_control import list_active
        from agents.tasks import list_tasks

        tasks = list_tasks(chat_id=chat_id or None, open_only=False, limit=20)
        runs = list_active(chat_id or None)
        lines = ["# Tasks", ""]
        if not tasks:
            lines.append("No durable tasks.")
        for t in tasks:
            lines.append(
                f"- `{t.get('id')}` **{t.get('status')}** — {t.get('title') or t.get('goal') or ''}"
                + (f" (next: {t.get('next_action')})" if t.get("next_action") else "")
            )
        lines.extend(["", "# Active runs", ""])
        if not runs:
            lines.append("No in-flight runs.")
        for r in runs:
            lines.append(f"- `{r.get('run_id')}` {r.get('status')} tokens={r.get('tokens_in') or 0}/{r.get('tokens_out') or 0}")
        return {"ok": True, "kind": "local", "markdown": "\n".join(lines)}
    if cmd == "goal":
        from memory.chat_log import get_chat_meta, set_chat_goal

        if not chat_id:
            return {"ok": False, "kind": "local", "markdown": "No active chat."}
        if extra.lower() in {"clear", "off", "stop"}:
            set_chat_goal(chat_id, "")
            return {"ok": True, "kind": "local", "markdown": "Goal cleared.", "reload": True}
        if not extra:
            meta = get_chat_meta(chat_id)
            g = meta.get("goal_condition") or ""
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"**Goal:** {g}" if g else "No goal set. `/goal tests pass` keeps the condition on this chat.",
            }
        set_chat_goal(chat_id, extra)
        return {
            "ok": True,
            "kind": "local",
            "markdown": f"Goal set: **{extra}**. After each turn Prometheus runs the critic once against this condition. Use `/loop` to keep checking, or `/goal clear`.",
            "reload": True,
        }
    if cmd == "model":
        from config import get_llm_provider, set_llm_provider

        if not extra:
            return {"ok": True, "kind": "local", "markdown": f"Current model provider: **{get_llm_provider()}** (`openai` / `xai` / `anthropic` / `deepseek` / `glm` / `kimi` / `local`)."}
        try:
            set_llm_provider(extra)
        except ValueError as e:
            return {"ok": False, "kind": "local", "markdown": str(e)}
        return {"ok": True, "kind": "local", "markdown": f"Provider is now **{get_llm_provider()}**.", "set_provider": extra.lower()}
    if cmd == "cd":
        from tools.workspace_io import link_workspace, status as ws_status

        if not extra:
            st = ws_status()
            return {
                "ok": True,
                "kind": "local",
                "markdown": f"Workspace: `{st.get('path') or '(none linked)'}`",
            }
        out = link_workspace(extra)
        if not out.get("ok"):
            return {"ok": False, "kind": "local", "markdown": out.get("error") or "could not link"}
        return {"ok": True, "kind": "local", "markdown": f"Linked workspace `{out.get('path')}`."}
    if cmd == "effort":
        # F18: /effort is reasoning effort, not the spend cap. Use /spend for caps.
        from agents.models.effort import capability, normalize_effort
        from config import get_llm_provider, get_model_generation, set_model_generation

        provider = get_llm_provider()
        cap = capability(provider)
        efforts = [row["id"] for row in (cap.get("efforts") or [])]
        if not extra:
            cur = get_model_generation(provider)
            if not efforts:
                return {
                    "ok": True,
                    "kind": "local",
                    "markdown": (
                        f"**{provider}** has no reasoning-effort control. "
                        "Token budgets: `/spend low|medium|high|max`."
                    ),
                    "effort": "",
                    "provider": provider,
                }
            return {
                "ok": True,
                "kind": "local",
                "markdown": (
                    f"Reasoning effort for **{provider}**: **{cur.get('effort') or cap.get('default') or '(none)'}**. "
                    f"Set `/effort {'|'.join(efforts)}`. Token budgets: `/spend`."
                ),
                "effort": cur.get("effort") or "",
                "provider": provider,
            }
        key = extra.lower().split()[0]
        if key not in efforts:
            return {
                "ok": False,
                "kind": "local",
                "markdown": (
                    f"Use `/effort {'|'.join(efforts)}` for {provider}. "
                    "For the token spend cap use `/spend low|medium|high|max`."
                ),
            }
        chosen = normalize_effort(provider, key)
        saved = set_model_generation(provider, effort=chosen)
        return {
            "ok": True,
            "kind": "local",
            "markdown": f"Reasoning effort for **{provider}** is now **{saved.get('effort')}**.",
            "effort": saved.get("effort") or "",
            "provider": provider,
            "set_effort": saved.get("effort") or "",
        }
    if cmd == "spend":
        from config import get_spend_limits, set_spend_limits

        table = {"low": 20_000, "medium": 80_000, "high": 200_000, "max": 400_000}
        if not extra:
            cur = get_spend_limits()
            return {
                "ok": True,
                "kind": "local",
                "markdown": (
                    f"Spend cap: **{cur.get('max_tokens_per_run')}** tokens/run. "
                    "Set `/spend low|medium|high|max`. Reasoning effort: `/effort`."
                ),
            }
        key = extra.lower().split()[0]
        if key not in table:
            return {"ok": False, "kind": "local", "markdown": "Use `/spend low`, `medium`, `high`, or `max`."}
        set_spend_limits(max_tokens_per_run=table[key], warn_tokens=table[key] // 2)
        return {
            "ok": True,
            "kind": "local",
            "markdown": f"Spend cap is now **{table[key]}** tokens per run ({key}).",
            "spend_cap": table[key],
        }
    if cmd == "notify":
        return {
            "ok": True,
            "kind": "notify",
            "markdown": "Desktop notifications: Prometheus will alert you when a run finishes or needs approval if this tab is in the background.",
        }
    if cmd == "canvas":
        from tools.canvas_store import (
            create_canvas,
            get_canvas,
            list_canvases,
            mint_share_token,
            update_canvas,
        )

        parts = (extra or "").strip().split(maxsplit=1)
        sub = (parts[0] if parts else "").lower()
        rest = parts[1] if len(parts) > 1 else ""
        if sub in {"", "list"}:
            rows = list_canvases(chat_id=chat_id or "", limit=20).get("canvases") or []
            if not rows:
                return {
                    "ok": True,
                    "kind": "local",
                    "markdown": (
                        "No canvases yet. `/canvas new Title` then paste body on following lines, "
                        "or ask the agent to `write_canvas`. Pin a chat preview with Open on canvas."
                    ),
                }
            lines = ["# Canvases", ""]
            for row in rows:
                shared = " · shared" if row.get("shared") else ""
                lines.append(f"- `{row.get('id')}` **{row.get('title')}** ({row.get('kind')}){shared}")
            lines.extend(["", "`/canvas open <id>`, `/canvas share <id>`"])
            return {"ok": True, "kind": "local", "markdown": "\n".join(lines), "canvases": rows}
        if sub in {"new", "create"}:
            title = rest.strip() or "Canvas"
            created = create_canvas(title=title, kind="markdown", body="", chat_id=chat_id or "", source="slash")
            if not created.get("ok"):
                return {"ok": False, "kind": "local", "markdown": created.get("error") or "Could not create canvas."}
            cid = created["canvas"]["id"]
            return {
                "ok": True,
                "kind": "canvas",
                "markdown": f"Created canvas **{title}** (`{cid}`). Open it in the canvas panel.",
                "canvas_id": cid,
                "canvas": created["canvas"],
            }
        if sub == "open":
            cid = rest.strip().split()[0] if rest.strip() else ""
            got = get_canvas(cid)
            if not got.get("ok"):
                return {"ok": False, "kind": "local", "markdown": got.get("error") or "Canvas not found."}
            return {
                "ok": True,
                "kind": "canvas",
                "markdown": f"Opening **{got['canvas'].get('title')}** (`{cid}`).",
                "canvas_id": cid,
                "canvas": got["canvas"],
            }
        if sub == "share":
            cid = rest.strip().split()[0] if rest.strip() else ""
            shared = mint_share_token(cid)
            if not shared.get("ok"):
                return {"ok": False, "kind": "local", "markdown": shared.get("error") or "Share failed."}
            path = shared.get("path") or ""
            return {
                "ok": True,
                "kind": "canvas",
                "markdown": (
                    f"Share link for `{cid}`: `{path}`\n\n"
                    "Anyone with that local URL can read this canvas while Prometheus is running. "
                    "It is not a cloud publish."
                ),
                "canvas_id": cid,
                "share_path": path,
                "token": shared.get("token"),
            }
        if sub == "set" and rest:
            # `/canvas set <id> kind=html` then body on same line after --
            token, _, payload = rest.partition(" ")
            kind = "markdown"
            body = payload
            if "kind=" in payload:
                head, _, tail = payload.partition(" ")
                if head.startswith("kind="):
                    kind = head.split("=", 1)[1] or kind
                    body = tail
            updated = update_canvas(token.strip(), kind=kind, body=body)
            if not updated.get("ok"):
                return {"ok": False, "kind": "local", "markdown": updated.get("error") or "Update failed."}
            return {
                "ok": True,
                "kind": "canvas",
                "markdown": f"Updated canvas `{token.strip()}`.",
                "canvas_id": token.strip(),
                "canvas": updated["canvas"],
            }
        return {
            "ok": False,
            "kind": "local",
            "markdown": "Usage: `/canvas list|new [title]|open <id>|share <id>|set <id> [kind=html] <body>`.",
        }
    if cmd == "skill":
        token, _, rest = extra.partition(" ")
        resolved = resolve_named(token, rest, root or None)
        if not resolved.get("ok"):
            return {"ok": False, "kind": "unknown", "markdown": resolved.get("error") or "unknown skill"}
        return {"ok": True, "kind": "prompt", "prompt": resolved["prompt"], "name": resolved.get("name")}

    resolved = resolve_named(cmd, extra, root or None)
    if resolved.get("ok"):
        return {"ok": True, "kind": "prompt", "prompt": resolved["prompt"], "name": resolved.get("name")}
    return {"ok": False, "kind": "unknown", "error": f"unknown command /{cmd}"}
