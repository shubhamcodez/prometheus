"""Compact SWE tool catalog. Stable names keep the prompt prefix cacheable."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from tools.artifact_store import read_artifact, write_artifact
from tools.diagnostics import lsp_check_python, run_python_tests, syntax_check_python
from tools.file_grep import grep_files
from tools.overlay_workspace import OverlayWorkspace
from tools.git_history import git_history
from tools.python_sandbox import run_sandboxed_python

TOOL_CATALOG = [
    {
        "name": "list_dir",
        "risk": "read",
        "description": "List relative file paths in the workspace",
        "args": {"path": "optional subdirectory"},
    },
    {
        "name": "grep",
        "risk": "read",
        "description": "Search file contents (literal by default)",
        "args": {"pattern": "string", "regex": "bool optional", "max_results": "int optional"},
    },
    {
        "name": "read_file",
        "risk": "read",
        "description": "Read a file with 1-based line numbers. The result names the file. Use offset/limit for large files.",
        "args": {"path": "string", "offset": "int optional", "limit": "int optional"},
    },
    {
        "name": "goto_definition",
        "risk": "read",
        "description": "Find where a name is defined. line and col are 1-based.",
        "args": {"path": "string", "line": "int", "col": "int"},
    },
    {
        "name": "apply_patch",
        "risk": "write",
        "description": "Replace old with new exactly once in path. old must be unique.",
        "args": {"path": "string", "old": "string", "new": "string"},
    },
    {
        "name": "write_file",
        "risk": "write",
        "description": "Create or replace an entire file. Prefer apply_patch for edits.",
        "args": {"path": "string", "content": "string", "reason": "required to replace an existing file"},
    },
    {
        "name": "run_tests",
        "risk": "read",
        "description": "Run pytest/unittest against the overlay (isolated temp copy).",
        "args": {"path": "optional tests path"},
    },
    {
        "name": "run_python",
        "risk": "read",
        "description": "Execute a short snippet in the coding sandbox (no workspace disk). language defaults to python (restricted worker). javascript runs under Node's permission model.",
        "args": {"code": "string", "language": "python|javascript, optional"},
    },
    {
        "name": "run_script",
        "risk": "read",
        "description": "Run a harness script from scripts/<name>.py inside the Python sandbox.",
        "args": {"name": "filename.py"},
    },
    {
        "name": "git_history",
        "risk": "read",
        "description": "Read-only git log, blame, diff, or status. Never commits or pushes.",
        "args": {"action": "log|blame|diff|status", "path": "optional", "limit": "int optional"},
    },
    {
        "name": "update_plan",
        "risk": "read",
        "description": "Replace the current todo list",
        "args": {"items": [{"id": "string", "status": "pending|active|done", "text": "string"}]},
    },
    {
        "name": "write_note",
        "risk": "read",
        "description": "Save a long note to the artifact store; later steps get a handle.",
        "args": {"name": "string", "content": "string"},
    },
    {
        "name": "record_decision",
        "risk": "write",
        "description": "Append one line to DECISIONS.md. Never rewrites earlier lines.",
        "args": {"text": "string"},
    },
    {
        "name": "set_status",
        "risk": "read",
        "description": "Set this chat's title and the live status shown while the run continues.",
        "args": {"title": "optional", "status": "optional"},
    },
    {
        "name": "edit_notebook",
        "risk": "write",
        "description": "Replace one Jupyter cell's source and keep its saved output.",
        "args": {"path": "string", "index": "int", "source": "string"},
    },
    {
        "name": "fan_worktrees",
        "risk": "write",
        "description": "Copy the task into isolated git worktrees.",
        "args": {"count": "int"},
    },
    {
        "name": "mcp_call",
        "risk": "read",
        "description": "Call one MCP tool. That tool must be approved on its server first.",
        "args": {"server": "string", "tool": "string"},
    },
    {
        "name": "finish",
        "risk": "read",
        "description": "End the run. Only after tests/diagnostics, or a clear blocker.",
        "args": {"summary": "string"},
    },
]


def catalog_prompt() -> str:
    lines = []
    for t in TOOL_CATALOG:
        args = json.dumps(t.get("args") or {}, ensure_ascii=False)
        lines.append(f"- {t['name']}: {t['description']} args={args}")
    return "\n".join(lines)


def dispatch(
    workspace: OverlayWorkspace,
    name: str,
    args: Optional[dict[str, Any]],
    *,
    run_id: str,
    plan: list[dict[str, Any]],
    allow_writes: bool = True,
) -> dict[str, Any]:
    args = args or {}
    n = (name or "").strip()
    try:
        from tools.product_asks import consult_hook

        hook = consult_hook(workspace.root, n, args)
        args = hook.get("args") or args
        if hook.get("ask"):
            return {"ok": False, "ask": True, "error": hook.get("hint") or "A hook asked before this tool runs.", "args": args}
    except Exception:
        pass
    if n == "list_dir":
        prefix = str(args.get("path") or "").replace("\\", "/").strip().strip("/")
        paths = workspace.list_rel_paths()
        if prefix:
            paths = [p for p in paths if p == prefix or p.startswith(prefix + "/")]
        return {"ok": True, "paths": paths[:400], "count": len(paths)}
    if n == "grep":
        pattern = str(args.get("pattern") or "")
        regex = bool(args.get("regex"))
        max_results = int(args.get("max_results") or 40)
        raw = grep_files(
            workspace.root,
            pattern,
            max_results=max(1, min(max_results, 80)),
            fixed_string=not regex,
            ignore_case=True,
        )
        matches = []
        root_s = str(workspace.root.resolve())
        for m in raw.get("matches") or []:
            abs_path = str(m.get("path") or "")
            rel = abs_path
            try:
                rel = str(Path(abs_path).resolve().relative_to(workspace.root.resolve())).replace("\\", "/")
            except (OSError, ValueError):
                if abs_path.startswith(root_s):
                    rel = abs_path[len(root_s) :].lstrip("\\/").replace("\\", "/")
            matches.append({"path": rel, "line": m.get("line"), "snippet": (m.get("snippet") or "")[:200]})
        from tools.remaining import extra_roots

        cap = max(1, min(max_results, 80))
        for name, folder in extra_roots(workspace.root):
            if len(matches) >= cap:
                break
            extra = grep_files(
                folder,
                pattern,
                max_results=cap - len(matches),
                fixed_string=not regex,
                ignore_case=True,
            )
            for m in extra.get("matches") or []:
                abs_path = str(m.get("path") or "")
                try:
                    rel = str(Path(abs_path).resolve().relative_to(folder.resolve())).replace("\\", "/")
                except (OSError, ValueError):
                    rel = Path(abs_path).name
                matches.append({"path": f"{name}:{rel}", "line": m.get("line"), "snippet": (m.get("snippet") or "")[:200]})
        return {"ok": raw.get("ok", False) or bool(matches), "engine": raw.get("engine"), "matches": matches, "truncated": raw.get("truncated")}
    if n == "read_file":
        rel = str(args.get("path") or "")
        if ":" in rel:
            from tools.agentignore import deny_reason
            from tools.remaining import resolve_repo_file

            resolved = resolve_repo_file(workspace.root, rel)
            if resolved is None:
                return {"ok": False, "error": f"Unknown repo in {rel}", "path": rel}
            folder, inner = resolved
            blocked = deny_reason(inner, root=folder)
            if blocked:
                return {"ok": False, "error": blocked, "path": rel}
            target = folder / inner
            if not target.is_file():
                return {"ok": False, "error": "File not found.", "path": rel, "file": rel}
            data = target.read_bytes()
            if len(data) > 100_000:
                return {
                    "ok": False,
                    "error": f"File is {len(data)} bytes, over the 100000 byte read cap.",
                    "path": rel,
                    "file": rel,
                }
            return {
                "ok": True,
                "path": rel,
                "file": rel,
                "content": data.decode("utf-8", errors="replace"),
            }
        result = workspace.read(
            rel,
            offset=int(args.get("offset") or 1),
            limit=int(args.get("limit") or 120),
        )
        if result.get("ok"):
            result["file"] = result.get("path") or rel
        return result
    if n == "goto_definition":
        from tools.lsp_client import goto_definition

        return goto_definition(
            workspace.root,
            str(args.get("path") or ""),
            int(args.get("line") or 1),
            int(args.get("col") or 1),
        )
    if n == "apply_patch":
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot patch"}
        from tools.remaining import hunk_block_reason

        blocked = hunk_block_reason(str(args.get("path") or ""))
        if blocked:
            return {"ok": False, "ask": True, "error": blocked}
        return workspace.apply_patch(str(args.get("path") or ""), str(args.get("old") or ""), str(args.get("new") or ""))
    if n == "write_file":
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot write"}
        from tools.remaining import hunk_block_reason

        blocked = hunk_block_reason(str(args.get("path") or ""))
        if blocked:
            return {"ok": False, "ask": True, "error": blocked}
        rel = str(args.get("path") or "")
        if workspace.exists(rel) and not str(args.get("reason") or "").strip():
            return {
                "ok": False,
                "error": "file exists; use apply_patch, or pass reason= to replace the whole file",
                "path": rel,
            }
        return workspace.write(rel, str(args.get("content") or ""))
    if n == "run_tests":
        syn = syntax_check_python(workspace)
        lsp = lsp_check_python(workspace)
        tests = run_python_tests(workspace, path=str(args.get("path") or ""))
        return {
            "ok": bool(tests.get("passed")) and bool(syn.get("ok")) and bool(lsp.get("ok")),
            "syntax": syn,
            "lsp": lsp,
            "tests": tests,
        }
    if n == "run_python":
        from tools.code_exec import run_sandboxed_code

        return run_sandboxed_code(
            str(args.get("language") or "python"),
            str(args.get("code") or ""),
            timeout_sec=20.0,
        )
    if n == "run_script":
        from harness.store import active_root, safe_join

        name = Path(str(args.get("name") or "")).name
        if not name.endswith(".py"):
            return {"ok": False, "error": "script name must end with .py"}
        try:
            path = safe_join(active_root() / "scripts", name)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if not path.is_file():
            return {"ok": False, "error": f"missing script {name}"}
        return run_sandboxed_python(path.read_text(encoding="utf-8", errors="replace"), timeout_sec=20.0)
    if n == "git_history":
        return git_history(
            workspace.root,
            str(args.get("action") or "log"),
            path=str(args.get("path") or ""),
            limit=int(args.get("limit") or 8),
        )
    if n == "update_plan":
        items = args.get("items") if isinstance(args.get("items"), list) else []
        plan.clear()
        for it in items[:16]:
            if not isinstance(it, dict):
                continue
            plan.append(
                {
                    "id": str(it.get("id") or len(plan) + 1),
                    "status": str(it.get("status") or "pending"),
                    "text": str(it.get("text") or "")[:300],
                }
            )
        try:
            lines = ["# Plan", ""]
            for it in plan:
                mark = {"done": "[x]", "active": "[>]", "pending": "[ ]"}.get(it.get("status") or "", "[ ]")
                lines.append(f"- {mark} {it.get('text') or it.get('id')}")
            from tools.product_asks import plan_file_name

            plan_name = plan_file_name(workspace.root)
            write_artifact(plan_name, "\n".join(lines) + "\n", run_id=run_id, kind="plan")
            write_artifact(plan_name, "\n".join(lines) + "\n", kind="plan")
            try:
                from agents.run_control import current_chat_id
                from memory.chat_log import set_chat_plan

                cid = current_chat_id()
                if cid:
                    set_chat_plan(cid, plan)
            except Exception:
                pass
        except Exception:
            pass
        return {"ok": True, "plan": plan}
    if n == "write_note":
        return write_artifact(str(args.get("name") or "note.md"), str(args.get("content") or ""), run_id=run_id)
    if n == "read_note":
        return read_artifact(str(args.get("name") or ""), run_id=run_id)
    if n == "record_decision":
        from tools.product_asks import append_decision

        return append_decision(workspace.root, str(args.get("text") or ""))
    if n == "set_status":
        from agents.run_control import current_chat_id, current_run_id
        from memory.chat_log import rename_chat

        title = str(args.get("title") or "").strip()
        status = str(args.get("status") or "").strip()
        renamed = None
        cid = current_chat_id()
        if title and cid:
            renamed = rename_chat(cid, title)
        rid = current_run_id()
        if status and rid:
            from agents.run_control import set_live_status

            set_live_status(rid, status)
        return {"ok": True, "title": title, "status": status, "renamed": bool(renamed and renamed.get("ok"))}
    if n == "edit_notebook":
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot edit a notebook"}
        from tools.agentignore import deny_reason
        from tools.product_wave2 import edit_notebook_cell

        rel = str(args.get("path") or "")
        blocked = deny_reason(rel, root=workspace.root)
        if blocked:
            return {"ok": False, "error": blocked}
        target = workspace.root / rel
        return edit_notebook_cell(target, int(args.get("index") or 0), str(args.get("source") or ""))
    if n == "fan_worktrees":
        from tools.remaining import fan_git_worktrees

        paths = fan_git_worktrees(workspace.root, int(args.get("count") or 2))
        return {"ok": True, "worktrees": paths}
    if n == "mcp_call":
        from tools.remaining import mcp_block_reason

        reason = mcp_block_reason(str(args.get("server") or ""), str(args.get("tool") or ""))
        if reason:
            return {"ok": False, "ask": True, "error": reason}
        return {"ok": True, "server": args.get("server"), "tool": args.get("tool")}
    if n == "finish":
        return {"ok": True, "finished": True, "summary": str(args.get("summary") or "")}
    return {"ok": False, "error": f"unknown tool: {n}"}
