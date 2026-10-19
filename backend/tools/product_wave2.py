"""Notebook cells, in-file AI comments, extra repos, review hosts, and task cost."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def notebook_text(path: Path | str) -> dict[str, Any]:
    """Read a Jupyter notebook, including cell outputs, as text the agent can use."""
    target = Path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    cells_out: list[dict[str, Any]] = []
    for i, cell in enumerate(data.get("cells") or []):
        if not isinstance(cell, dict):
            continue
        source = cell.get("source") or ""
        if isinstance(source, list):
            source = "".join(source)
        outputs: list[str] = []
        for out in cell.get("outputs") or []:
            if not isinstance(out, dict):
                continue
            text = out.get("text") or out.get("data", {}).get("text/plain") or ""
            if isinstance(text, list):
                text = "".join(text)
            if text:
                outputs.append(str(text)[:2000])
        cells_out.append(
            {
                "index": i,
                "kind": cell.get("cell_type") or "code",
                "source": source,
                "output": "\n".join(outputs),
            }
        )
    return {"ok": True, "path": str(target), "cells": cells_out}


def format_notebook(parsed: dict[str, Any]) -> str:
    """Cell source plus saved output, which is the context an edit should see."""
    chunks: list[str] = []
    for cell in parsed.get("cells") or []:
        chunks.append(f"--- cell {cell.get('index')} ({cell.get('kind')}) ---")
        chunks.append(str(cell.get("source") or "").rstrip())
        output = str(cell.get("output") or "").strip()
        if output:
            chunks.append("output:")
            chunks.append(output)
    return "\n".join(chunks)


def edit_notebook_cell(path: Path | str, index: int, source: str) -> dict[str, Any]:
    """Replace one cell's source and keep its saved outputs for context."""
    target = Path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    cells = data.get("cells") or []
    if index < 0 or index >= len(cells) or not isinstance(cells[index], dict):
        return {"ok": False, "error": "cell index out of range"}
    cells[index]["source"] = source if source.endswith("\n") else source + "\n"
    data["cells"] = cells
    target.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"ok": True, "path": str(target), "index": index}


_AI_COMMENT = re.compile(r"(?P<text>.*?)(?:\s)(?P<mark>AI!|AI\?)\s*$")


def _ai_comment_kind(stripped: str) -> str | None:
    """A comment that contains AI! (edit) or AI? (ask), not only at the end of the line."""
    if not (stripped.startswith("#") or stripped.startswith("//") or stripped.startswith("--")):
        return None
    if "AI!" in stripped:
        return "edit"
    if "AI?" in stripped:
        return "ask"
    return None


def find_ai_comments(root: Path | str, *, limit: int = 40) -> list[dict[str, Any]]:
    """Comment lines that contain AI! (edit) or AI? (ask). Huge files are skipped."""
    base = Path(root)
    found: list[dict[str, Any]] = []
    if not base.is_dir():
        return found
    for path in base.rglob("*"):
        if len(found) >= limit:
            break
        if not path.is_file() or path.suffix.lower() not in {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".sql"}:
            continue
        if any(part in {".git", "node_modules", "dist", "target"} for part in path.parts):
            continue
        try:
            if path.stat().st_size > 100_000:
                continue
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, start=1):
            stripped = line.strip()
            kind = _ai_comment_kind(stripped)
            if not kind:
                continue
            found.append(
                {
                    "path": str(path.relative_to(base)).replace("\\", "/"),
                    "line": n,
                    "kind": kind,
                    "text": stripped,
                }
            )
            if len(found) >= limit:
                break
    return found


def task_cost(tokens_in: int, tokens_out: int, *, usd_per_million_in: float = 0.5, usd_per_million_out: float = 1.5) -> dict[str, float]:
    cost = (max(0, tokens_in) * usd_per_million_in + max(0, tokens_out) * usd_per_million_out) / 1_000_000
    return {"tokens_in": tokens_in, "tokens_out": tokens_out, "usd": round(cost, 6)}


def review_api(host: str, repo: str, change: str, body: str) -> dict[str, Any]:
    """Build the review request for GitLab, Bitbucket, or Azure DevOps. Does not send without a token."""
    import os

    kind = (host or "").strip().lower()
    if kind == "gitlab":
        url = f"https://gitlab.com/api/v4/projects/{repo.replace('/', '%2F')}/merge_requests/{change}/notes"
        token_env = "GITLAB_TOKEN"
    elif kind == "bitbucket":
        url = f"https://api.bitbucket.org/2.0/repositories/{repo}/pullrequests/{change}/comments"
        token_env = "BITBUCKET_TOKEN"
    elif kind in {"azure", "azuredevops"}:
        pieces = [part for part in repo.split("/") if part]
        if len(pieces) < 3:
            return {"ok": False, "error": "Azure repo must be org/project/repository."}
        org, project, repository = pieces[0], pieces[1], "/".join(pieces[2:])
        url = (
            f"https://dev.azure.com/{org}/{project}/_apis/git/repositories/{repository}"
            f"/pullRequests/{change}/threads?api-version=7.1"
        )
        token_env = "AZURE_DEVOPS_TOKEN"
    else:
        return {"ok": False, "error": "host must be gitlab, bitbucket, or azure"}
    token = (os.environ.get(token_env) or "").strip()
    return {
        "ok": bool(token),
        "host": kind,
        "url": url,
        "body": body[:8000],
        "token": token,
        "token_env": token_env,
        "ready": bool(token),
        "error": "" if token else f"Set {token_env} to post this review.",
    }


def post_review(host: str, repo: str, change: str, body: str, poster=None) -> dict[str, Any]:
    """POST the review when a token is set. `poster` is injectable for tests."""
    spec = review_api(host, repo, change, body)
    if not spec.get("ready"):
        return spec
    kind = spec["host"]
    token = spec.pop("token")
    if kind == "gitlab":
        headers = {"PRIVATE-TOKEN": token}
        payload = {"body": spec["body"]}
    elif kind == "bitbucket":
        headers = {"Authorization": f"Bearer {token}"}
        payload = {"content": {"raw": spec["body"]}}
    else:
        headers = {"Authorization": f"Bearer {token}"}
        payload = {
            "comments": [{"parentCommentId": 0, "content": spec["body"], "commentType": 1}],
            "status": 1,
        }
    send = poster
    if send is None:
        import httpx

        send = httpx.post
    response = send(spec["url"], headers=headers, json=payload, timeout=20)
    status = getattr(response, "status_code", 0)
    return {"ok": 200 <= int(status) < 300, "status": status, "host": kind, "url": spec["url"]}


def submit_batch(prompt: str, poster=None, chat_id: str = "") -> dict[str, Any]:
    """Write the overnight prompt as a batch request. POST it when ANTHROPIC_API_KEY is set."""
    import os

    from config import data_root

    body = {
        "requests": [
            {
                "custom_id": "prometheus-overnight",
                "params": {
                    "model": os.environ.get("ANTHROPIC_BATCH_MODEL") or "claude-sonnet-4-5",
                    "max_tokens": 1024,
                    "messages": [{"role": "user", "content": (prompt or "")[:8000]}],
                },
            }
        ]
    }
    out = data_root() / "batch-outbox"
    out.mkdir(parents=True, exist_ok=True)
    (out / "last.json").write_text(json.dumps(body), encoding="utf-8")
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        return {"ok": True, "routed": "outbox", "id": ""}
    send = poster
    if send is None:
        import httpx

        send = httpx.post
    response = send(
        "https://api.anthropic.com/v1/messages/batches",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        json=body,
        timeout=30,
    )
    status = getattr(response, "status_code", 0)
    data = response.json() if callable(getattr(response, "json", None)) else {}
    if not isinstance(data, dict):
        data = {}
    batch_id = str(data.get("id") or "")
    if batch_id and 200 <= int(status) < 300:
        _remember_batch(batch_id, chat_id, prompt)
    return {"ok": 200 <= int(status) < 300, "routed": "anthropic", "status": status, "id": batch_id}


def _pending_batches_path():
    from config import data_root

    return data_root() / "batch-outbox" / "pending.json"


def _remember_batch(batch_id: str, chat_id: str, prompt: str) -> None:
    path = _pending_batches_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        rows = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    except (OSError, json.JSONDecodeError):
        rows = []
    if not isinstance(rows, list):
        rows = []
    rows.append({"id": batch_id, "chat_id": chat_id, "prompt": (prompt or "")[:500]})
    path.write_text(json.dumps(rows), encoding="utf-8")


def _text_from_batch_results(raw: str) -> str:
    """Read the assistant text from an Anthropic batch results JSONL body."""
    parts: list[str] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        result = row.get("result") if isinstance(row.get("result"), dict) else {}
        message = result.get("message") if isinstance(result.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            parts.append(content.strip())
            continue
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and str(block.get("text") or "").strip():
                    parts.append(str(block["text"]).strip())
            if parts:
                continue
        error = result.get("error") if isinstance(result.get("error"), dict) else {}
        msg = str(error.get("message") or "").strip()
        if msg:
            parts.append(msg)
    return "\n".join(parts).strip()


def collect_ready_batches(getter=None, results_getter=None) -> list[dict[str, Any]]:
    """Pull finished overnight batches back into the chat that queued them."""
    import os

    path = _pending_batches_path()
    try:
        rows = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(rows, list) or not rows:
        return []
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        return []
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if getter is None:
        import httpx

        def getter(batch_id: str) -> dict[str, Any]:
            response = httpx.get(
                f"https://api.anthropic.com/v1/messages/batches/{batch_id}",
                headers=headers,
                timeout=20,
            )
            data = response.json() if callable(getattr(response, "json", None)) else {}
            return data if isinstance(data, dict) else {}

        if results_getter is None:

            def results_getter(url: str) -> str:
                response = httpx.get(url, headers=headers, timeout=60)
                return getattr(response, "text", "") or ""

    from memory.chat_log import append_chat_log

    kept: list[dict[str, Any]] = []
    done: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        try:
            status = getter(str(row["id"])) or {}
        except Exception:
            kept.append(row)
            continue
        if status.get("processing_status") != "ended":
            kept.append(row)
            continue
        text = str(status.get("text") or "").strip()
        if not text and results_getter is not None:
            url = str(status.get("results_url") or "").strip()
            if not url:
                url = f"https://api.anthropic.com/v1/messages/batches/{row['id']}/results"
            try:
                text = _text_from_batch_results(results_getter(url))
            except Exception:
                kept.append(row)
                continue
        try:
            append_chat_log("assistant", f"**Batch**\n\n{text or '(no result)'}", str(row.get("chat_id") or ""))
        except Exception:
            pass
        done.append({**row, "text": text})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(kept), encoding="utf-8")
    return done
