"""Daily usage log for the Usage page.

Each finished turn updates one JSON file for the local calendar day
(``prometheus-observability/usage/YYYY-MM-DD.json``). The file stores counts,
not message text. Ranges on the page are today, 7 days, 30 days, 90 days,
a year, and everything on disk (capped at three years).

Task categories are a fixed set. Difficulty is easy, medium, or hard from
the length of the turn, not a model score. Languages come from the user text:
code fences, file extensions, and language names.
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import obs_dir

CATEGORIES: tuple[tuple[str, str], ...] = (
    ("chat", "Chat"),
    ("coding", "Coding"),
    ("desktop", "Desktop"),
    ("browser", "Browser"),
    ("shell", "Shell"),
    ("finance", "Finance"),
    ("google", "Google"),
    ("office", "Office"),
    ("research", "Research"),
    ("schedule", "Schedule"),
    ("voice", "Voice"),
    ("other", "Other"),
)

DIFFICULTIES: tuple[str, ...] = ("easy", "medium", "hard")

RANGES: dict[str, int] = {
    "day": 1,
    "week": 7,
    "month": 30,
    "quarter": 90,
    "year": 365,
}

RANGE_LABELS: tuple[tuple[str, str], ...] = (
    ("day", "Today"),
    ("week", "7 days"),
    ("month", "30 days"),
    ("quarter", "90 days"),
    ("year", "Year"),
    ("all", "All"),
)

_ALL_CAP_DAYS = 1095
_DAY_FILE_MAX = 256_000
_EASY_CATEGORIES = {"chat", "research", "schedule", "finance", "voice", "google"}
_HEAVY_CATEGORIES = {"coding", "desktop", "shell", "browser"}

_ROUTE_CATEGORY = {
    "chat": "chat",
    "run_chat": "chat",
    "agent_dialogue": "chat",
    "run_coding": "coding",
    "coding": "coding",
    "run_desktop": "desktop",
    "desktop": "desktop",
    "run_browser": "browser",
    "browser": "browser",
    "run_shell": "shell",
    "shell": "shell",
    "run_finance": "finance",
    "finance": "finance",
    "run_google": "google",
    "google": "google",
    "run_office": "office",
    "office": "office",
    "scheduled": "schedule",
    "schedule": "schedule",
    "voice": "voice",
    "feedback_assess": "other",
}

_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("schedule", ("remind me", "every morning", "every day", "every weekday", "schedule this")),
    ("office", ("powerpoint", "slides", "slide deck", "spreadsheet", "docx", "pptx", "xlsx")),
    ("finance", ("stock", "ticker", "share price", "market cap", "p/e")),
    ("google", ("gmail", "google calendar", "inbox", "send an email", "schedule a meeting")),
    ("browser", ("website", "browse to", "open the site", "open the page", "http://", "https://")),
    ("desktop", ("on my screen", "on the screen", "click the", "screenshot", "play chess")),
    ("shell", ("powershell", "terminal", "command line", "git status", "git commit", "npm")),
    ("coding", ("refactor", "implement", "function", "unit test", "failing test", "pytest", "```", "debug", "bug")),
    ("research", ("look up", "search the web", "search for", "web search")),
)

_HARD_HINTS = ("refactor", "migrate", "migration", "rewrite", "failing test", "from scratch", "multi-file")

_FENCE_LANG = {
    "py": "python",
    "python": "python",
    "js": "javascript",
    "javascript": "javascript",
    "jsx": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "node": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "typescript": "typescript",
    "rs": "rust",
    "rust": "rust",
    "go": "go",
    "golang": "go",
    "java": "java",
    "cs": "csharp",
    "csharp": "csharp",
    "c#": "csharp",
    "cpp": "cpp",
    "c++": "cpp",
    "cc": "cpp",
    "cxx": "cpp",
    "hpp": "cpp",
    "c": "c",
    "h": "c",
    "rb": "ruby",
    "ruby": "ruby",
    "php": "php",
    "swift": "swift",
    "kt": "kotlin",
    "kotlin": "kotlin",
    "sql": "sql",
    "sh": "shell",
    "bash": "shell",
    "zsh": "shell",
    "shell": "shell",
    "ps1": "powershell",
    "powershell": "powershell",
    "pwsh": "powershell",
    "html": "html",
    "css": "css",
    "scss": "css",
    "lua": "lua",
    "scala": "scala",
    "dart": "dart",
    "ex": "elixir",
    "exs": "elixir",
    "elixir": "elixir",
    "hs": "haskell",
    "haskell": "haskell",
}

_EXT_LANG = {
    "py": "python",
    "js": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "jsx": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "rs": "rust",
    "go": "go",
    "java": "java",
    "cs": "csharp",
    "cpp": "cpp",
    "cc": "cpp",
    "cxx": "cpp",
    "hpp": "cpp",
    "c": "c",
    "h": "c",
    "rb": "ruby",
    "php": "php",
    "swift": "swift",
    "kt": "kotlin",
    "sql": "sql",
    "sh": "shell",
    "bash": "shell",
    "ps1": "powershell",
    "html": "html",
    "css": "css",
    "scss": "css",
    "lua": "lua",
    "scala": "scala",
    "dart": "dart",
    "ex": "elixir",
    "exs": "elixir",
    "hs": "haskell",
}

_WORD_LANG = {
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
    "rust": "rust",
    "golang": "go",
    "java": "java",
    "c#": "csharp",
    "csharp": "csharp",
    "c++": "cpp",
    "ruby": "ruby",
    "php": "php",
    "swift": "swift",
    "kotlin": "kotlin",
    "sql": "sql",
    "powershell": "powershell",
    "haskell": "haskell",
    "elixir": "elixir",
    "scala": "scala",
    "dart": "dart",
    "lua": "lua",
}

_LANG_LABEL = {
    "python": "Python",
    "javascript": "JavaScript",
    "typescript": "TypeScript",
    "rust": "Rust",
    "go": "Go",
    "java": "Java",
    "csharp": "C#",
    "cpp": "C++",
    "c": "C",
    "ruby": "Ruby",
    "php": "PHP",
    "swift": "Swift",
    "kotlin": "Kotlin",
    "sql": "SQL",
    "shell": "Shell",
    "powershell": "PowerShell",
    "html": "HTML",
    "css": "CSS",
    "lua": "Lua",
    "scala": "Scala",
    "dart": "Dart",
    "elixir": "Elixir",
    "haskell": "Haskell",
}

_STEP_BUCKETS = ("1", "2-3", "4-7", "8+")
_LOCK = threading.Lock()
_CPU_LOCK = threading.Lock()
_CPU_PREV: tuple[float, int, int] | None = None
_GPU_LOCK = threading.Lock()
_GPU_EVENT = threading.Event()
_GPU: dict[str, Any] = {"at": 0.0, "rows": None, "busy": False}
_SMI = {"at": 0.0, "path": ""}
_PAGE_SAMPLE_AT = 0.0
_PAGE_SAMPLE_GAP = 300.0
_GPU_TTL = 60.0


class UsageRangeError(ValueError):
    """The requested window is not one of the daily ranges."""


def classify_task(
    route: str,
    message: str,
    *,
    step_count: int | None = None,
    duration_sec: float | None = None,
) -> dict[str, Any]:
    """Label one turn. The result is counts only; the text is not stored."""
    category = _category(route, message or "")
    languages = languages_in(message or "")
    difficulty = _difficulty(category, message or "", step_count, duration_sec)
    return {
        "category": category,
        "difficulty": difficulty,
        "languages": languages,
    }


def languages_in(text: str) -> list[str]:
    """Languages named or fenced in the user text. Each language once."""
    found: set[str] = set()
    raw = text or ""
    lower = raw.lower()
    start = 0
    while True:
        fence = lower.find("```", start)
        if fence < 0:
            break
        info = []
        for ch in lower[fence + 3 : fence + 24]:
            if ch.isalpha() or ch.isdigit() or ch in "+#_-":
                info.append(ch)
            else:
                break
        lang = _FENCE_LANG.get("".join(info))
        if lang:
            found.add(lang)
        start = fence + 3
    for token in raw.replace("\\", " ").replace("/", " ").split():
        dot = token.rfind(".")
        if dot < 0 or dot == len(token) - 1:
            continue
        ext = token[dot + 1 :].lower().strip("`'\"),;:")
        lang = _EXT_LANG.get(ext)
        if lang and _looks_like_path(token):
            found.add(lang)
    padded = f" {lower} "
    for word, lang in _WORD_LANG.items():
        if f" {word} " in padded or f" {word}." in padded or f" {word}," in padded:
            found.add(lang)
    return sorted(found, key=lambda item: (_LANG_LABEL.get(item, item), item))


def record_turn(
    *,
    route: str,
    message: str,
    success: bool,
    step_count: int | None = None,
    duration_sec: float | None = None,
    token_input: int | None = None,
    token_output: int | None = None,
    provider: str = "",
    day: str | None = None,
    resources: dict[str, Any] | None = None,
    sample: bool = True,
) -> dict[str, Any]:
    """Add one turn to that local day's file. Returns the labels stored."""
    labels = classify_task(route, message, step_count=step_count, duration_sec=duration_sec)
    stamp = _coerce_day(day)
    reading = resources
    if reading is None and sample:
        try:
            reading = sample_resources(probe_gpu=True)
        except Exception:
            reading = None
    steps = steps_for_log(step_count)
    with _LOCK:
        bucket = _load_or_empty(stamp)
        if bucket is None:
            return labels
        bucket["requests"] = _int(bucket.get("requests")) + 1
        if success:
            bucket["success"] = _int(bucket.get("success")) + 1
        else:
            bucket["failure"] = _int(bucket.get("failure")) + 1
        bucket["steps_total"] = _int(bucket.get("steps_total")) + steps
        bucket["steps_reported"] = _int(bucket.get("steps_reported")) + 1
        buckets = bucket.setdefault("step_buckets", {name: 0 for name in _STEP_BUCKETS})
        slot = _step_bucket(steps)
        buckets[slot] = _int(buckets.get(slot)) + 1
        bucket["tokens_in"] = _int(bucket.get("tokens_in")) + _int(token_input)
        bucket["tokens_out"] = _int(bucket.get("tokens_out")) + _int(token_output)
        try:
            bucket["duration_sec"] = round(float(bucket.get("duration_sec") or 0) + float(duration_sec or 0), 3)
        except (TypeError, ValueError):
            pass
        cats = bucket.setdefault("categories", {})
        cats[labels["category"]] = _int(cats.get(labels["category"])) + 1
        diff = bucket.setdefault("difficulty", {name: 0 for name in DIFFICULTIES})
        diff[labels["difficulty"]] = _int(diff.get(labels["difficulty"])) + 1
        langs = bucket.setdefault("languages", {})
        for lang in labels["languages"]:
            langs[lang] = _int(langs.get(lang)) + 1
        _bump(bucket.setdefault("routes", {}), route)
        _bump(bucket.setdefault("providers", {}), provider)
        if reading:
            _add_resources(bucket, reading)
        bucket["updated_at"] = time.time()
        _write_day(stamp, bucket)
    return labels


def record_resource_sample(sample: dict[str, Any] | None, *, day: str | None = None) -> None:
    """Add a host reading to the day without counting another task."""
    if not sample:
        return
    stamp = _coerce_day(day)
    with _LOCK:
        bucket = _load_or_empty(stamp)
        if bucket is None:
            return
        _add_resources(bucket, sample)
        bucket["updated_at"] = time.time()
        _write_day(stamp, bucket)


def usage_report(
    window: str = "week",
    *,
    today: date | None = None,
    include_now: bool = True,
) -> dict[str, Any]:
    """Totals and one row per day for a named range."""
    name = (window or "week").strip().lower()
    if name not in RANGES and name != "all":
        raise UsageRangeError("range must be day, week, month, quarter, year, or all")
    current = today or datetime.now().astimezone().date()
    now = None
    if include_now:
        try:
            now = sample_resources(settle_cpu=True, include_inventory=True, probe_gpu=True)
        except Exception:
            now = None
        if now:
            try:
                _maybe_record_live_sample(now, day=current.isoformat())
            except Exception:
                pass
    days = _dates_for(name, current)
    rows = []
    for stamp in days:
        loaded = _load_day(_day_path(stamp))
        rows.append(loaded if loaded else _empty(stamp))
    totals = _combine(rows)
    logged = _logged_days()
    return {
        "range": name,
        "label": dict(RANGE_LABELS).get(name, name),
        "ranges": [{"id": key, "label": label} for key, label in RANGE_LABELS],
        "start": days[0],
        "end": days[-1],
        "days": len(days),
        "logged_days": logged,
        "timezone": datetime.now().astimezone().tzname() or "local",
        "totals": totals,
        "categories": _category_rows(totals["categories"]),
        "difficulty": {key: _int(totals["difficulty"].get(key)) for key in DIFFICULTIES},
        "languages": _language_rows(totals["languages"]),
        "steps": {
            "total": totals["steps_total"],
            "tasks": totals["steps_reported"],
            "avg": _avg(totals["steps_total"], totals["steps_reported"], 2),
            "buckets": [
                {"id": key, "label": key, "count": _int(totals["step_buckets"].get(key))}
                for key in _STEP_BUCKETS
            ],
        },
        "resources": _resource_view(totals["resources"]),
        "series": [_series_row(row) for row in rows],
        "now": now,
        "notes": {
            "daily": "Each turn is added to a file for that calendar day on this computer.",
            "difficulty": (
                "Easy is one short step under 15 seconds. "
                "Hard is six or more steps, a long turn, or a heavy coding, desktop, shell, or browser task. "
                "Everything else is medium."
            ),
            "steps": "A turn with no specialist plan counts as one step.",
            "languages": "Counted from the words, file names, and code fences in what you typed.",
            "tokens": "Estimated from the turn text when the model does not report a count.",
            "cost": (
                "Estimated USD uses $0.50 per million input tokens and $1.50 per million output tokens. "
                "Cost per finished task divides that total by successful turns in the range."
            ),
        },
    }


def sample_resources(
    *,
    settle_cpu: bool = False,
    include_inventory: bool = False,
    probe_gpu: bool = True,
) -> dict[str, Any]:
    """One host reading. CPU and memory stay in-process. The GPU probe does not block a turn."""
    memory = _memory()
    cpu = _cpu_percent(settle=settle_cpu)
    gpus = _gpu_rows(wait=settle_cpu) if probe_gpu else []
    if include_inventory and not gpus:
        gpus = _inventory_gpus()
    return {
        "cpu_percent": cpu,
        "mem_percent": None if memory is None else memory["mem_percent"],
        "mem_used_gb": None if memory is None else memory["mem_used_gb"],
        "mem_total_gb": None if memory is None else memory["mem_total_gb"],
        "gpus": gpus,
        "sampled_at": time.time(),
    }


def steps_for_log(step_count: int | None) -> int:
    """Specialist steps, or one when the turn is a single reply."""
    if step_count is None or isinstance(step_count, bool):
        return 1
    try:
        n = int(step_count)
    except (TypeError, ValueError):
        return 1
    return n if n > 0 else 1


def parse_nvidia_csv(text: str) -> list[dict[str, Any]]:
    """nvidia-smi csv rows: name, utilization.gpu, memory.used, memory.total."""
    out: list[dict[str, Any]] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        try:
            parts = next(csv.reader(io.StringIO(line)))
        except csv.Error:
            continue
        if len(parts) < 4:
            continue
        name = parts[0].strip()
        if not name:
            continue
        util = _float_or_none(parts[1])
        used = _float_or_none(parts[2])
        total = _float_or_none(parts[3])
        out.append(
            {
                "name": name[:120],
                "util_percent": None if util is None else round(max(0.0, min(100.0, util)), 1),
                "mem_used_gb": None if used is None else round(used / 1024.0, 2),
                "mem_total_gb": None if total is None else round(total / 1024.0, 2),
            }
        )
        if len(out) >= 8:
            break
    return out


def cpu_percent_from_ticks(idle1: int, total1: int, idle2: int, total2: int) -> float | None:
    """Busy percent between two GetSystemTimes or /proc/stat readings."""
    delta = total2 - total1
    if delta <= 0:
        return None
    idle = idle2 - idle1
    busy = delta - idle
    pct = 100.0 * busy / delta
    return round(max(0.0, min(100.0, pct)), 1)


def _has_phrase(text: str, needle: str) -> bool:
    """Match a cue without treating it as a substring of a longer word."""
    if not needle:
        return False
    if any(ch in needle for ch in "/`"):
        return needle in text
    start = 0
    while True:
        at = text.find(needle, start)
        if at < 0:
            return False
        before = text[at - 1] if at else " "
        after_at = at + len(needle)
        after = text[after_at] if after_at < len(text) else " "
        if not before.isalnum() and not after.isalnum():
            return True
        start = at + 1


def _category(route: str, message: str) -> str:
    routed = _ROUTE_CATEGORY.get((route or "").strip().lower())
    if routed and routed != "chat":
        return routed
    text = message.lower()
    for category, needles in _CATEGORY_RULES:
        if any(_has_phrase(text, needle) for needle in needles):
            return category
    if routed == "chat":
        return "chat"
    return "other"


def _difficulty(category: str, message: str, step_count: int | None, duration_sec: float | None) -> str:
    steps = steps_for_log(step_count)
    try:
        duration = float(duration_sec or 0)
    except (TypeError, ValueError):
        duration = 0.0
    length = len(message or "")
    lowered = (message or "").lower()
    heavy = category in _HEAVY_CATEGORIES and (steps >= 3 or length >= 700 or duration >= 40)
    hinted = any(_has_phrase(lowered, hint) for hint in _HARD_HINTS)
    if steps >= 6 or duration >= 90 or length >= 1800 or heavy or hinted:
        return "hard"
    if steps <= 1 and duration < 15 and length < 240 and category in _EASY_CATEGORIES:
        return "easy"
    if steps <= 1 and duration < 8 and length < 160:
        return "easy"
    return "medium"


def _looks_like_path(token: str) -> bool:
    if "/" in token or "\\" in token:
        return True
    name = token.strip("`'\"),;:")
    return bool(name) and " " not in name and name.count(".") == 1


def _step_bucket(steps: int) -> str:
    if steps <= 1:
        return "1"
    if steps <= 3:
        return "2-3"
    if steps <= 7:
        return "4-7"
    return "8+"


def _usage_dir() -> Path:
    return obs_dir() / "usage"


def _day_path(day: str) -> Path:
    return _usage_dir() / f"{day}.json"


def _coerce_day(day: str | None) -> str:
    if day and _valid_day(day):
        return day
    return datetime.now().astimezone().date().isoformat()


def _valid_day(day: str) -> bool:
    if len(day) != 10 or day[4] != "-" or day[7] != "-":
        return False
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _empty(day: str) -> dict[str, Any]:
    return {
        "date": day,
        "requests": 0,
        "success": 0,
        "failure": 0,
        "steps_total": 0,
        "steps_reported": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "duration_sec": 0.0,
        "categories": {},
        "difficulty": {name: 0 for name in DIFFICULTIES},
        "languages": {},
        "routes": {},
        "providers": {},
        "step_buckets": {name: 0 for name in _STEP_BUCKETS},
        "resources": _empty_resources(),
        "updated_at": 0.0,
    }


def _empty_resources() -> dict[str, Any]:
    return {
        "cpu_samples": 0,
        "cpu_percent_sum": 0.0,
        "cpu_percent_max": 0.0,
        "mem_samples": 0,
        "mem_percent_sum": 0.0,
        "mem_percent_max": 0.0,
        "mem_used_gb_sum": 0.0,
        "mem_used_gb_max": 0.0,
        "mem_total_gb": None,
        "gpus": {},
    }


def _empty_gpu() -> dict[str, Any]:
    return {
        "samples": 0,
        "util_sum": 0.0,
        "util_max": 0.0,
        "mem_used_gb_sum": 0.0,
        "mem_used_gb_max": 0.0,
        "mem_total_gb": None,
    }


def _quarantine_day(path: Path) -> Path | None:
    """Move an unreadable day file aside so a fresh log can start."""
    dest = path.with_suffix(path.suffix + ".corrupt")
    n = 0
    while dest.exists() and n < 20:
        n += 1
        dest = path.with_suffix(f"{path.suffix}.corrupt.{n}")
    try:
        path.replace(dest)
        return dest
    except OSError:
        return None


def _load_or_empty(day: str) -> dict[str, Any] | None:
    """A missing or empty day starts blank.

    Oversized files are left alone (no write). Corrupt JSON is moved to
    ``*.json.corrupt`` so the next turn can open a fresh day file.
    """
    path = _day_path(day)
    try:
        if not path.is_file():
            return _empty(day)
        size = path.stat().st_size
    except OSError:
        return None
    if size == 0:
        return _empty(day)
    if size > _DAY_FILE_MAX:
        return None
    loaded = _load_day(path)
    if loaded is None:
        if _quarantine_day(path) is None:
            return None
        return _empty(day)
    return _normalize(day, loaded)


def _load_day(path: Path) -> dict[str, Any] | None:
    try:
        if not path.is_file() or path.stat().st_size > _DAY_FILE_MAX:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    return data if isinstance(data, dict) else None


def _normalize(day: str, raw: dict[str, Any]) -> dict[str, Any]:
    base = _empty(day)
    base["requests"] = _int(raw.get("requests"))
    base["success"] = _int(raw.get("success"))
    base["failure"] = _int(raw.get("failure"))
    base["steps_total"] = _int(raw.get("steps_total"))
    base["steps_reported"] = _int(raw.get("steps_reported"))
    base["tokens_in"] = _int(raw.get("tokens_in"))
    base["tokens_out"] = _int(raw.get("tokens_out"))
    try:
        base["duration_sec"] = round(float(raw.get("duration_sec") or 0), 3)
    except (TypeError, ValueError):
        base["duration_sec"] = 0.0
    base["updated_at"] = float(raw.get("updated_at") or 0)
    for key in ("categories", "languages", "routes", "providers"):
        incoming = raw.get(key)
        if isinstance(incoming, dict):
            base[key] = {str(k)[:48]: _int(v) for k, v in incoming.items() if str(k).strip()}
    incoming_diff = raw.get("difficulty")
    if isinstance(incoming_diff, dict):
        for name in DIFFICULTIES:
            base["difficulty"][name] = _int(incoming_diff.get(name))
    incoming_steps = raw.get("step_buckets")
    if isinstance(incoming_steps, dict):
        for name in _STEP_BUCKETS:
            base["step_buckets"][name] = _int(incoming_steps.get(name))
    incoming_res = raw.get("resources")
    if isinstance(incoming_res, dict):
        base["resources"] = _normalize_resources(incoming_res)
    return base


def _normalize_resources(raw: dict[str, Any]) -> dict[str, Any]:
    res = _empty_resources()
    res["cpu_samples"] = _int(raw.get("cpu_samples"))
    res["mem_samples"] = _int(raw.get("mem_samples"))
    for key in ("cpu_percent_sum", "cpu_percent_max", "mem_percent_sum", "mem_percent_max", "mem_used_gb_sum", "mem_used_gb_max"):
        try:
            res[key] = float(raw.get(key) or 0)
        except (TypeError, ValueError):
            res[key] = 0.0
    total = _float_or_none(raw.get("mem_total_gb"))
    res["mem_total_gb"] = None if total is None else round(total, 2)
    gpus = raw.get("gpus")
    if isinstance(gpus, dict):
        for name, row in list(gpus.items())[:8]:
            if not isinstance(row, dict):
                continue
            slot = _empty_gpu()
            slot["samples"] = _int(row.get("samples"))
            for key in ("util_sum", "util_max", "mem_used_gb_sum", "mem_used_gb_max"):
                try:
                    slot[key] = float(row.get(key) or 0)
                except (TypeError, ValueError):
                    slot[key] = 0.0
            mem = _float_or_none(row.get("mem_total_gb"))
            slot["mem_total_gb"] = None if mem is None else round(mem, 2)
            res["gpus"][str(name)[:120]] = slot
    return res


def _write_day(day: str, bucket: dict[str, Any]) -> None:
    path = _day_path(day)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    payload = json.dumps(bucket, indent=2, sort_keys=True)
    with tmp.open("w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


def _add_resources(bucket: dict[str, Any], sample: dict[str, Any]) -> None:
    res = bucket.setdefault("resources", _empty_resources())
    cpu = _float_or_none(sample.get("cpu_percent"))
    if cpu is not None:
        res["cpu_samples"] = _int(res.get("cpu_samples")) + 1
        res["cpu_percent_sum"] = float(res.get("cpu_percent_sum") or 0) + cpu
        res["cpu_percent_max"] = max(float(res.get("cpu_percent_max") or 0), cpu)
    mem_pct = _float_or_none(sample.get("mem_percent"))
    if mem_pct is not None:
        res["mem_samples"] = _int(res.get("mem_samples")) + 1
        res["mem_percent_sum"] = float(res.get("mem_percent_sum") or 0) + mem_pct
        res["mem_percent_max"] = max(float(res.get("mem_percent_max") or 0), mem_pct)
    used = _float_or_none(sample.get("mem_used_gb"))
    if used is not None:
        res["mem_used_gb_sum"] = float(res.get("mem_used_gb_sum") or 0) + used
        res["mem_used_gb_max"] = max(float(res.get("mem_used_gb_max") or 0), used)
    total = _float_or_none(sample.get("mem_total_gb"))
    if total is not None:
        res["mem_total_gb"] = round(total, 2)
    gpus = res.setdefault("gpus", {})
    for gpu in (sample.get("gpus") or [])[:8]:
        if not isinstance(gpu, dict):
            continue
        util = _float_or_none(gpu.get("util_percent"))
        mem_used = _float_or_none(gpu.get("mem_used_gb"))
        if util is None and mem_used is None:
            continue
        name = str(gpu.get("name") or "GPU")[:120]
        slot = gpus.setdefault(name, _empty_gpu())
        if util is not None:
            slot["samples"] = _int(slot.get("samples")) + 1
            slot["util_sum"] = float(slot.get("util_sum") or 0) + util
            slot["util_max"] = max(float(slot.get("util_max") or 0), util)
        if mem_used is not None:
            slot["mem_used_gb_sum"] = float(slot.get("mem_used_gb_sum") or 0) + mem_used
            slot["mem_used_gb_max"] = max(float(slot.get("mem_used_gb_max") or 0), mem_used)
        mem_total = _float_or_none(gpu.get("mem_total_gb"))
        if mem_total is not None:
            slot["mem_total_gb"] = round(mem_total, 2)


def _combine(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out = _empty("")
    out["resources"] = _empty_resources()
    for row in rows:
        out["requests"] += _int(row.get("requests"))
        out["success"] += _int(row.get("success"))
        out["failure"] += _int(row.get("failure"))
        out["steps_total"] += _int(row.get("steps_total"))
        out["steps_reported"] += _int(row.get("steps_reported"))
        out["tokens_in"] += _int(row.get("tokens_in"))
        out["tokens_out"] += _int(row.get("tokens_out"))
        out["duration_sec"] = round(out["duration_sec"] + float(row.get("duration_sec") or 0), 3)
        for key in ("categories", "languages", "routes", "providers"):
            for name, count in (row.get(key) or {}).items():
                out[key][name] = _int(out[key].get(name)) + _int(count)
        for name in DIFFICULTIES:
            out["difficulty"][name] += _int((row.get("difficulty") or {}).get(name))
        for name in _STEP_BUCKETS:
            out["step_buckets"][name] += _int((row.get("step_buckets") or {}).get(name))
        _merge_resources(out["resources"], row.get("resources") or {})
    requests = out["requests"]
    out["tokens"] = out["tokens_in"] + out["tokens_out"]
    out["success_rate"] = None if requests <= 0 else round(100.0 * out["success"] / requests, 1)
    out["steps_avg"] = _avg(out["steps_total"], out["steps_reported"], 2)
    out["duration_avg"] = _avg(out["duration_sec"], requests, 1)
    out.update(_cost_fields(out["tokens_in"], out["tokens_out"], requests=requests, finished=out["success"]))
    return out


def _merge_resources(dst: dict[str, Any], src: dict[str, Any]) -> None:
    if not isinstance(src, dict):
        return
    dst["cpu_samples"] += _int(src.get("cpu_samples"))
    dst["mem_samples"] += _int(src.get("mem_samples"))
    for key in ("cpu_percent_sum", "mem_percent_sum", "mem_used_gb_sum"):
        dst[key] = float(dst.get(key) or 0) + float(src.get(key) or 0)
    dst["cpu_percent_max"] = max(float(dst.get("cpu_percent_max") or 0), float(src.get("cpu_percent_max") or 0))
    dst["mem_percent_max"] = max(float(dst.get("mem_percent_max") or 0), float(src.get("mem_percent_max") or 0))
    dst["mem_used_gb_max"] = max(float(dst.get("mem_used_gb_max") or 0), float(src.get("mem_used_gb_max") or 0))
    total = _float_or_none(src.get("mem_total_gb"))
    if total is not None:
        dst["mem_total_gb"] = round(total, 2)
    for name, row in (src.get("gpus") or {}).items():
        if not isinstance(row, dict):
            continue
        slot = dst["gpus"].setdefault(str(name)[:120], _empty_gpu())
        slot["samples"] += _int(row.get("samples"))
        slot["util_sum"] = float(slot.get("util_sum") or 0) + float(row.get("util_sum") or 0)
        slot["util_max"] = max(float(slot.get("util_max") or 0), float(row.get("util_max") or 0))
        slot["mem_used_gb_sum"] = float(slot.get("mem_used_gb_sum") or 0) + float(row.get("mem_used_gb_sum") or 0)
        slot["mem_used_gb_max"] = max(float(slot.get("mem_used_gb_max") or 0), float(row.get("mem_used_gb_max") or 0))
        mem = _float_or_none(row.get("mem_total_gb"))
        if mem is not None:
            slot["mem_total_gb"] = round(mem, 2)


def _resource_view(res: dict[str, Any]) -> dict[str, Any]:
    cpu_n = _int(res.get("cpu_samples"))
    mem_n = _int(res.get("mem_samples"))
    gpus = []
    for name, row in (res.get("gpus") or {}).items():
        samples = _int(row.get("samples"))
        gpus.append(
            {
                "name": name,
                "samples": samples,
                "util_avg": _avg(float(row.get("util_sum") or 0), samples, 1),
                "util_max": None if samples <= 0 else round(float(row.get("util_max") or 0), 1),
                "mem_used_gb_avg": _avg(float(row.get("mem_used_gb_sum") or 0), samples, 2) if samples else None,
                "mem_used_gb_max": None if samples <= 0 else round(float(row.get("mem_used_gb_max") or 0), 2),
                "mem_total_gb": row.get("mem_total_gb"),
            }
        )
    gpus.sort(key=lambda item: item["name"])
    return {
        "samples": max(cpu_n, mem_n),
        "cpu_percent_avg": _avg(float(res.get("cpu_percent_sum") or 0), cpu_n, 1),
        "cpu_percent_max": None if cpu_n <= 0 else round(float(res.get("cpu_percent_max") or 0), 1),
        "mem_percent_avg": _avg(float(res.get("mem_percent_sum") or 0), mem_n, 1),
        "mem_percent_max": None if mem_n <= 0 else round(float(res.get("mem_percent_max") or 0), 1),
        "mem_used_gb_avg": _avg(float(res.get("mem_used_gb_sum") or 0), mem_n, 2),
        "mem_used_gb_max": None if mem_n <= 0 else round(float(res.get("mem_used_gb_max") or 0), 2),
        "mem_total_gb": res.get("mem_total_gb"),
        "gpus": gpus,
    }


def _cost_fields(
    tokens_in: int,
    tokens_out: int,
    *,
    requests: int,
    finished: int,
    provider: str | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    """Published estimate: total USD and cost per finished successful turn (F18)."""
    from agents.models.pricing import rates_for
    from tools.product_wave2 import task_cost

    priced = task_cost(
        _int(tokens_in),
        _int(tokens_out),
        provider=provider,
        model_id=model_id,
    )
    usd = float(priced.get("usd") or 0)
    rates = rates_for(provider, model_id)
    req = max(0, _int(requests))
    done = max(0, _int(finished))
    return {
        "cost_usd": round(usd, 6),
        "cost_per_request_usd": None if req <= 0 else round(usd / req, 6),
        "cost_per_finished_task_usd": None if done <= 0 else round(usd / done, 6),
        "cost_rates": {
            "usd_per_million_in": rates["usd_per_million_in"],
            "usd_per_million_out": rates["usd_per_million_out"],
        },
        "cost_basis": "estimated",
    }


def _series_row(row: dict[str, Any]) -> dict[str, Any]:
    requests = _int(row.get("requests"))
    success = _int(row.get("success"))
    tokens_in = _int(row.get("tokens_in"))
    tokens_out = _int(row.get("tokens_out"))
    resources = _resource_view(row.get("resources") or _empty_resources())
    cost = _cost_fields(tokens_in, tokens_out, requests=requests, finished=success)
    return {
        "date": row.get("date"),
        "requests": requests,
        "success": success,
        "failure": _int(row.get("failure")),
        "tokens": tokens_in + tokens_out,
        "cost_usd": cost["cost_usd"],
        "cost_per_finished_task_usd": cost["cost_per_finished_task_usd"],
        "steps_avg": _avg(_int(row.get("steps_total")), _int(row.get("steps_reported")), 2),
        "cpu_percent_avg": resources["cpu_percent_avg"],
        "mem_percent_avg": resources["mem_percent_avg"],
    }


def _category_rows(counts: dict[str, int]) -> list[dict[str, Any]]:
    known = {key for key, _label in CATEGORIES}
    rows = [{"id": key, "label": label, "count": _int(counts.get(key))} for key, label in CATEGORIES]
    extra = [key for key in counts if key not in known]
    for key in sorted(extra):
        rows.append({"id": key, "label": key, "count": _int(counts.get(key))})
    return rows


def _language_rows(counts: dict[str, int]) -> list[dict[str, Any]]:
    rows = [
        {"id": key, "label": _LANG_LABEL.get(key, key), "count": _int(count)}
        for key, count in counts.items()
        if _int(count) > 0
    ]
    rows.sort(key=lambda item: (-item["count"], item["label"]))
    return rows


def _dates_for(window: str, today: date) -> list[str]:
    if window == "all":
        return _all_dates(today)
    count = RANGES[window]
    return _span(today, count)


def _span(today: date, count: int) -> list[str]:
    start = today - timedelta(days=count - 1)
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def _all_dates(today: date) -> list[str]:
    found: list[date] = []
    folder = _usage_dir()
    if folder.is_dir():
        for path in folder.glob("*.json"):
            if _valid_day(path.stem):
                found.append(datetime.strptime(path.stem, "%Y-%m-%d").date())
    past = [item for item in found if item <= today]
    if not past:
        return [today.isoformat()]
    earliest = min(past)
    if (today - earliest).days + 1 > _ALL_CAP_DAYS:
        earliest = today - timedelta(days=_ALL_CAP_DAYS - 1)
    return _span(today, (today - earliest).days + 1)


def _logged_days() -> int:
    folder = _usage_dir()
    if not folder.is_dir():
        return 0
    return sum(1 for path in folder.glob("*.json") if _valid_day(path.stem))


def _maybe_record_live_sample(sample: dict[str, Any], *, day: str | None = None) -> None:
    global _PAGE_SAMPLE_AT
    now = time.time()
    if now - _PAGE_SAMPLE_AT < _PAGE_SAMPLE_GAP:
        return
    _PAGE_SAMPLE_AT = now
    record_resource_sample(sample, day=day)


def _bump(bucket: dict[str, int], key: str) -> None:
    name = (key or "").strip()[:48]
    if not name:
        return
    bucket[name] = _int(bucket.get(name)) + 1


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text or "N/A" in text.upper():
            return None
        value = text
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _avg(total: float, count: int, places: int) -> float | None:
    if count <= 0:
        return None
    return round(float(total) / count, places)


def _cpu_percent(*, settle: bool) -> float | None:
    global _CPU_PREV
    ticks = _cpu_ticks()
    if ticks is None:
        return None
    now = time.perf_counter()
    with _CPU_LOCK:
        prev = _CPU_PREV
        _CPU_PREV = (now, ticks[0], ticks[1])
    if prev is None:
        if not settle:
            return None
        time.sleep(0.08)
        return _cpu_percent(settle=False)
    return cpu_percent_from_ticks(prev[1], prev[2], ticks[0], ticks[1])


def _cpu_ticks() -> tuple[int, int] | None:
    if sys.platform == "win32":
        return _win_cpu_ticks()
    proc = Path("/proc/stat")
    if proc.is_file():
        return _linux_cpu_ticks(proc)
    return None


def _win_cpu_ticks() -> tuple[int, int] | None:
    try:
        import ctypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

        def as_int(item: FILETIME) -> int:
            return (int(item.dwHighDateTime) << 32) | int(item.dwLowDateTime)

        idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
        ok = ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        )
        if not ok:
            return None
        idle_v = as_int(idle)
        total = as_int(kernel) + as_int(user)
        return idle_v, total
    except Exception:
        return None


def _linux_cpu_ticks(path: Path) -> tuple[int, int] | None:
    try:
        line = path.read_text(encoding="utf-8").splitlines()[0]
    except OSError:
        return None
    parts = line.split()
    if not parts or parts[0] != "cpu":
        return None
    try:
        nums = [int(part) for part in parts[1:]]
    except ValueError:
        return None
    if len(nums) < 4:
        return None
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
    return idle, sum(nums)


def _memory() -> dict[str, float] | None:
    if sys.platform == "win32":
        return _win_memory()
    proc = Path("/proc/meminfo")
    if proc.is_file():
        return _linux_memory(proc)
    return None


def _win_memory() -> dict[str, float] | None:
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return None
        total = int(stat.ullTotalPhys)
        used = max(0, total - int(stat.ullAvailPhys))
        if total <= 0:
            return None
        return {
            "mem_percent": float(stat.dwMemoryLoad),
            "mem_used_gb": round(used / (1024**3), 2),
            "mem_total_gb": round(total / (1024**3), 2),
        }
    except Exception:
        return None


def _linux_memory(path: Path) -> dict[str, float] | None:
    info: dict[str, float] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        key, _, rest = line.partition(":")
        bits = rest.split()
        if not bits:
            continue
        try:
            info[key] = float(bits[0])
        except ValueError:
            continue
    total = info.get("MemTotal")
    avail = info.get("MemAvailable", info.get("MemFree"))
    if not total or avail is None or total <= 0:
        return None
    used = max(0.0, total - avail)
    return {
        "mem_percent": round(100.0 * used / total, 1),
        "mem_used_gb": round(used / (1024**2), 2),
        "mem_total_gb": round(total / (1024**2), 2),
    }


def _gpu_rows(*, wait: bool) -> list[dict[str, Any]]:
    smi = _nvidia_path()
    if not smi:
        return []
    with _GPU_LOCK:
        fresh = _GPU["rows"] is not None and time.time() - float(_GPU["at"]) < _GPU_TTL
        if fresh:
            return list(_GPU["rows"])
        if not _GPU["busy"]:
            _GPU["busy"] = True
            _GPU_EVENT.clear()
            threading.Thread(target=_refresh_gpu, args=(smi,), name="prometheus-gpu-sample", daemon=True).start()
        elif not wait:
            return list(_GPU["rows"] or [])
    if not wait:
        return list(_GPU["rows"] or [])
    _GPU_EVENT.wait(1.2)
    with _GPU_LOCK:
        return list(_GPU["rows"] or [])


def _refresh_gpu(smi: str) -> None:
    rows: list[dict[str, Any]] = []
    try:
        rows = parse_nvidia_csv(_run_smi(smi))
    except Exception:
        rows = []
    with _GPU_LOCK:
        _GPU["rows"] = rows
        _GPU["at"] = time.time()
        _GPU["busy"] = False
    _GPU_EVENT.set()


def _nvidia_path() -> str:
    now = time.time()
    if now - float(_SMI["at"]) < 60:
        return str(_SMI["path"] or "")
    path = shutil.which("nvidia-smi") or ""
    _SMI["at"] = now
    _SMI["path"] = path
    return path


def _run_smi(smi: str) -> str:
    cmd = [
        smi,
        "--query-gpu=name,utilization.gpu,memory.used,memory.total",
        "--format=csv,noheader,nounits",
    ]
    try:
        from tools.win_subprocess import popen_hidden

        proc = popen_hidden(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except Exception:
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except (OSError, subprocess.SubprocessError):
            return ""
    try:
        out, _err = proc.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=1)
        except Exception:
            pass
        return ""
    if proc.returncode != 0:
        return ""
    return out or ""


def _inventory_gpus() -> list[dict[str, Any]]:
    try:
        from agents.hardware import hardware_snapshot

        snap = hardware_snapshot(refresh=False)
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for device in snap.get("devices") or []:
        if not isinstance(device, dict) or device.get("kind") != "gpu":
            continue
        name = str(device.get("name") or "GPU")[:120]
        total = _float_or_none(device.get("memory_gb"))
        out.append(
            {
                "name": name,
                "util_percent": None,
                "mem_used_gb": None,
                "mem_total_gb": None if total is None else round(total, 2),
            }
        )
        if len(out) >= 8:
            break
    return out
