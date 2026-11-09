"""In-session /loop (Claude Code / Cursor). Ticks while the backend is up."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from config import chats_dir, data_root, in_quiet_hours

_LOCK = threading.Lock()
_LOOP_CACHE: tuple[str, int, int, list[dict[str, Any]]] | None = None
_LOOP_MAX = 1_000_000
_PER_CHAT_CAP = 20
_LOOP_ROW_CAP = 200
_INTERVAL_RE = re.compile(r"^(\d+(?:\.\d+)?)(s|m|h)?$", re.IGNORECASE)
_DEFAULT_PROMPT = "Brief maintenance check: anything blocked, waiting, or failed? Two sentences."


def _path() -> Path:
    return data_root() / "memory" / "session_loops.json"


def _dest_path() -> Path:
    return _path()


def _loop_path() -> Optional[Path]:
    dest = _dest_path()
    try:
        dest.stat()
        return dest
    except OSError:
        pass
    legacy = Path(chats_dir()) / "session_loops.json"
    try:
        legacy.stat()
    except OSError:
        return None
    return legacy


def _copy_loops(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in items if isinstance(row, dict)]


def _load() -> list[dict[str, Any]]:
    global _LOOP_CACHE
    path = _loop_path()
    if path is None:
        dest_key = os.path.normcase(str(_dest_path()))
        if _LOOP_CACHE is not None and _LOOP_CACHE[0] == dest_key:
            _LOOP_CACHE = None
        return []
    key = os.path.normcase(str(path))
    try:
        st = path.stat()
    except OSError:
        return []
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    if (
        _LOOP_CACHE is not None
        and _LOOP_CACHE[0] == key
        and _LOOP_CACHE[1] == stamp[0]
        and _LOOP_CACHE[2] == stamp[1]
    ):
        return _copy_loops(_LOOP_CACHE[3])
    if st.st_size > _LOOP_MAX:
        return []
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_LOOP_MAX)
            more = handle.read(1)
        if more:
            return []
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, list):
        items = _copy_loops(data)
    elif isinstance(data, dict) and isinstance(data.get("loops"), list):
        items = _copy_loops(data["loops"])
    else:
        items = []
    _LOOP_CACHE = (key, stamp[0], stamp[1], items)
    return _copy_loops(items)


def _replace_ok(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return True
    if size == 0:
        return True
    if size > _LOOP_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_LOOP_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return False
    if isinstance(data, list):
        return True
    return isinstance(data, dict) and isinstance(data.get("loops"), list)


def _save(items: list[dict[str, Any]]) -> bool:
    """Write the loop file. Oversized or unreadable bytes stay on disk."""
    global _LOOP_CACHE
    path = _dest_path()
    if not _replace_ok(path):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    try:
        st = path.stat()
    except OSError:
        _LOOP_CACHE = None
        return True
    _LOOP_CACHE = (
        os.path.normcase(str(path)),
        int(st.st_mtime_ns),
        int(st.st_size),
        _copy_loops(items),
    )
    return True


def parse_interval(token: str) -> Optional[int]:
    """Return seconds. 30s, 5m, 1h, or a bare number as minutes. None if not an interval."""
    raw = (token or "").strip().lower()
    if not raw:
        return None
    m = _INTERVAL_RE.fullmatch(raw)
    if not m:
        return None
    n = float(m.group(1))
    unit = (m.group(2) or "m").lower()
    if unit == "s":
        sec = int(n)
    elif unit == "h":
        sec = int(n * 3600)
    else:
        sec = int(n * 60)
    return max(30, min(sec, 6 * 3600))


def list_loops(chat_id: str = "") -> list[dict[str, Any]]:
    items = _load()
    if chat_id:
        items = [x for x in items if x.get("chat_id") == chat_id]
    return items


def _cap_loops(items: list[dict[str, Any]], chat_id: str) -> list[dict[str, Any]]:
    """Keep at most 20 loops for each chat and 200 loops in the file.

    A chat under its own cap is left intact while the file is under the global
    cap. Past that cap, the oldest rows from other chats are dropped so the
    newest loop being saved still fits.
    """

    def stamp(item: dict[str, Any]) -> float:
        try:
            return float(item.get("created_at") or 0)
        except (TypeError, ValueError):
            return 0.0

    grouped: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for item in items:
        cid = str(item.get("chat_id") or "")
        if cid not in grouped:
            order.append(cid)
            grouped[cid] = []
        grouped[cid].append(item)
    kept: list[dict[str, Any]] = []
    for cid in order:
        rows = sorted(grouped[cid], key=stamp)
        kept.extend(rows[-_PER_CHAT_CAP:])
    if len(kept) <= _LOOP_ROW_CAP:
        return kept
    own_id = str(chat_id or "")
    others = [row for row in kept if str(row.get("chat_id") or "") != own_id]
    own = sorted((row for row in kept if str(row.get("chat_id") or "") == own_id), key=stamp)
    room = _LOOP_ROW_CAP - len(others)
    if room <= 0:
        own_keep = own[-1:]
        others_sorted = sorted(others, key=stamp)
        room_for_others = max(0, _LOOP_ROW_CAP - len(own_keep))
        return others_sorted[-room_for_others:] + own_keep
    return others + own[-room:]


def start_loop(chat_id: str, interval_sec: int, prompt: str = "", *, batch: bool = False) -> dict[str, Any]:
    if not chat_id:
        return {"ok": False, "error": "no active chat"}
    now = time.time()
    rec = {
        "id": "lp_" + uuid.uuid4().hex[:10],
        "chat_id": chat_id,
        "interval_sec": max(30, min(int(interval_sec), 6 * 3600)),
        "prompt": (prompt or "").strip() or _DEFAULT_PROMPT,
        "created_at": now,
        "next_run_at": now + max(30, min(int(interval_sec), 6 * 3600)),
        "fires": 0,
        "last_error": "",
        "batch": bool(batch),
    }
    with _LOCK:
        items = [x for x in _load() if not (x.get("chat_id") == chat_id and x.get("prompt") == rec["prompt"])]
        items.append(rec)
        if not _save(_cap_loops(items, chat_id)):
            return {"ok": False, "error": "The loop file could not be saved."}
    return {"ok": True, **rec}


def stop_loops(chat_id: str, loop_id: str = "") -> int:
    with _LOCK:
        items = _load()
        before = len(items)
        if loop_id:
            items = [x for x in items if x.get("id") != loop_id]
        elif chat_id:
            items = [x for x in items if x.get("chat_id") != chat_id]
        if not _save(items):
            return 0
        return before - len(items)


def _fire(item: dict[str, Any]) -> str | None:
    from agents.models import get_llm_client
    from config import get_llm_api_key, get_llm_provider
    from memory.chat_log import append_chat_log

    prompt = item.get("prompt") or _DEFAULT_PROMPT
    chat_id = item.get("chat_id") or ""
    if item.get("batch"):
        from tools.product_wave2 import submit_batch

        routed = submit_batch(prompt, chat_id=str(chat_id))
        try:
            where = routed.get("routed") or "outbox"
            append_chat_log("assistant", f"**Loop** queued for the batch API ({where}).", chat_id)
        except Exception:
            pass
        return
    label = f"/loop {item.get('interval_sec')}s"
    from tools.park_lifecycle import (
        ParkDispatch,
        ParkWake,
        classify_park_dispatch,
        park_wake_system,
        parse_park_wake,
    )

    reason = item.get("reason") or ""
    dispatch = classify_park_dispatch(reason)
    direct = dispatch != ParkDispatch.LOOP
    user_line = prompt if direct else f"{label} {prompt}"
    try:
        append_chat_log("user", user_line, chat_id)
        if in_quiet_hours() and not direct:
            append_chat_log("assistant", "**Loop** skipped (quiet hours).", chat_id)
            return "quiet"
        from agents.run_control import finish_run, start_run, stop_reason

        rec = start_run(chat_id=str(chat_id), task_id="")
        rid = rec.get("run_id")
        halt = stop_reason(rid)
        if halt:
            finish_run(rid, "cancelled")
            if "token budget" in halt.lower():
                try:
                    from tools.product_asks import park_prompt

                    parked = park_prompt(
                        str(chat_id), prompt, delay_sec=3600, reason=ParkWake.TOKEN_BUDGET.value
                    )
                    append_chat_log(
                        "assistant",
                        f"**Loop** parked until the token window resets (`{parked.get('id')}`).",
                        chat_id,
                    )
                    return
                except Exception:
                    pass
            append_chat_log("assistant", f"**Loop** {halt}", chat_id)
            return
        if dispatch == ParkDispatch.FAN:
            from tools.remaining import parse_fan_prompt

            path, task = parse_fan_prompt(prompt)
            reply = ""
            child_id = None
            swe_tool = None
            try:
                if not path:
                    reply = "Fan task had no worktree path."
                else:
                    from pathlib import Path

                    from agents.run_control import register_child, set_live_status
                    from agents.swe_loop import run_swe_loop

                    label = Path(path).name or "worktree"
                    line = task or prompt
                    set_live_status(rid, line)
                    child_id = register_child(rid, name=str(path), agent=label, line=f"{line} · {path}")
                    reply, swe_tool = run_swe_loop(
                        task or prompt, path, apply_writes=True, control_run_id=rid
                    )
            except Exception as exc:
                reply = f"Fan failed: {exc}"
            finally:
                try:
                    from agents.lifecycles.specialist import SpecialistOutcome, classify_specialist_outcome
                    from agents.run_control import finish_child

                    child_status = classify_specialist_outcome("swe", reply or "", swe_tool).value
                    if child_status == SpecialistOutcome.COMPLETE.value and not str(reply or "").strip():
                        child_status = SpecialistOutcome.ERROR.value
                    finish_child(rid, child_id, child_status, tool_used=swe_tool)
                except Exception:
                    pass
                finish_run(
                    rid,
                    "cancelled" if stop_reason(rid) else "complete",
                    tool_used=swe_tool,
                )
            try:
                append_chat_log("assistant", reply or "(no reply)", chat_id)
            except Exception:
                pass
            return
        client = get_llm_client(get_llm_provider())
        if direct:
            ask = prompt
            system = park_wake_system(reason)
        else:
            ask = f"Loop check-in (short status only; do not start an agent plan):\n{prompt}"
            system = "You are Prometheus doing a scheduled check-in. Reply in at most 6 lines."
        try:
            reply = client.chat(
                get_llm_api_key(),
                ask,
                None,
                None,
                system,
            )
            from agents.run_control import charge_model_call

            halt = charge_model_call(rid, ask, reply or "")
            if halt:
                reply = halt
        finally:
            finish_run(rid, "cancelled" if stop_reason(rid) else "complete")
        extra = ""
        low = (prompt or "").lower()
        from agents.run_control import stop_reason as _loop_stop

        if _loop_stop(rid):
            low = ""
        if any(w in low for w in ("test", "pytest", "npm test", "cargo test", "go test", "run_tests")):
            try:
                from config import get_workspace_root
                from tools.diagnostics import run_python_tests
                from tools.overlay_workspace import OverlayWorkspace

                root = get_workspace_root()
                if root:
                    tests = run_python_tests(OverlayWorkspace(root), include_all=True)
                    extra = (
                        "\n\nWorkspace tests (read-only):\n"
                        + str(tests.get("summary") or tests.get("error") or "")[:1200]
                    )
            except Exception as te:
                extra = f"\n\nWorkspace tests skipped: {te}"
        try:
            from observability.redact import redact_text

            reply = redact_text(reply or "", max_len=2000)
            extra = redact_text(extra, max_len=1400)
        except Exception:
            reply = ""
            extra = ""
        append_chat_log(
            "assistant",
            (reply or "(no reply)") if direct else f"**Loop**\n\n{reply or '(no reply)'}{extra}",
            chat_id,
        )
        item["last_error"] = ""
        if str(prompt).lstrip().lower().startswith("fix:"):
            try:
                from tools.product_asks import finish_started_issue

                finish_started_issue(str(prompt), str(chat_id))
            except Exception:
                pass
        if parse_park_wake(reason) == ParkWake.A2A and item.get("task_id"):
            try:
                from tools.product_asks import complete_a2a_task

                complete_a2a_task(str(item.get("task_id")), reply or "")
            except Exception:
                pass
    except Exception as e:
        item["last_error"] = str(e)[:240]
        try:
            append_chat_log("assistant", f"**Loop failed:** {item['last_error']}", chat_id)
        except Exception:
            pass


def push_workspace_events(root: str) -> int:
    """Park a prompt on the current chat when the workspace or an AI comment changes."""
    from agents.run_control import current_chat_id
    from tools.product_asks import park_prompt
    from tools.remaining import wake_ai_comments, watch_workspace

    try:
        chat_id = current_chat_id() or ""
    except Exception:
        chat_id = ""
    if not chat_id:
        try:
            from memory.chat_log import get_current_chat_id

            chat_id = get_current_chat_id() or ""
        except Exception:
            chat_id = ""
    parked = 0
    for event in watch_workspace(root):
        park_prompt(chat_id, f"Workspace changed: {event.get('stamp')}", delay_sec=1)
        parked += 1
    wake_ai_comments(root, chat_id)
    return parked


def run_due_loops_sync() -> int:
    now = time.time()
    n = 0
    try:
        from tools.product_wave2 import collect_ready_batches

        n += len(collect_ready_batches())
    except Exception:
        pass
    try:
        from tools.product_asks import take_due_parked

        for parked in take_due_parked(now):
            _fire(
                {
                    "prompt": parked.get("prompt") or "",
                    "chat_id": parked.get("chat_id") or "",
                    "interval_sec": 0,
                    "reason": parked.get("reason") or "",
                    "task_id": parked.get("task_id") or "",
                }
            )
            n += 1
    except Exception:
        pass
    try:
        from config import get_workspace_root

        root = get_workspace_root()
        if root:
            push_workspace_events(root)
    except Exception:
        pass
    with _LOCK:
        items = _load()
        due = [x for x in items if float(x.get("next_run_at") or 0) <= now]
    for item in due[:4]:
        outcome = _fire(item)
        if outcome == "quiet":
            try:
                from custom_agents.schedule import quiet_hours_end

                end = quiet_hours_end()
            except Exception:
                end = None
            item["next_run_at"] = end.timestamp() if end is not None else time.time() + 60
            n += 1
            continue
        item["fires"] = int(item.get("fires") or 0) + 1
        item["next_run_at"] = time.time() + int(item.get("interval_sec") or 300)
        n += 1
    if due:
        with _LOCK:
            by_id = {x.get("id"): x for x in _load()}
            for item in due:
                by_id[item.get("id")] = item
            _save(list(by_id.values()))
    return n


def loops_markdown(chat_id: str = "") -> str:
    items = list_loops(chat_id)
    if not items:
        return "No in-session loops. Start one with `/loop 5m check the deploy`."
    lines = ["# Loops", ""]
    for x in items:
        nxt = int(max(0, float(x.get("next_run_at") or 0) - time.time()))
        lines.append(
            f"- `{x.get('id')}` every {x.get('interval_sec')}s — {x.get('prompt')[:120]} "
            f"(next in {nxt}s, fires={x.get('fires') or 0})"
        )
    lines.append("")
    lines.append("`/loop stop` cancels loops for this chat.")
    return "\n".join(lines)
