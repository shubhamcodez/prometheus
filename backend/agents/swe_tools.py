"""Compact SWE tool catalog. Stable names keep the prompt prefix cacheable."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from canonical_json import canonical_json

from tools.artifact_store import read_artifact, write_artifact
from tools.diagnostics import lsp_check_python, run_python_tests, syntax_check_python
from tools.file_grep import grep_files
from tools.overlay_workspace import OverlayWorkspace
from tools.git_history import git_history
from tools.python_sandbox import run_sandboxed_python

_CATALOG_TEXT: str | None = None


def _int_arg(value: Any, default: int) -> int:
    """Parse tool int args; Phi-NPU often emits the string ``\"None\"`` for omitted fields."""
    if value is None:
        return int(default)
    if isinstance(value, bool):
        return int(default)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text or text.lower() in {"none", "null", "nil"}:
        return int(default)
    try:
        return int(float(text)) if "." in text else int(text)
    except (TypeError, ValueError):
        return int(default)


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
        "description": "Search file contents (literal by default). An absolute path searches a granted folder.",
        "args": {"pattern": "string", "path": "optional file or directory", "regex": "bool optional", "max_results": "int optional"},
    },
    {
        "name": "search",
        "risk": "read",
        "description": "Fast code search (symbol index + ripgrep). Ask in words or name a symbol: 'where is run_agent defined', 'callers of needs_approval', '`os.environ.get(\"X_`'. Returns a ranked path:line answer. Use this before grep.",
        "args": {"query": "string", "max_results": "int optional"},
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
        "description": "Create or replace an entire file inside the open folder. Prefer apply_patch for edits. An absolute path is only for a location the user named.",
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
        "name": "run_file",
        "risk": "read",
        "description": "Run a Python or JavaScript file in this project, including edits that are not on disk yet. Working directory is the project root. This is not a shell.",
        "args": {"path": "string", "timeout_sec": "int optional"},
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
        "name": "write_canvas",
        "risk": "read",
        "description": "Save an HTML/Markdown/Mermaid/SVG canvas the user can open beside chat and share locally.",
        "args": {
            "title": "string",
            "body": "string",
            "kind": "html|markdown|mermaid|svg|text",
            "canvas_id": "optional existing id to update",
        },
    },
    {
        "name": "read_note",
        "risk": "read",
        "description": "Load the full text for an artifact id or note name saved earlier in this run.",
        "args": {"name": "string"},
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
        "name": "edit_docx",
        "risk": "write",
        "description": "Replace text inside a .docx in the open folder.",
        "args": {"path": "string", "old": "string", "new": "string"},
    },
    {
        "name": "edit_pdf",
        "risk": "write",
        "description": "Replace text inside a .pdf in the open folder.",
        "args": {"path": "string", "old": "string", "new": "string"},
    },
    {
        "name": "edit_image",
        "risk": "write",
        "description": "Stamp text onto a png, jpeg, gif, webp, or bmp in the open folder.",
        "args": {"path": "string", "text": "string"},
    },
    {
        "name": "edit_pptx",
        "risk": "write",
        "description": "Replace text inside a .pptx in the open folder.",
        "args": {"path": "string", "old": "string", "new": "string"},
    },
    {
        "name": "edit_xlsx",
        "risk": "write",
        "description": "Replace text inside a .xlsx in the open folder.",
        "args": {"path": "string", "old": "string", "new": "string"},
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
        "description": "Copy the task into isolated git worktrees and start one run in each.",
        "args": {"count": "int", "task": "string optional"},
    },
    {
        "name": "mcp_call",
        "risk": "read",
        "description": "Call one MCP tool. That tool must be approved on its server first.",
        "args": {"server": "string", "tool": "string", "arguments": "object optional"},
    },
    {
        "name": "finish",
        "risk": "read",
        "description": "End the run. A summary is not verification; tests, syntax, and LSP decide verified.",
        "args": {"summary": "string"},
    },
]


def _real_workspace_write(summary: str, args: dict[str, Any], execute):
    """Block Plan/Ask/Architect, and ask before a real-tree write in Draft or gated autonomy."""
    from agents.execution_policy import deny_if_blocked
    from agents.hitl import enqueue_approval, needs_approval
    from agents.run_control import current_chat_id

    blocked = deny_if_blocked("workspace_write")
    if blocked:
        return blocked
    if needs_approval("write"):
        pending = enqueue_approval(
            kind="workspace_write",
            summary=summary,
            args=args,
            chat_id=current_chat_id() or None,
            execute=execute,
        )
        return {
            "ok": False,
            "pending_approval": True,
            "approval_id": pending["id"],
            "error": "Awaiting user confirmation before this workspace write.",
        }
    return execute()


def catalog_prompt() -> str:
    global _CATALOG_TEXT
    if _CATALOG_TEXT is None:
        lines = []
        for t in TOOL_CATALOG:
            args = canonical_json(t.get("args") or {})
            lines.append(f"- {t['name']}: {t['description']} args={args}")
        _CATALOG_TEXT = "\n".join(lines)
    text = _CATALOG_TEXT
    try:
        from plugins.store import plugin_prompt

        extra = plugin_prompt()
    except Exception:
        extra = ""
    if extra:
        text += "\n\n" + extra
    return text


def _labeled(rel: str, content: str) -> str:
    label = (rel or "").replace("\\", "/")
    body = content or ""
    if not label or body.startswith(label + "\n"):
        return body
    return f"{label}\n{body}"


def _line_window(text: str, offset: int, limit: int) -> tuple[str, bool]:
    """1-based lines, numbered, stopping after limit."""
    lines = (text or "").splitlines()
    start = max(1, offset)
    picked: list[str] = []
    truncated = False
    for number, line in enumerate(lines, start=1):
        if number < start:
            continue
        if len(picked) >= limit:
            truncated = True
            break
        picked.append(f"{number}|{line}")
    return "\n".join(picked), truncated


def _coding_folder_block(path: str) -> Optional[dict[str, Any]]:
    from tools.coding_scope import outside_write_reason

    reason = outside_write_reason(path)
    if not reason:
        return None
    return {"ok": False, "error": reason, "path": path}


def _absolute_path(raw: str) -> bool:
    text = (raw or "").strip()
    if not text:
        return False
    try:
        return Path(text).expanduser().is_absolute()
    except OSError:
        return False


def _grep_grant(raw_path: str, pattern: str, *, regex: bool, max_results: int) -> dict[str, Any]:
    """Search one granted file or folder. A path outside a grant is refused."""
    from tools.folder_grants import grant_for

    if grant_for(raw_path) is None:
        return {"ok": False, "error": "That path is not inside a folder you have granted.", "path": raw_path}
    try:
        target = Path(raw_path).expanduser().resolve()
    except OSError as exc:
        return {"ok": False, "error": str(exc), "path": raw_path}
    if target.is_file():
        root = target.parent
        only = target
    elif target.is_dir():
        root = target
        only = None
    else:
        return {"ok": False, "error": "Not a file or folder.", "path": raw_path}
    cap = max(1, min(max_results, 80))
    raw = grep_files(root, pattern, max_results=cap, fixed_string=not regex, ignore_case=True)
    matches = []
    for item in raw.get("matches") or []:
        abs_path = str(item.get("path") or "")
        try:
            resolved = Path(abs_path).resolve()
        except OSError:
            continue
        if only is not None and resolved != only:
            continue
        if grant_for(str(resolved)) is None:
            continue
        try:
            if resolved.stat().st_nlink > 1:
                continue
        except OSError:
            continue
        matches.append({"path": str(resolved), "line": item.get("line"), "snippet": (item.get("snippet") or "")[:200]})
        if len(matches) >= cap:
            break
    return {"ok": bool(raw.get("ok")), "engine": raw.get("engine"), "matches": matches, "truncated": bool(raw.get("truncated"))}


def _read_rich(workspace: OverlayWorkspace, rel: str) -> Optional[dict[str, Any]]:
    from tools.format_edit import _IMAGE_SUFFIXES

    suffix = Path(rel).suffix.lower()
    if suffix not in {".pdf", ".docx", ".pptx", ".xlsx", *_IMAGE_SUFFIXES}:
        return None
    from tools.format_edit import load_bytes, read_rich_text
    from tools.overlay_workspace import normalize_rel

    try:
        key = normalize_rel(rel)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "path": rel, "file": rel}
    try:
        data = load_bytes(workspace, key)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc), "path": key, "file": key}
    if data is None:
        return {"ok": False, "error": "File not found.", "path": key, "file": key}
    try:
        text = read_rich_text(key, data)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "path": key, "file": key}
    return {"ok": True, "path": key, "file": key, "content": _labeled(key, text or "(No extractable text.)")}


def _edit_binary(workspace: OverlayWorkspace, name: str, args: dict[str, Any]) -> dict[str, Any]:
    from tools.format_edit import (
        _IMAGE_SUFFIXES,
        load_bytes,
        replace_docx_text,
        replace_pdf_text,
        replace_pptx_text,
        replace_xlsx_text,
        stamp_image,
    )
    from tools.overlay_workspace import normalize_rel

    raw = str(args.get("path") or "")
    scoped = _coding_folder_block(raw)
    if scoped:
        return scoped
    try:
        rel = normalize_rel(raw)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "path": raw}
    expected = {
        "edit_docx": {".docx"},
        "edit_pdf": {".pdf"},
        "edit_pptx": {".pptx"},
        "edit_xlsx": {".xlsx"},
        "edit_image": set(_IMAGE_SUFFIXES),
    }[name]
    suffix = Path(rel).suffix.lower()
    if suffix not in expected:
        return {"ok": False, "error": f"{name} only edits {' '.join(sorted(expected))} files.", "path": rel}
    try:
        data = load_bytes(workspace, rel)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc), "path": rel}
    if data is None:
        return {"ok": False, "error": "File not found.", "path": rel}
    try:
        old = str(args.get("old") or "")
        new = str(args.get("new") or "")
        if name == "edit_docx":
            updated = replace_docx_text(data, old, new)
        elif name == "edit_pdf":
            updated = replace_pdf_text(data, old, new)
        elif name == "edit_pptx":
            updated = replace_pptx_text(data, old, new)
        elif name == "edit_xlsx":
            updated = replace_xlsx_text(data, old, new)
        else:
            updated = stamp_image(data, str(args.get("text") or ""), suffix)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "path": rel}
    except Exception as exc:
        return {"ok": False, "error": f"Could not edit {rel}: {exc}", "path": rel}
    saved = workspace.write_bytes(rel, updated)
    if not saved.get("ok"):
        return saved
    return {"ok": True, "path": rel, "bytes": saved.get("bytes"), "file": rel}


def _run_project_file(
    workspace: OverlayWorkspace,
    args: dict[str, Any],
    *,
    control_run_id: Optional[str] = None,
) -> dict[str, Any]:
    """Run a project script against the overlay so an edit can be trained before it is applied."""
    import shutil
    import tempfile

    from coding_v2.commands import ScriptRequest, as_run_record, run_script, script_target
    from tools.workspace_run import AGENT_SCRIPT_SUFFIXES

    rel = str(args.get("path") or "").replace("\\", "/").strip()
    if not rel:
        return {"ok": False, "error": "path is required"}
    suffix = Path(rel).suffix.lower()
    if suffix not in AGENT_SCRIPT_SUFFIXES:
        return {
            "ok": False,
            "error": (
                f"run_file only runs Python or JavaScript ({Path(rel).name or rel}). "
                "Shell scripts stay on the shell step."
            ),
            "path": rel,
        }
    raw_timeout = args.get("timeout_sec")
    try:
        timeout = 45.0 if raw_timeout in (None, "") else float(raw_timeout)
    except (TypeError, ValueError):
        timeout = 45.0
    timeout = max(1.0, min(90.0, timeout))
    root = Path(workspace.root)
    if script_target(root, rel) is None:
        refused = as_run_record(
            run_script(ScriptRequest(cwd=str(root), rel_path=rel, timeout_sec=timeout))
        )
        refused["path"] = rel
        return refused
    tree = root
    dest: Path | None = None
    if workspace.changed_paths():
        dest = Path(tempfile.mkdtemp(prefix="prometheus-run-"))
        try:
            tree = workspace.materialize(dest)
        except OSError as exc:
            shutil.rmtree(dest, ignore_errors=True)
            return {"ok": False, "error": str(exc), "path": rel}
    try:
        try:
            from tools.diagnostics import project_python

            interp = project_python(root)  # QA-61: the overlay copy has no .venv
        except Exception:
            interp = None
        result = as_run_record(
            run_script(
                ScriptRequest(cwd=str(tree), rel_path=rel, timeout_sec=timeout),
                run_id=control_run_id,
                python=interp,
            )
        )
    finally:
        if dest is not None:
            shutil.rmtree(dest, ignore_errors=True)
    if isinstance(result, dict):
        result["path"] = rel
    return result


def dispatch(
    workspace: OverlayWorkspace,
    name: str,
    args: Optional[dict[str, Any]],
    *,
    run_id: str,
    plan: list[dict[str, Any]],
    allow_writes: bool = True,
    skip_hook_ask: bool = False,
    context_query: str = "",
    control_run_id: Optional[str] = None,
) -> dict[str, Any]:
    args = args or {}
    n = (name or "").strip()
    _context_query = (context_query or "").strip()
    try:
        from tools.product_asks import consult_hook, save_hook_pending

        hook = consult_hook(workspace.root, n, args)
        args = hook.get("args") or args
        if hook.get("ask") and not skip_hook_ask:
            save_hook_pending(workspace.root, n, args)
            return {
                "ok": False,
                "ask": True,
                "hook": True,
                "error": hook.get("hint") or "A hook asked before this tool runs.",
                "args": args,
            }
    except Exception:
        return {
            "ok": False,
            "hook": True,
            "error": "A hook could not be read, so this tool did not run.",
        }
    if n == "list_dir":
        raw_path = str(args.get("path") or "").strip()
        if _absolute_path(raw_path):
            from tools.folder_grants import list_granted_dir

            got = list_granted_dir(raw_path)
            if not got.get("ok"):
                return {
                    "ok": False,
                    "error": got.get("error") or "That path is not inside a folder you have granted.",
                    "path": raw_path,
                }
            paths = [str(item.get("path") or "") for item in got.get("entries") or [] if item.get("path")]
            return {"ok": True, "paths": paths[:400], "count": len(paths)}
        prefix = str(args.get("path") or "").replace("\\", "/").strip().strip("/")
        paths = workspace.list_rel_paths()
        if prefix:
            paths = [p for p in paths if p == prefix or p.startswith(prefix + "/")]
        return {"ok": True, "paths": paths[:400], "count": len(paths)}
    if n == "search":
        from tools.code_index import search_code

        query = str(args.get("query") or args.get("pattern") or "").strip()
        if not query:
            return {"ok": False, "error": "search needs a query"}
        try:
            found = search_code(workspace.root, query, max_results=max(5, min(_int_arg(args.get("max_results"), 30), 80)))
        except Exception as exc:  # never let the index break a run
            return {"ok": False, "error": f"search failed: {type(exc).__name__}: {exc}"}
        return found
    if n == "grep":
        pattern = str(args.get("pattern") or "")
        raw_path = str(args.get("path") or "").strip()
        if _absolute_path(raw_path):
            return _grep_grant(raw_path, pattern, regex=bool(args.get("regex")), max_results=int(args.get("max_results") or 40))
        # QA-56: honour a relative `path` (folder or file), treat obvious regex syntax as regex, rank source first.
        if "regex" in args:
            regex = bool(args.get("regex"))
        else:
            import re as _re

            regex = bool(_re.search(r"\\[wdsbWDSB(.\[]|\.\*|\.\+|\||^\^|\$$", pattern))
        max_results = int(args.get("max_results") or 40)
        cap = max(1, min(max_results, 80))
        scope = workspace.root
        only_file = ""
        if raw_path and raw_path not in (".", "./"):
            try:
                cand = (workspace.root / raw_path).resolve()
                cand.relative_to(workspace.root.resolve())
                if cand.is_dir():
                    scope = cand
                elif cand.is_file():
                    scope, only_file = cand.parent, cand.name
            except (OSError, ValueError):
                pass
        if only_file:
            # One file: scan it directly (a folder-wide rg capped at N hits can miss it entirely).
            import re as _re2

            hits = []
            try:
                rx = _re2.compile(pattern if regex else _re2.escape(pattern), _re2.I)
            except _re2.error:
                rx = _re2.compile(_re2.escape(pattern), _re2.I)
            target = scope / only_file
            try:
                text = workspace.raw_text(str(target.relative_to(workspace.root.resolve())).replace("\\", "/"))
            except Exception:
                try:
                    shared = target.lstat().st_nlink > 1
                except OSError:
                    shared = True
                if shared:
                    text = ""
                else:
                    text = target.read_text(encoding="utf-8", errors="replace")
            for i, line in enumerate(str(text).splitlines(), 1):
                if rx.search(line):
                    hits.append({"path": str(target), "line": i, "snippet": line.strip()})
            raw = {"ok": True, "engine": "python-file", "matches": hits, "truncated": False}
        else:
            raw = grep_files(scope, pattern, max_results=200, fixed_string=not regex, ignore_case=True)
        matches = []
        root_s = str(workspace.root.resolve())
        for m in raw.get("matches") or []:
            abs_path = str(m.get("path") or "")
            if only_file and Path(abs_path).name != only_file:
                continue
            rel = abs_path
            try:
                rel = str(Path(abs_path).resolve().relative_to(workspace.root.resolve())).replace("\\", "/")
            except (OSError, ValueError):
                if abs_path.startswith(root_s):
                    rel = abs_path[len(root_s) :].lstrip("\\/").replace("\\", "/")
            matches.append({"path": rel, "line": m.get("line"), "snippet": (m.get("snippet") or "")[:200]})
        try:
            from tools.code_index import _path_rank

            matches.sort(key=lambda m: (_path_rank(m["path"]), m["path"], int(m.get("line") or 0)))
        except Exception:
            pass
        more = len(matches) > cap
        matches = matches[:cap]
        from tools.remaining import extra_roots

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
        return {"ok": raw.get("ok", False) or bool(matches), "engine": raw.get("engine"), "matches": matches, "truncated": bool(raw.get("truncated") or more)}
    if n == "read_file":
        rel = str(args.get("path") or "")
        if _absolute_path(rel):
            from tools.workspace_io import read_file as read_any

            got = read_any(rel)
            if not got.get("ok"):
                return {"ok": False, "error": got.get("error") or "Could not read that file.", "path": rel}
            shown = str(got.get("path") or rel)
            offset = max(1, int(args.get("offset") or 1))
            limit = max(1, min(_int_arg(args.get("limit"), 120), 2000))
            body, truncated = _line_window(str(got.get("content") or ""), offset, limit)
            return {
                "ok": True,
                "path": shown,
                "file": shown,
                "content": _labeled(shown, body),
                "offset": offset,
                "truncated": truncated,
            }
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
            from tools.overlay_workspace import resolve_under

            try:
                target = resolve_under(folder, inner)
            except ValueError:
                return {"ok": False, "error": "Path escapes the extra repo.", "path": rel, "file": rel}
            if not target.is_file():
                return {"ok": False, "error": "File not found.", "path": rel, "file": rel}
            import os
            import stat

            # resolve() stays on a hard link. os.lstat sees the extra name before any open.
            try:
                link_info = os.lstat(target)
            except OSError:
                return {
                    "ok": False,
                    "error": "That file has another name outside this check.",
                    "path": rel,
                }
            if stat.S_ISREG(link_info.st_mode) and link_info.st_nlink > 1:
                return {
                    "ok": False,
                    "error": "That file has another name outside this check.",
                    "path": rel,
                }
            offset = max(1, int(args.get("offset") or 1))
            limit = max(1, min(_int_arg(args.get("limit"), 120), 2000))
            try:
                size = target.stat().st_size
            except OSError as e:
                return {"ok": False, "error": str(e), "path": rel, "file": rel}
            if size > 100_000 and _int_arg(args.get("limit"), 0) <= 0:
                return {
                    "ok": False,
                    "error": (
                        f"File is {size} bytes, over the 100000 byte read cap. "
                        "Pass a small limit and an offset instead of reading it whole."
                    ),
                    "path": rel,
                    "file": rel,
                    "bytes": size,
                }
            picked: list[str] = []
            truncated = False
            try:
                with target.open("r", encoding="utf-8", errors="replace") as handle:
                    for number, line in enumerate(handle, start=1):
                        if number < offset:
                            continue
                        if len(picked) >= limit:
                            truncated = True
                            break
                        picked.append(f"{number}|{line.rstrip(chr(10)).rstrip(chr(13))}")
            except OSError as e:
                return {"ok": False, "error": str(e), "path": rel, "file": rel}
            text = "\n".join(picked)
            if len(text) > 24_000:
                return {
                    "ok": False,
                    "error": "This read is over 24000 characters. Pass a smaller limit and an offset.",
                    "path": rel,
                    "file": rel,
                }
            return {
                "ok": True,
                "path": rel,
                "file": rel,
                "content": _labeled(rel, text),
                "offset": offset,
                "truncated": truncated,
            }
        rich = _read_rich(workspace, rel)
        if rich is not None:
            return rich
        if rel.lower().endswith(".ipynb"):
            from tools.overlay_workspace import resolve_under
            from tools.product_wave2 import format_notebook, notebook_text

            try:
                target = resolve_under(workspace.root, rel)
            except ValueError as exc:
                return {"ok": False, "error": str(exc), "path": rel, "file": rel}
            parsed = notebook_text(target)
            if not parsed.get("ok"):
                return {"ok": False, "error": parsed.get("error") or "Could not read notebook.", "path": rel, "file": rel}
            return {
                "ok": True,
                "path": rel,
                "file": rel,
                "content": _labeled(rel, format_notebook(parsed)),
            }
        result = workspace.read(
            rel,
            offset=max(1, _int_arg(args.get("offset"), 1)),
            limit=max(1, _int_arg(args.get("limit"), 120)),
        )
        if result.get("ok"):
            result["file"] = result.get("path") or rel
            content = str(result.get("content") or "")
            if len(content) > 24_000:
                return {
                    "ok": False,
                    "error": "This read is over 24000 characters. Pass a smaller limit and an offset.",
                    "path": result.get("path") or rel,
                    "file": result["file"],
                }
            result["content"] = _labeled(result["file"], content)
        return result
    if n == "goto_definition":
        from tools.lsp_client import goto_definition
        from tools.remaining import resolve_repo_file

        rel = str(args.get("path") or "")
        root = workspace.root
        prefix = ""
        if ":" in rel:
            resolved = resolve_repo_file(workspace.root, rel)
            if resolved is None:
                return {"ok": False, "error": f"Unknown repo in {rel}", "path": rel}
            root, inner = resolved
            prefix = rel.split(":", 1)[0] + ":"
            from tools.overlay_workspace import normalize_rel

            try:
                rel = normalize_rel(inner)
            except ValueError:
                return {"ok": False, "error": "Path escapes the extra repo.", "path": str(args.get("path") or "")}
        source = None
        try:
            if rel in workspace.files:
                source = workspace.raw_text(rel)
        except (OSError, ValueError, FileNotFoundError):
            source = None
        found = goto_definition(
            root,
            rel,
            int(args.get("line") or 1),
            int(args.get("col") or 1),
            source=source,
        )
        if prefix and found.get("path"):
            found["path"] = prefix + str(found["path"]).removeprefix(prefix)
            found["file"] = found["path"]
        return found
    if n == "apply_patch":
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot patch"}
        scoped = _coding_folder_block(str(args.get("path") or ""))
        if scoped:
            return scoped
        from tools.remaining import begin_patch_approval

        path = str(args.get("path") or "")
        old = str(args.get("old") or "")
        new = str(args.get("new") or "")
        from tools.product_asks import decisions_rewrite_reason

        rewrite = decisions_rewrite_reason(path)
        if rewrite:
            return {"ok": False, "error": rewrite, "path": path}
        from agents.execution_policy import harness_writes_enabled

        if not harness_writes_enabled():
            gate = begin_patch_approval(path, old, new)
            if gate.get("action") != "write":
                return {"ok": False, "ask": True, "error": gate.get("error") or "Approve the hunks before the next write.", "hunks": gate.get("hunks") or []}
        from tools.office_check import attach_office_write

        return attach_office_write(workspace.apply_patch(path, old, new), workspace, path)
    if n in ("edit_docx", "edit_pdf", "edit_pptx", "edit_xlsx", "edit_image"):
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot edit files"}
        return _edit_binary(workspace, n, args)
    if n == "write_file":
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot write"}
        from tools.remaining import hunk_block_reason

        blocked = hunk_block_reason(str(args.get("path") or ""))
        if blocked:
            return {"ok": False, "ask": True, "error": blocked}
        rel = str(args.get("path") or "")
        scoped = _coding_folder_block(rel)
        if scoped:
            return scoped
        if _absolute_path(rel):
            from tools.workspace_io import write_file as write_any

            got = write_any(rel, str(args.get("content") or ""))
            if not got.get("ok"):
                return {"ok": False, "error": got.get("error") or "Could not write that file.", "path": rel}
            written = str(got.get("path") or rel)
            from tools.office_check import check_office_file, is_office_path

            if is_office_path(written):
                try:
                    report = check_office_file(written)
                except Exception as exc:
                    report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"[:200]]}
                checked = {"ok": bool(report.get("ok")), "path": written, "office_check": report}
                if not checked["ok"]:
                    checked["error"] = "office file check failed"
                return checked
            return {"ok": True, "path": written}
        from tools.product_asks import decisions_rewrite_reason

        rewrite = decisions_rewrite_reason(rel)
        if rewrite:
            return {"ok": False, "error": rewrite, "path": rel}
        if workspace.exists(rel) and not str(args.get("reason") or "").strip():
            return {
                "ok": False,
                "error": "file exists; use apply_patch, or pass reason= to replace the whole file",
                "path": rel,
            }
        if not str(args.get("content") or "").strip():
            return {
                "ok": False,
                "error": "write_file content is empty. apply_patch the existing code instead of creating a blank file.",
                "path": rel,
            }
        from tools.office_check import attach_office_write

        return attach_office_write(workspace.write(rel, str(args.get("content") or "")), workspace, rel)
    if n == "run_tests":
        syn = syntax_check_python(workspace)
        lsp = lsp_check_python(workspace)
        tests = run_python_tests(
            workspace,
            path=str(args.get("path") or ""),
            run_id=control_run_id,
        )
        return {
            "ok": bool(tests.get("passed")) and bool(syn.get("ok")) and bool(lsp.get("ok")),
            "syntax": syn,
            "lsp": lsp,
            "tests": tests,
        }
    if n == "run_python":
        import shutil
        import tempfile

        from tools.code_exec import run_sandboxed_code
        from tools.office_check import _MAX_BYTES

        dest = Path(tempfile.mkdtemp(prefix="prometheus-office-"))
        try:
            result = run_sandboxed_code(
                str(args.get("language") or "python"),
                str(args.get("code") or ""),
                timeout_sec=20.0,
                run_id=control_run_id,
                office_dest=dest,
            )
            saved: list[str] = []
            if dest.is_dir():
                for path in sorted(dest.iterdir()):
                    if not path.is_file():
                        continue
                    try:
                        if path.stat().st_size > _MAX_BYTES:
                            continue
                    except OSError:
                        continue
                    written = workspace.write_bytes(path.name, path.read_bytes())
                    if written.get("ok"):
                        saved.append(str(written.get("path") or path.name))
        finally:
            shutil.rmtree(dest, ignore_errors=True)
        if isinstance(result, dict) and result.get("office_checks"):
            checks = []
            for item in result.get("office_checks") or []:
                report = dict(item)
                report["path"] = str(report.get("name") or report.get("path") or "")
                checks.append(report)
            result = dict(result)
            result["office_checks"] = checks
            result["office_files"] = saved
        if isinstance(result, dict) and "not allowed in the sandbox" in str(result.get("error") or ""):
            result = dict(result)
            result["hint"] = (
                "run_python is an isolated sandbox without the project's packages. To run repo code "
                "(imports, a repro), write_file a script such as _repro.py and run_file it: run_file uses "
                "the project's own interpreter and sees unapplied edits."
            )
        return result
    if n == "run_file":
        return _run_project_file(workspace, args, control_run_id=control_run_id)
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
            return {"ok": False, "error": f"missing script {name}", "file": name}
        try:
            size = path.stat().st_size
        except OSError as exc:
            return {"ok": False, "error": str(exc), "file": name}
        if size > 100_000:
            return {
                "ok": False,
                "error": f"Script is {size} bytes, over the 100000 byte read cap.",
                "file": name,
            }
        result = run_sandboxed_python(
            path.read_text(encoding="utf-8", errors="replace"),
            timeout_sec=20.0,
            run_id=control_run_id,
        )
        if isinstance(result, dict):
            result.setdefault("file", name)
        return result
    if n == "git_history":
        return git_history(
            workspace.root,
            str(args.get("action") or "log"),
            path=str(args.get("path") or ""),
            limit=_int_arg(args.get("limit"), 8),
        )
    if n == "update_plan":
        from agents.lifecycles.swe import SweTodoStatus, normalize_swe_todo_item

        items = args.get("items") if isinstance(args.get("items"), list) else []
        prior = {str(it.get("id") or ""): it.get("status") for it in plan if isinstance(it, dict)}
        plan.clear()
        for it in items[:16]:
            if not isinstance(it, dict):
                continue
            tid = str(it.get("id") or len(plan) + 1)
            row = normalize_swe_todo_item(it, previous=prior.get(tid))
            plan.append(
                {
                    "id": tid,
                    "status": row["status"],
                    "text": str(row.get("text") or "")[:300],
                }
            )
        from tools.product_asks import plan_progress_line

        line = plan_progress_line(plan)
        if line:
            from agents.run_control import current_run_id, set_live_status

            set_live_status(current_run_id(), line)
        try:
            lines = ["# Plan", ""]
            for it in plan:
                mark = {
                    SweTodoStatus.DONE.value: "[x]",
                    SweTodoStatus.ACTIVE.value: "[>]",
                    SweTodoStatus.PENDING.value: "[ ]",
                }.get(it.get("status") or "", "[ ]")
                lines.append(f"- {mark} {it.get('text') or it.get('id')}")
            from tools.product_asks import plan_file_name

            plan_name = plan_file_name(workspace.root)
            body = "\n".join(lines) + "\n"
            write_artifact(plan_name, body, run_id=run_id, kind="plan")
            write_artifact(plan_name, body, kind="plan")
            from agents.execution_policy import deny_if_blocked

            # QA-67: every run (lookups too) dropped an untracked PLAN.md in the repo root,
            # outside the hunk gate. Only mirror the plan into a repo that opted in:
            # the file already exists or .prometheus/plan-name names one.
            target = Path(workspace.root) / plan_name
            opted_in = target.is_file() or (Path(workspace.root) / ".prometheus" / "plan-name").is_file()
            if allow_writes and opted_in and not deny_if_blocked("workspace_write"):
                from tools.product_asks import resolved_decisions_reason

                try:
                    resolved = target.resolve()
                except OSError:
                    resolved = target
                # A plan file that is the decision log, including a hard link
                # under another name, is not a place to overwrite.
                if not resolved_decisions_reason(plan_name, resolved, Path(workspace.root)):
                    try:
                        from coding_v2.patches import commit, stage
                        from coding_v2.verify import live_verification_report

                        payload = body.encode("utf-8")
                        creating = not target.is_file()
                        staged = stage(workspace.root, plan_name, payload, None, allow_create=creating)
                        if staged.get("status") == "staged":
                            report = live_verification_report(workspace.root, staged)
                            commit(
                                staged,
                                live_write=True,
                                digest=str(staged.get("new_hash") or ""),
                                report=report,
                            )
                    except OSError:
                        pass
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
    if n == "write_canvas":
        from tools.canvas_store import write_canvas_from_agent

        chat_id = ""
        try:
            from agents.run_control import current_chat_id

            chat_id = current_chat_id() or ""
        except Exception:
            chat_id = ""
        return write_canvas_from_agent(
            title=str(args.get("title") or "Canvas"),
            body=str(args.get("body") or args.get("content") or ""),
            kind=str(args.get("kind") or "html"),
            chat_id=chat_id,
            canvas_id=str(args.get("canvas_id") or args.get("id") or ""),
        )
    if n == "read_note":
        from tools.artifact_store import parse_artifact_uri

        raw = str(args.get("name") or args.get("uri") or "")
        parsed = parse_artifact_uri(raw)
        if parsed:
            note_name, bucket = parsed
            loaded = read_artifact(note_name, run_id=bucket or run_id)
        else:
            loaded = read_artifact(raw, run_id=run_id)
        if not loaded.get("ok"):
            return loaded
        body = str(loaded.get("content") or "")
        query = str(args.get("query") or _context_query or "").strip()
        try:
            from memory.query_pack import maybe_pack_loaded_context

            packed = maybe_pack_loaded_context(body, query, max_chars=900)
        except Exception:
            packed = {"packed": False, "content": body, "method": "raw"}
        if packed.get("packed"):
            loaded = dict(loaded)
            loaded["content"] = str(packed.get("content") or body)
            loaded["pack_method"] = packed.get("method")
            loaded["packed"] = True
            if loaded.get("truncated"):
                loaded["truncated"] = False
        return loaded
    if n == "record_decision":
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot record a decision"}
        from tools.product_asks import append_decision

        text = str(args.get("text") or "")
        return _real_workspace_write(
            f"Record decision: {text[:160]}",
            {"text": text},
            lambda: append_decision(workspace.root, text),
        )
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
        scoped = _coding_folder_block(rel)
        if scoped:
            return scoped
        from tools.product_asks import decisions_rewrite_reason

        rewrite = decisions_rewrite_reason(rel)
        if rewrite:
            return {"ok": False, "error": rewrite, "path": rel}
        blocked = deny_reason(rel, root=workspace.root)
        if blocked:
            return {"ok": False, "error": blocked}
        index = int(args.get("index") or 0)
        source = str(args.get("source") or "")

        def _edit():
            from tools.overlay_workspace import resolve_under

            try:
                target = resolve_under(Path(workspace.root), rel)
            except ValueError as exc:
                return {"ok": False, "error": str(exc), "path": rel}
            from tools.product_asks import resolved_decisions_reason

            reason = resolved_decisions_reason(rel, target, Path(workspace.root))
            if reason:
                return {"ok": False, "error": reason, "path": rel}
            edited = edit_notebook_cell(target, index, source)
            if not edited.get("ok"):
                return edited
            from tools.product_wave2 import format_notebook, notebook_text

            parsed = notebook_text(target)
            edited["file"] = rel
            edited["output"] = ""
            if parsed.get("ok"):
                cells = parsed.get("cells") or []
                if 0 <= index < len(cells):
                    edited["output"] = cells[index].get("output") or ""
                edited["content"] = format_notebook(parsed)
            return edited

        return _real_workspace_write(f"Edit notebook {rel}", {"path": rel, "index": index}, _edit)
    if n == "fan_worktrees":
        if not allow_writes:
            return {"ok": False, "error": "read-only subagent cannot create worktrees"}
        from tools.remaining import fan_git_worktrees, fan_prompt, open_fan_panes, write_fan_brief

        count = int(args.get("count") or 2)
        task = str(args.get("task") or "").strip()
        sample = workspace.root.parent / f"{workspace.root.name}-wt-0"
        scoped = _coding_folder_block(str(sample))
        if scoped:
            return scoped

        def _fan():
            from agents.run_control import current_chat_id

            paths = fan_git_worktrees(workspace.root, count)
            write_fan_brief(paths, task)
            cid = current_chat_id() or ""
            panes = open_fan_panes(paths, chat_id=cid, task=task)
            parked = 0
            if task and paths:
                from tools.park_lifecycle import ParkWake
                from tools.product_asks import park_prompt

                for path in paths:
                    park_prompt(cid, fan_prompt(path, task), delay_sec=1, reason=ParkWake.FAN.value)
                    parked += 1
            return {"ok": True, "worktrees": paths, "panes": panes, "parked": parked, "task": task}

        return _real_workspace_write(f"Create {count} git worktrees", {"count": count}, _fan)
    if n == "mcp_call":
        from agents.execution_policy import mcp_call_block
        from tools.remaining import call_mcp_tool

        blocked = mcp_call_block()
        if blocked:
            return blocked
        raw_args = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
        return call_mcp_tool(
            workspace.root,
            str(args.get("server") or ""),
            str(args.get("tool") or ""),
            raw_args,
        )
    if n == "finish":
        return {"ok": True, "finished": True, "summary": str(args.get("summary") or "")}
    return {"ok": False, "error": f"unknown tool: {n}"}
