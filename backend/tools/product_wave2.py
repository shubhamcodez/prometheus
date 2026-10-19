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


def find_ai_comments(root: Path | str, *, limit: int = 40) -> list[dict[str, Any]]:
    """Lines whose comment ends in AI! (edit) or AI? (ask)."""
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
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not (stripped.startswith("#") or stripped.startswith("//") or stripped.startswith("--")):
                continue
            if stripped.endswith("AI!"):
                kind = "edit"
            elif stripped.endswith("AI?"):
                kind = "ask"
            else:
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
        url = f"https://dev.azure.com/{repo}/_apis/git/repositories/{change}/pullRequests"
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
        payload = {"comments": [{"content": spec["body"]}]}
    send = poster
    if send is None:
        import httpx

        send = httpx.post
    response = send(spec["url"], headers=headers, json=payload, timeout=20)
    status = getattr(response, "status_code", 0)
    return {"ok": 200 <= int(status) < 300, "status": status, "host": kind, "url": spec["url"]}


def submit_batch(prompt: str, poster=None) -> dict[str, Any]:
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
        return {"ok": True, "routed": "outbox"}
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
    return {"ok": 200 <= int(status) < 300, "routed": "anthropic", "status": status}
