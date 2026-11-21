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
        data = _load_notebook(target)
    except _NotebookTooLarge:
        return {"ok": False, "error": "The notebook is too large."}
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    if not isinstance(data, dict):
        return {"ok": False, "error": "The notebook is not a JSON object."}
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
        resolved = target.resolve()
    except OSError:
        resolved = target
    from tools.product_asks import resolved_decisions_reason

    roots: list[Path] = []
    try:
        from tools.workspace_io import _root

        roots.append(_root())
    except (OSError, ValueError):
        pass
    if not roots or resolved.parent not in roots:
        roots.append(resolved.parent)
    for root in roots:
        reason = resolved_decisions_reason(str(path), resolved, root)
        if reason:
            return {"ok": False, "error": reason, "path": str(path)}
    try:
        size = target.stat().st_size
    except OSError as e:
        return {"ok": False, "error": str(e)}
    if size > _NOTEBOOK_FILE_MAX:
        return {"ok": False, "error": "The notebook is too large."}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    if not isinstance(data, dict):
        return {"ok": False, "error": "The notebook is not a JSON object."}
    cells = data.get("cells") or []
    if index < 0 or index >= len(cells) or not isinstance(cells[index], dict):
        return {"ok": False, "error": "cell index out of range"}
    cells[index]["source"] = source if source.endswith("\n") else source + "\n"
    data["cells"] = cells
    target.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"ok": True, "path": str(target), "index": index}


_NOTEBOOK_FILE_MAX = 32_000_000
_NOTEBOOK_FULL_MAX = 512_000
_NOTEBOOK_STRING_MAX = 8_000
_NOTEBOOK_REDUCED_MAX = 1_000_000


class _NotebookTooLarge(Exception):
    pass


def _load_notebook(target: Path) -> Any:
    """Read a notebook without holding image payloads that the text view drops."""
    try:
        size = target.stat().st_size
    except OSError:
        size = 0
    if size > _NOTEBOOK_FILE_MAX:
        raise _NotebookTooLarge()
    if size <= _NOTEBOOK_FULL_MAX:
        return json.loads(target.read_text(encoding="utf-8"))
    return json.loads(_notebook_without_long_strings(target))


def _notebook_without_long_strings(path: Path) -> str:
    """Copy the notebook JSON and replace any string longer than the cap with empty."""
    pieces: list[str] = []
    used = 0

    def push(fragment: str) -> None:
        nonlocal used
        used += len(fragment)
        if used > _NOTEBOOK_REDUCED_MAX:
            raise _NotebookTooLarge()
        pieces.append(fragment)

    with path.open("r", encoding="utf-8", errors="replace") as handle:
        in_string = False
        escape = False
        buf: list[str] = []
        string_len = 0
        skipping = False
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            for ch in chunk:
                if skipping:
                    if escape:
                        escape = False
                        continue
                    if ch == "\\":
                        escape = True
                        continue
                    if ch == '"':
                        skipping = False
                        push('""')
                    continue
                if in_string:
                    buf.append(ch)
                    if ch == '"' and not escape:
                        push("".join(buf))
                        buf.clear()
                        in_string = False
                        string_len = 0
                        escape = False
                        continue
                    escape = ch == "\\" and not escape
                    string_len += 1
                    if string_len > _NOTEBOOK_STRING_MAX:
                        skipping = True
                        in_string = False
                        buf.clear()
                        string_len = 0
                    continue
                if ch == '"':
                    in_string = True
                    buf = ['"']
                    string_len = 0
                    escape = False
                    continue
                push(ch)
        if in_string and buf and string_len <= _NOTEBOOK_STRING_MAX:
            push("".join(buf))
    return "".join(pieces)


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


_AI_FILE_MAX = 100_000
_AI_LINE_MAX = 8_192


def _scan_ai_lines(path: Path, rel: str, found: list[dict[str, Any]], limit: int) -> None:
    """Read comment lines until the cap. The rest of a huge line is discarded."""
    number = 0
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        while len(found) < limit:
            line = handle.readline(_AI_LINE_MAX)
            if not line:
                break
            if len(line) >= _AI_LINE_MAX and not line.endswith(("\n", "\r")):
                while True:
                    extra = handle.readline(_AI_LINE_MAX)
                    if not extra or len(extra) < _AI_LINE_MAX or extra.endswith(("\n", "\r")):
                        break
            number += 1
            stripped = line.strip()
            kind = _ai_comment_kind(stripped)
            if not kind:
                continue
            found.append({"path": rel, "line": number, "kind": kind, "text": stripped})


def find_ai_comments(root: Path | str, *, limit: int = 40) -> list[dict[str, Any]]:
    """Comment lines that contain AI! (edit) or AI? (ask). Huge files are skipped."""
    base = Path(root)
    found: list[dict[str, Any]] = []
    if not base.is_dir():
        return found
    from tools.workspace_io import walk_tree

    skip = {".git", "node_modules", "dist", "target"}
    for dirpath, dirnames, filenames in walk_tree(base):
        if len(found) >= limit:
            break
        dirnames[:] = [name for name in dirnames if name not in skip]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() not in {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".sql"}:
                continue
            try:
                if path.stat().st_size > _AI_FILE_MAX:
                    continue
                rel = str(path.relative_to(base)).replace("\\", "/")
                _scan_ai_lines(path, rel, found, limit)
            except OSError:
                continue
            if len(found) >= limit:
                return found
    return found


def task_cost(
    tokens_in: int,
    tokens_out: int,
    *,
    usd_per_million_in: float | None = None,
    usd_per_million_out: float | None = None,
    provider: str | None = None,
    model_id: str | None = None,
) -> dict[str, float]:
    """Price tokens. Prefer explicit rates, else model-specific pricing (F18)."""
    if usd_per_million_in is None or usd_per_million_out is None:
        from agents.models.pricing import estimate_usd

        priced = estimate_usd(
            tokens_in,
            tokens_out,
            provider=provider,
            model_id=model_id,
        )
        if usd_per_million_in is not None:
            # Mixed override: recompute with the caller's input rate.
            from agents.models.pricing import rates_for

            rates = rates_for(provider, model_id)
            out_rate = float(usd_per_million_out if usd_per_million_out is not None else rates["usd_per_million_out"])
            cost = (max(0, tokens_in) * float(usd_per_million_in) + max(0, tokens_out) * out_rate) / 1_000_000
            return {"tokens_in": tokens_in, "tokens_out": tokens_out, "usd": round(cost, 6)}
        return {"tokens_in": tokens_in, "tokens_out": tokens_out, "usd": float(priced["usd"])}
    cost = (max(0, tokens_in) * float(usd_per_million_in) + max(0, tokens_out) * float(usd_per_million_out)) / 1_000_000
    return {"tokens_in": tokens_in, "tokens_out": tokens_out, "usd": round(cost, 6)}


_REVIEW_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")


def _review_segments(value: str, *, min_count: int, max_count: int | None = None) -> list[str] | None:
    """Path pieces that cannot climb, add a query, or change the host."""
    parts = [part for part in (value or "").replace("\\", "/").split("/") if part != ""]
    if len(parts) < min_count:
        return None
    if max_count is not None and len(parts) > max_count:
        return None
    if any(not _REVIEW_SEGMENT.fullmatch(part) for part in parts):
        return None
    return parts


def review_api(host: str, repo: str, change: str, body: str) -> dict[str, Any]:
    """Build the review request for GitLab, Bitbucket, or Azure DevOps. Does not send without a token."""
    import os

    kind = (host or "").strip().lower()
    change_id = (change or "").strip()
    if not re.fullmatch(r"[0-9]{1,12}", change_id):
        return {"ok": False, "error": "The review target has to be a numeric id."}
    if kind == "gitlab":
        parts = _review_segments(repo, min_count=2, max_count=8)
        if not parts:
            return {"ok": False, "error": "GitLab repo must be group/project."}
        project = "%2F".join(parts)
        url = f"https://gitlab.com/api/v4/projects/{project}/merge_requests/{change_id}/notes"
        token_env = "GITLAB_TOKEN"
    elif kind == "bitbucket":
        parts = _review_segments(repo, min_count=2, max_count=2)
        if not parts:
            return {"ok": False, "error": "Bitbucket repo must be workspace/repo."}
        url = (
            f"https://api.bitbucket.org/2.0/repositories/{parts[0]}/{parts[1]}"
            f"/pullrequests/{change_id}/comments"
        )
        token_env = "BITBUCKET_TOKEN"
    elif kind in {"azure", "azuredevops"}:
        parts = _review_segments(repo, min_count=3, max_count=6)
        if not parts:
            return {"ok": False, "error": "Azure repo must be org/project/repository."}
        org, project, *rest = parts
        repository = "%2F".join(rest)
        url = (
            f"https://dev.azure.com/{org}/{project}/_apis/git/repositories/{repository}"
            f"/pullRequests/{change_id}/threads?api-version=7.1"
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


_BATCH_PENDING_MAX = 20
_BATCH_PENDING_FILE_MAX = 256_000


def _load_pending_batches() -> list[Any] | None:
    """Load the queue. A file over the cap is left unread and is not replaced."""
    path = _pending_batches_path()
    if not path.is_file():
        return []
    try:
        if path.stat().st_size > _BATCH_PENDING_FILE_MAX:
            return None
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_BATCH_PENDING_FILE_MAX)
            if handle.read(1):
                return None
        rows = json.loads(text)
    except OSError:
        return []
    except (json.JSONDecodeError, UnicodeError):
        return None
    return rows if isinstance(rows, list) else None


def _trim_batches(rows: list[Any]) -> list[Any]:
    if len(rows) > _BATCH_PENDING_MAX:
        return rows[-_BATCH_PENDING_MAX :]
    return rows


def _remember_batch(batch_id: str, chat_id: str, prompt: str) -> None:
    path = _pending_batches_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = _load_pending_batches()
    if rows is None:
        return
    rows.append({"id": batch_id, "chat_id": chat_id, "prompt": (prompt or "")[:500]})
    path.write_text(json.dumps(_trim_batches(rows)), encoding="utf-8")


_BATCH_TEXT_MAX = 50_000
_BATCH_DOWNLOAD_MAX = 2_000_000
_BATCH_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def anthropic_results_url(batch_id: str, supplied: str = "") -> str:
    """A results link may only be this batch on api.anthropic.com.

    The API key is sent with the download, so a host from the response is ignored.
    """
    ident = str(batch_id or "").strip()
    if not _BATCH_ID.fullmatch(ident):
        return ""
    canonical = f"https://api.anthropic.com/v1/messages/batches/{ident}/results"
    text = (supplied or "").strip()
    if not text:
        return canonical
    from urllib.parse import urlparse

    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    prefix = f"/v1/messages/batches/{ident}/"
    if (
        parsed.scheme == "https"
        and host == "api.anthropic.com"
        and not parsed.username
        and not parsed.password
        and (parsed.path or "").startswith(prefix)
    ):
        return text
    return canonical


def _text_from_batch_results(raw: str) -> str:
    """Read the assistant text from an Anthropic batch results JSONL body."""
    parts: list[str] = []
    used = 0
    stopped = False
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
        piece = ""
        if isinstance(content, str) and content.strip():
            piece = content.strip()
        elif isinstance(content, list):
            bits = [
                str(block.get("text") or "").strip()
                for block in content
                if isinstance(block, dict) and str(block.get("text") or "").strip()
            ]
            piece = "\n".join(bits)
        if not piece:
            error = result.get("error") if isinstance(result.get("error"), dict) else {}
            piece = str(error.get("message") or "").strip()
        if not piece:
            continue
        parts.append(piece)
        used += len(piece)
        if used >= _BATCH_TEXT_MAX:
            stopped = True
            break
    text = "\n".join(parts).strip()
    if not stopped and len(text) <= _BATCH_TEXT_MAX:
        return text
    marker = "\n…[truncated]"
    keep = max(0, _BATCH_TEXT_MAX - len(marker))
    return text[:keep].rstrip() + marker


def collect_ready_batches(getter=None, results_getter=None) -> list[dict[str, Any]]:
    """Pull finished overnight batches back into the chat that queued them."""
    import os

    path = _pending_batches_path()
    rows = _load_pending_batches()
    if rows is None or not rows:
        return []
    rows = _trim_batches(rows)
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        return []
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if getter is None:
        import httpx

        def getter(batch_id: str) -> dict[str, Any]:
            ident = str(batch_id or "").strip()
            if not _BATCH_ID.fullmatch(ident):
                return {}
            response = httpx.get(
                f"https://api.anthropic.com/v1/messages/batches/{ident}",
                headers=headers,
                timeout=20,
            )
            data = response.json() if callable(getattr(response, "json", None)) else {}
            return data if isinstance(data, dict) else {}

        if results_getter is None:

            def results_getter(url: str) -> str:
                with httpx.stream("GET", url, headers=headers, timeout=60) as response:
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        if not chunk:
                            continue
                        room = _BATCH_DOWNLOAD_MAX - total
                        if room <= 0:
                            break
                        piece = chunk[:room]
                        chunks.append(piece)
                        total += len(piece)
                        if total >= _BATCH_DOWNLOAD_MAX:
                            break
                return b"".join(chunks).decode("utf-8", errors="replace")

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
            url = anthropic_results_url(str(row.get("id") or ""), str(status.get("results_url") or ""))
            if not url:
                kept.append(row)
                continue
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
    path.write_text(json.dumps(_trim_batches(kept)), encoding="utf-8")
    return done
