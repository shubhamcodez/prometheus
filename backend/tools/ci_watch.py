"""Watch GitHub Actions and wake a chat when a run fails.

`/ci watch owner/repo` stores a subscription. The scheduler polls with `gh`.
A newly failed run parks a prompt (reason ``ci``) so the desktop turn can
inspect the failure. Repeat failures back off (1st, 3rd, 9th) instead of
firing every poll — the same bound Devin Oncall uses.
"""
from __future__ import annotations

import json
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Optional

_LOCK = threading.Lock()
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_FILE_MAX = 256_000
_BACKOFF = (1, 3, 9)  # notify on these failure counts in a streak

_GH_OUT_MAX = 200_000


def _path() -> Path:
    from config import data_root

    folder = Path(data_root()) / "memory"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "ci-watches.json"


def _load() -> list[dict[str, Any]]:
    path = _path()
    if not path.is_file():
        return []
    try:
        if path.stat().st_size > _FILE_MAX:
            return []
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_FILE_MAX)
            more = handle.read(1)
        if more:
            return []
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    return data if isinstance(data, list) else []


def _save(rows: list[dict[str, Any]]) -> None:
    path = _path()
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def list_watches(*, chat_id: str | None = None) -> list[dict[str, Any]]:
    with _LOCK:
        rows = _load()
    if chat_id:
        rows = [row for row in rows if str(row.get("chat_id") or "") == chat_id]
    return [dict(row) for row in rows]


def add_watch(
    chat_id: str,
    repo: str,
    *,
    branch: str = "",
    workflow: str = "",
    prompt: str = "",
) -> dict[str, Any]:
    cid = (chat_id or "").strip()
    name = (repo or "").strip().strip("/")
    if not cid:
        return {"ok": False, "error": "chat_id required"}
    if not _REPO.fullmatch(name):
        return {"ok": False, "error": "Repo must look like owner/name."}
    branch = (branch or "").strip()[:80]
    workflow = (workflow or "").strip()[:120]
    prompt = (prompt or "").strip()[:1500]
    if not prompt:
        prompt = (
            f"CI failed for {name}"
            + (f" on {branch}" if branch else "")
            + ". Inspect the failing GitHub Actions run, summarize the cause, "
            "and suggest a fix. Do not push or merge."
        )
    rec = {
        "id": "ci_" + secrets.token_hex(4),
        "chat_id": cid,
        "repo": name,
        "branch": branch,
        "workflow": workflow,
        "prompt": prompt,
        "enabled": True,
        "created_at": time.time(),
        "last_run_id": "",
        "last_status": "",
        "last_checked_at": 0,
        "fail_streak": 0,
        "notified_for_run": "",
        "last_error": "",
    }
    with _LOCK:
        rows = _load()
        # Replace an identical subscription for this chat/repo/branch/workflow.
        kept = [
            row
            for row in rows
            if not (
                str(row.get("chat_id")) == cid
                and str(row.get("repo")) == name
                and str(row.get("branch") or "") == branch
                and str(row.get("workflow") or "") == workflow
            )
        ]
        kept.append(rec)
        _save(kept[-64:])
    return {"ok": True, **rec}


def remove_watch(watch_id: str) -> dict[str, Any]:
    wid = (watch_id or "").strip()
    if not wid:
        return {"ok": False, "error": "watch id required"}
    with _LOCK:
        rows = _load()
        kept = [row for row in rows if str(row.get("id")) != wid]
        if len(kept) == len(rows):
            return {"ok": False, "error": "unknown watch"}
        _save(kept)
    return {"ok": True, "id": wid}


def set_watch_enabled(watch_id: str, enabled: bool) -> dict[str, Any]:
    wid = (watch_id or "").strip()
    with _LOCK:
        rows = _load()
        found = None
        for row in rows:
            if str(row.get("id")) == wid:
                row["enabled"] = bool(enabled)
                found = dict(row)
                break
        if not found:
            return {"ok": False, "error": "unknown watch"}
        _save(rows)
    return {"ok": True, **found}


def _gh_run_list(repo: str, *, branch: str = "", workflow: str = "", limit: int = 5) -> dict[str, Any]:
    gh = shutil.which("gh")
    if not gh:
        return {"ok": False, "error": "GitHub CLI (gh) is not installed."}
    cmd = [
        gh,
        "run",
        "list",
        "--repo",
        repo,
        "--limit",
        str(max(1, min(20, int(limit)))),
        "--json",
        "databaseId,status,conclusion,displayTitle,headBranch,url,workflowName,createdAt,updatedAt",
    ]
    if branch:
        cmd.extend(["--branch", branch])
    if workflow:
        cmd.extend(["--workflow", workflow])
    try:
        from tools.win_subprocess import popen_hidden

        proc = popen_hidden(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        out = proc.stdout.read(_GH_OUT_MAX)
        err = (proc.stderr.read(8_000) if proc.stderr else "") or ""
        proc.wait(timeout=45)
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}
    if proc.returncode != 0:
        return {"ok": False, "error": (err or out or "gh run list failed")[:300]}
    try:
        rows = json.loads(out or "[]")
    except json.JSONDecodeError:
        return {"ok": False, "error": "Could not parse gh run list."}
    if not isinstance(rows, list):
        return {"ok": False, "error": "Unexpected gh run list."}
    return {"ok": True, "runs": rows}


def _should_notify(fail_streak: int) -> bool:
    return int(fail_streak) in _BACKOFF


def _pick_latest(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    finished = []
    for row in runs:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").lower()
        if status and status not in {"completed", "failed"}:
            # Still in progress — ignore for failure wake.
            continue
        finished.append(row)
    if not finished:
        return None
    return finished[0]


def evaluate_run_update(watch: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure transition: decide whether this watch should wake the chat."""
    latest = _pick_latest(runs)
    if not latest:
        return {"changed": False, "watch": dict(watch), "notify": False}
    run_id = str(latest.get("databaseId") or latest.get("id") or "")
    conclusion = str(latest.get("conclusion") or "").lower()
    status = str(latest.get("status") or "").lower()
    next_watch = dict(watch)
    next_watch["last_checked_at"] = time.time()
    next_watch["last_run_id"] = run_id
    next_watch["last_status"] = conclusion or status
    next_watch["last_error"] = ""

    failed = conclusion in {"failure", "timed_out", "startup_failure"} or (
        status == "completed" and conclusion not in {"success", "skipped", "cancelled", "neutral", ""}
        and conclusion
    )
    prev_id = str(watch.get("last_run_id") or "")
    prev_status = str(watch.get("last_status") or "")
    if run_id and run_id == prev_id and (conclusion or status) == prev_status:
        # Same observation — no new event.
        return {"changed": False, "watch": next_watch, "notify": False, "run": latest}

    # First observation after subscribe: remember the latest run without waking.
    if not prev_id:
        next_watch["fail_streak"] = 0
        next_watch["notified_for_run"] = ""
        return {
            "changed": True,
            "watch": next_watch,
            "notify": False,
            "run": latest,
            "failed": failed,
            "baseline": True,
        }

    if failed:
        if run_id and run_id != prev_id:
            next_watch["fail_streak"] = int(watch.get("fail_streak") or 0) + 1
        else:
            next_watch["fail_streak"] = max(1, int(watch.get("fail_streak") or 0))
        notify = _should_notify(int(next_watch["fail_streak"])) and run_id != str(
            watch.get("notified_for_run") or ""
        )
        if notify:
            next_watch["notified_for_run"] = run_id
        return {"changed": True, "watch": next_watch, "notify": notify, "run": latest, "failed": True}

    next_watch["fail_streak"] = 0
    return {"changed": True, "watch": next_watch, "notify": False, "run": latest, "failed": False}


def _format_ci_prompt(watch: dict[str, Any], run: dict[str, Any]) -> str:
    base = str(watch.get("prompt") or "").strip()
    title = str(run.get("displayTitle") or run.get("name") or "CI run")
    url = str(run.get("url") or "")
    branch = str(run.get("headBranch") or watch.get("branch") or "")
    workflow = str(run.get("workflowName") or watch.get("workflow") or "")
    conclusion = str(run.get("conclusion") or "failure")
    lines = [
        base,
        "",
        f"Repo: {watch.get('repo')}",
        f"Run: {title}",
        f"Conclusion: {conclusion}",
    ]
    if branch:
        lines.append(f"Branch: {branch}")
    if workflow:
        lines.append(f"Workflow: {workflow}")
    if url:
        lines.append(f"URL: {url}")
    return "\n".join(lines)[:2000]


def poll_watches(*, fetch=_gh_run_list, park=None) -> dict[str, Any]:
    """Check every enabled watch once. Safe to call from the scheduler tick."""
    if park is None:
        from tools.product_asks import park_prompt as park
    with _LOCK:
        rows = _load()
    if not rows:
        return {"ok": True, "checked": 0, "woke": 0}
    woke = 0
    checked = 0
    updated: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for row in rows:
        if not row.get("enabled", True):
            updated.append(row)
            continue
        checked += 1
        listed = fetch(
            str(row.get("repo") or ""),
            branch=str(row.get("branch") or ""),
            workflow=str(row.get("workflow") or ""),
        )
        if not listed.get("ok"):
            next_row = dict(row)
            next_row["last_checked_at"] = time.time()
            next_row["last_error"] = str(listed.get("error") or "poll failed")[:300]
            updated.append(next_row)
            continue
        decision = evaluate_run_update(row, listed.get("runs") or [])
        next_row = decision["watch"]
        if decision.get("notify") and decision.get("run"):
            prompt = _format_ci_prompt(next_row, decision["run"])
            from tools.park_lifecycle import ParkWake

            parked = park(
                str(next_row.get("chat_id") or ""),
                prompt,
                delay_sec=1,
                reason=ParkWake.CI.value,
            )
            woke += 1
            events.append(
                {
                    "watch_id": next_row.get("id"),
                    "repo": next_row.get("repo"),
                    "run_id": next_row.get("last_run_id"),
                    "parked": parked.get("id") if isinstance(parked, dict) else None,
                }
            )
        updated.append(next_row)
    with _LOCK:
        _save(updated)
    return {"ok": True, "checked": checked, "woke": woke, "events": events}
