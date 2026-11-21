"""Defer an orchestrator turn until the clock the user named.

The supervisor model cannot invent a schedule. A clock in the user message,
a yes to an offer, or `/schedule` creates a row. A standing check still runs,
then the reply asks whether to repeat it. The lifespan tick runs due rows
back through the router graph.

Default product path: ``memory/orchestrator_schedules.json``.

Opt-in SQLite dual-write via ``PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE`` /
``orchestrator_schedules_sqlite`` (Wave84; default **off**) mirrors each
``_save`` into MigrationStore ``legacy_orchestrator_schedules``. Opt-in
JSON-off via ``PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF`` /
``orchestrator_schedules_json_off`` (Wave85; default **off**; fail-closed
without sqlite) skips the JSON file and seeds from SQLite. Opt-in
schedule-offers dual-write via ``PROMETHEUS_SCHEDULE_OFFERS_SQLITE`` /
``schedule_offers_sqlite`` (Wave86; default **off**) mirrors each
``_write_offers`` into ``legacy_schedule_offers`` while JSON remains written.
Opt-in offers JSON-off via ``PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF`` /
``schedule_offers_json_off`` (Wave87; default **off**; fail-closed without
sqlite) skips ``schedule_offers.json`` and seeds from SQLite.
Does **not** claim S2 Go, flip product defaults, or delete existing JSON.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

_LOCK = threading.Lock()
_SCHEDULE_MAX = 1_000_000
_OFFER_MAX = 256_000
_LOG = logging.getLogger("prometheus.schedule")
_SCHEDULE_CACHE: tuple[str, int, int, list[dict[str, Any]]] | None = None
_OFFER_CACHE: tuple[str, int, int, dict[str, Any]] | None = None
_SQLITE_SCHEDULE_KEY = "__orchestrator_schedules_sqlite__"
_SQLITE_OFFER_KEY = "__schedule_offers_sqlite__"
_MIN_ONCE_SEC = 30
_MAX_ONCE_SEC = 14 * 24 * 3600
_MIN_INTERVAL_SEC = 5 * 60
_MAX_INTERVAL_SEC = 24 * 3600
_DEFAULT_TASK = "Check in on this chat."
_DEFAULT_CADENCE = "every weekday at 9am"
_OFFER_HOURS = 12
_SUGGESTION = (
    "\n\nWhat you just asked seems like something you would need regular updates on. "
    "Would you like me to schedule it? Say **yes** and I’ll run it every weekday at 9:00 AM, "
    "or name a time (every morning, every 2 hours)."
)
_STRONG_WATCH = re.compile(
    r"\b(?:monitor|keep an eye|keep me posted|keep me updated|keep tabs|"
    r"let me know (?:if|when)|update me|from now on|regularly|each morning)\b",
    re.I,
)
_WATCH = re.compile(
    r"\b(?:check(?:\s+on)?\s+(?:the\s+)?(?:build|deploy(?:ment)?|tests?|ci|pipeline|inbox|emails?|calendar|status|server|site|prod(?:uction)?|main)|"
    r"(?:build|deploy(?:ment)?|ci|pipeline|inbox)\s+status|"
    r"status of|health of|any (?:failing|failed)|"
    r"is the (?:build|deploy|site|server|ci)|"
    r"how(?:'s| is) (?:the )?(?:build|deploy|market|stock|inbox|site)|"
    r"check if\b.{0,48}\b(?:fail|down|up|green|healthy|pass|broken|running)|"
    r"(?:stock|share) price|price of|quote for)\b",
    re.I,
)
_ONE_SHOT = re.compile(
    r"\b(?:fix|implement|refactor|write|create|edit|patch|delete|click|explain|"
    r"what is|what's|how do i|why)\b",
    re.I,
)
_YES = re.compile(
    r"^(?:yes|yeah|yep|yup|sure|ok|okay|y|please|do it|schedule it|sounds good|go ahead|"
    r"yes please|please do)\b[.!]?\s*(.*)$",
    re.I,
)
_CADENCE = re.compile(
    r"^(?:every\b|daily\b|weekdays?\b|each\s+morning\b|in\s+\d|after\s+\d|tomorrow\b|at\s+\d)",
    re.I,
)
_NO = re.compile(
    r"^(?:no|nope|nah|not now|no thanks|don't|do not schedule(?: it)?)(?:\s+thanks)?[.!?]*$",
    re.I,
)

_UNIT = r"(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)"
_CLOCK = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"
_DAY = (
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)"
)
_WEEKDAYS = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}
_PART_HOUR = {"morning": 9, "afternoon": 15, "evening": 18, "night": 20}

_EVERY_INTERVAL_LEAD = re.compile(
    rf"^(?:please\s+)?(?:(?:remind|ping)\s+me\s+)?every\s+(\d+(?:\.\d+)?)\s*{_UNIT}\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_EVERY_INTERVAL_TRAIL = re.compile(
    rf"^(.*\S)\s+every\s+(\d+(?:\.\d+)?)\s*{_UNIT}\s*[.!]?\s*$",
    re.I,
)
_EVERY_HOUR_LEAD = re.compile(
    r"^(?:please\s+)?(?:(?:remind|ping)\s+me\s+)?every\s+hour\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_EVERY_HOUR_TRAIL = re.compile(r"^(.*\S)\s+every\s+hour\s*[.!]?\s*$", re.I)
_EVERY_CLOCK_LEAD = re.compile(
    rf"^(?:please\s+)?(?:(?:remind|ping)\s+me\s+)?(every\s+day|daily|every\s+weekday|weekdays|every\s+morning)\s+at\s+{_CLOCK}\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_EVERY_CLOCK_TRAIL = re.compile(
    rf"^(.*\S)\s+(every\s+day|daily|every\s+weekday|weekdays|every\s+morning)\s+at\s+{_CLOCK}\s*[.!]?\s*$",
    re.I,
)
_EVERY_MORNING_LEAD = re.compile(
    r"^(?:please\s+)?(?:(?:remind|ping)\s+me\s+)?every\s+morning\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_DAY_LEAD = re.compile(
    rf"^(?:please\s+)?(?:(?:remind|ping)\s+me\s+)?every\s+{_DAY}\s+at\s+{_CLOCK}\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_DAY_TRAIL = re.compile(
    rf"^(.*\S)\s+every\s+{_DAY}\s+at\s+{_CLOCK}\s*[.!]?\s*$",
    re.I,
)
_REMIND_IN = re.compile(
    rf"^(?:please\s+)?(?:(?:remind|ping)\s+me|check\s+back)\s+(?:in|after)\s+(\d+(?:\.\d+)?)\s*{_UNIT}\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_LEAD_DELAY = re.compile(
    rf"^(?:please\s+)?(?:in|after)\s+(\d+(?:\.\d+)?)\s*{_UNIT}\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_AN_HOUR = re.compile(
    r"^(?:please\s+)?in\s+(?:an|one)\s+hour\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_TRAIL_DELAY = re.compile(
    rf"^(.*\S)\s+(?:in|after)\s+(\d+(?:\.\d+)?)\s*{_UNIT}\s*[.!]?\s*$",
    re.I,
)
_TOMORROW_LEAD = re.compile(
    rf"^(?:please\s+)?(?:(?:remind|ping)\s+me\s+)?tomorrow(?:\s+(morning|afternoon|evening|night))?(?:\s+at\s+{_CLOCK})?\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_TOMORROW_TRAIL = re.compile(
    rf"^(.*\S)\s+tomorrow(?:\s+(morning|afternoon|evening|night))?(?:\s+at\s+{_CLOCK})?\s*[.!]?\s*$",
    re.I,
)
_REMIND_AT = re.compile(
    rf"^(?:please\s+)?(?:remind|ping)\s+me\s+at\s+{_CLOCK}\b[,:]?\s*(?:to\s+)?(.*)$",
    re.I,
)
_AT_TRAIL = re.compile(
    rf"^(.*\S)\s+at\s+{_CLOCK}\s*[.!]?\s*$",
    re.I,
)
_CALENDAR_NOW = re.compile(
    r"\b(?:add|create|schedule|book|put)\b.{0,48}\b(?:meeting|event|appointment|calendar)\b"
    r"|\b(?:on my calendar|calendar event)\b",
    re.I,
)
_EXPLICIT = re.compile(
    r"\b(?:remind me|ping me|check back)\b"
    r"|\bevery\s+(?:day|weekday|morning|hour|\d+)\b"
    r"|^(?:please\s+)?(?:in|after)\s+\d+",
    re.I,
)


def _path() -> Path:
    from config import data_root

    return data_root() / "memory" / "orchestrator_schedules.json"


def _schedules_sqlite_enabled() -> bool:
    try:
        from config import orchestrator_schedules_sqlite_enabled

        return bool(orchestrator_schedules_sqlite_enabled())
    except Exception:
        return False


def _schedules_json_off_active() -> bool:
    try:
        from config import orchestrator_schedules_json_off_enabled

        return bool(orchestrator_schedules_json_off_enabled())
    except Exception:
        return False


def _mirror_schedules_to_sqlite(items: list[dict[str, Any]]) -> None:
    """Best-effort dual-write of the full schedule list (Wave84)."""
    if not _schedules_sqlite_enabled():
        return
    try:
        from runtime.store_migration import sync_product_orchestrator_schedules

        sync_product_orchestrator_schedules(items)
    except Exception:
        return


def _load_schedules_from_sqlite() -> list[dict[str, Any]]:
    """Seed schedules from legacy_orchestrator_schedules (Wave85 JSON-off)."""
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        rows = store.list_product_orchestrator_schedules(limit=2000)
    except Exception:
        return []
    return _copy_rows(rows)


def clear_schedules_for_tests() -> None:
    """Drop in-process schedule + offer caches (Wave84–87 dual-write / JSON-off)."""
    global _SCHEDULE_CACHE, _OFFER_CACHE
    with _LOCK:
        _SCHEDULE_CACHE = None
        _OFFER_CACHE = None
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


def _offers_sqlite_enabled() -> bool:
    try:
        from config import schedule_offers_sqlite_enabled

        return bool(schedule_offers_sqlite_enabled())
    except Exception:
        return False


def _offers_json_off_active() -> bool:
    try:
        from config import schedule_offers_json_off_enabled

        return bool(schedule_offers_json_off_enabled())
    except Exception:
        return False


def _mirror_offers_to_sqlite(data: dict[str, Any]) -> None:
    """Best-effort dual-write of the full offer map (Wave86)."""
    if not _offers_sqlite_enabled():
        return
    try:
        from runtime.store_migration import sync_product_schedule_offers

        sync_product_schedule_offers(data)
    except Exception:
        return


def _load_offers_from_sqlite() -> dict[str, Any]:
    """Seed offers from legacy_schedule_offers (Wave87 JSON-off)."""
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        data = store.list_product_schedule_offers(limit=2000)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return _copy_offers(data)


def _copy_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    copied: list[dict[str, Any]] = []
    for row in items:
        item = dict(row)
        if isinstance(item.get("weekdays"), list):
            item["weekdays"] = list(item["weekdays"])
        if isinstance(item.get("custom_agent_tools"), list):
            item["custom_agent_tools"] = list(item["custom_agent_tools"])
        copied.append(item)
    return copied


def _load() -> list[dict[str, Any]]:
    global _SCHEDULE_CACHE
    # Wave85: when JSON-off is armed, SQLite is product-authoritative.
    if _schedules_json_off_active():
        if (
            _SCHEDULE_CACHE is not None
            and _SCHEDULE_CACHE[0] == _SQLITE_SCHEDULE_KEY
        ):
            return _copy_rows(_SCHEDULE_CACHE[3])
        items = _load_schedules_from_sqlite()
        _SCHEDULE_CACHE = (
            _SQLITE_SCHEDULE_KEY,
            len(items),
            0,
            _copy_rows(items),
        )
        return _copy_rows(items)

    path = _path()
    key = os.path.normcase(str(path))
    try:
        st = path.stat()
    except OSError:
        if _SCHEDULE_CACHE is not None and _SCHEDULE_CACHE[0] == key:
            _SCHEDULE_CACHE = None
        return []
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    if (
        _SCHEDULE_CACHE is not None
        and _SCHEDULE_CACHE[0] == key
        and _SCHEDULE_CACHE[1] == stamp[0]
        and _SCHEDULE_CACHE[2] == stamp[1]
    ):
        return _copy_rows(_SCHEDULE_CACHE[3])
    if st.st_size > _SCHEDULE_MAX:
        return []
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_SCHEDULE_MAX)
            more = handle.read(1)
        if more:
            return []
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, list):
        items = [row for row in data if isinstance(row, dict)]
    elif isinstance(data, dict) and isinstance(data.get("schedules"), list):
        items = [row for row in data["schedules"] if isinstance(row, dict)]
    else:
        items = []
    _SCHEDULE_CACHE = (key, stamp[0], stamp[1], _copy_rows(items))
    return _copy_rows(items)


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
    if size > _SCHEDULE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_SCHEDULE_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return False
    if isinstance(data, list):
        return True
    return isinstance(data, dict) and isinstance(data.get("schedules"), list)


def _save(items: list[dict[str, Any]]) -> bool:
    """Write the schedule file. Oversized or unreadable bytes stay on disk."""
    global _SCHEDULE_CACHE
    # Wave85: JSON-off skips orchestrator_schedules.json; SQLite is durable.
    if _schedules_json_off_active():
        _SCHEDULE_CACHE = (
            _SQLITE_SCHEDULE_KEY,
            len(items),
            0,
            _copy_rows(items),
        )
        _mirror_schedules_to_sqlite(items)
        return True
    path = _path()
    if not _replace_ok(path):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    _mirror_schedules_to_sqlite(items)
    try:
        st = path.stat()
    except OSError:
        _SCHEDULE_CACHE = None
        return True
    _SCHEDULE_CACHE = (
        os.path.normcase(str(path)),
        int(st.st_mtime_ns),
        int(st.st_size),
        _copy_rows(items),
    )
    return True


def _now(now: datetime | None = None) -> datetime:
    current = now or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return current


def _task(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip(" ,.:;-"))
    cleaned = re.sub(r"^(?:please|to)\s+", "", cleaned, flags=re.I).strip()
    return cleaned[:2000] or _DEFAULT_TASK


def _seconds(amount: str, unit: str, *, repeating: bool) -> int:
    n = float(amount)
    name = (unit or "m").lower()
    if name.startswith("h"):
        sec = int(n * 3600)
    elif name.startswith("m"):
        sec = int(n * 60)
    else:
        sec = int(n)
    if repeating:
        return max(_MIN_INTERVAL_SEC, min(sec, _MAX_INTERVAL_SEC))
    return max(_MIN_ONCE_SEC, min(sec, _MAX_ONCE_SEC))


def _clock_hour(hour: int, minute: int, ampm: str) -> Optional[tuple[int, int]]:
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    mark = (ampm or "").lower()
    if mark == "pm" and hour < 12:
        hour += 12
    elif mark == "am" and hour == 12:
        hour = 0
    elif mark == "am" and hour > 12:
        return None
    elif mark == "pm" and hour > 12:
        return None
    elif not mark and hour > 23:
        return None
    return hour, minute


def _next_at(now: datetime, hour: int, minute: int, ampm: str, *, hour_only: bool) -> Optional[datetime]:
    if hour_only and not (ampm or "").strip() and minute == 0 and hour <= 12:
        choices: list[datetime] = []
        hours = {hour, hour + 12} if hour < 12 else {hour}
        if hour == 12:
            hours = {0, 12}
        for h in hours:
            if not 0 <= h <= 23:
                continue
            nxt = now.replace(hour=h, minute=0, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
            choices.append(nxt)
        return min(choices) if choices else None
    parsed = _clock_hour(hour, minute, ampm)
    if parsed is None:
        return None
    h, m = parsed
    nxt = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return nxt


def _roll_weekdays(nxt: datetime, allowed: set[int]) -> datetime:
    for _ in range(8):
        if nxt.weekday() in allowed:
            return nxt
        nxt += timedelta(days=1)
    return nxt


def _apply_quiet(when: datetime) -> tuple[datetime, bool]:
    from config import in_quiet_hours

    local = when.astimezone()
    try:
        inside = bool(in_quiet_hours(local))
    except Exception:
        return when, False
    if not inside:
        return when, False
    try:
        from custom_agents.schedule import quiet_hours_end

        end = quiet_hours_end(local)
    except Exception:
        return when, False
    if end is None:
        return when, False
    if end.tzinfo is None:
        end = end.replace(tzinfo=local.tzinfo)
    if end <= local:
        return when, False
    return end, True


def _label(when: datetime) -> str:
    local = when.astimezone()
    clock = local.strftime("%I:%M %p").lstrip("0")
    return f"{local.strftime('%a %d %b')}, {clock}"


def _spec(
    *,
    kind: str,
    task: str,
    when: datetime,
    interval_sec: int = 0,
    time_hhmm: str = "",
    weekdays: Optional[list[int]] = None,
) -> dict[str, Any]:
    held_when, held = _apply_quiet(when)
    days = list(weekdays or [])
    return {
        "kind": kind,
        "task": _task(task),
        "when": held_when,
        "requested_at": when.astimezone(timezone.utc).isoformat(),
        "interval_sec": int(interval_sec or 0),
        "time": time_hhmm,
        "weekdays": days,
        "held_for_quiet_hours": held,
    }


def _once_delay(amount: str, unit: str, task: str, now: datetime) -> dict[str, Any]:
    sec = _seconds(amount, unit, repeating=False)
    return _spec(kind="once", task=task, when=now + timedelta(seconds=sec))


def _interval(amount: str, unit: str, task: str, now: datetime) -> dict[str, Any]:
    sec = _seconds(amount, unit, repeating=True)
    return _spec(kind="interval", task=task, when=now + timedelta(seconds=sec), interval_sec=sec)


def _daily(kind_word: str, hour: str, minute: str, ampm: str, task: str, now: datetime) -> Optional[dict[str, Any]]:
    when = _next_at(now, int(hour), int(minute or 0), ampm or "", hour_only=False)
    if when is None:
        return None
    word = (kind_word or "").lower()
    if "weekday" in word:
        kind = "weekdays"
        days = [0, 1, 2, 3, 4]
        when = _roll_weekdays(when, set(days))
    else:
        kind = "daily"
        days = list(range(7))
    parsed = _clock_hour(when.hour, when.minute, "")
    hhmm = f"{parsed[0]:02d}:{parsed[1]:02d}" if parsed else f"{when.hour:02d}:{when.minute:02d}"
    return _spec(kind=kind, task=task, when=when, time_hhmm=hhmm, weekdays=days)


def parse_user_schedule(message: str, *, now: datetime | None = None) -> Optional[dict[str, Any]]:
    """Return a schedule spec when the user named a time. Otherwise None.

    Creating a calendar event stays a live Google turn. A duration ("for 30
    minutes") is not a schedule.
    """
    text = re.sub(r"\s+", " ", (message or "").strip())
    if not text:
        return None
    current = _now(now)
    explicit = bool(_EXPLICIT.search(text))
    calendar = bool(_CALENDAR_NOW.search(text))

    match = _EVERY_INTERVAL_LEAD.match(text)
    if match:
        return _interval(match.group(1), match.group(2), match.group(3), current)
    match = _EVERY_INTERVAL_TRAIL.match(text)
    if match:
        return _interval(match.group(2), match.group(3), match.group(1), current)
    match = _EVERY_HOUR_LEAD.match(text)
    if match:
        return _interval("1", "hour", match.group(1), current)
    match = _EVERY_HOUR_TRAIL.match(text)
    if match:
        return _interval("1", "hour", match.group(1), current)

    match = _EVERY_CLOCK_LEAD.match(text)
    if match:
        return _daily(match.group(1), match.group(2), match.group(3) or "", match.group(4) or "", match.group(5), current)
    match = _EVERY_CLOCK_TRAIL.match(text)
    if match:
        return _daily(match.group(2), match.group(3), match.group(4) or "", match.group(5) or "", match.group(1), current)
    match = _DAY_LEAD.match(text)
    if match:
        day = _WEEKDAYS[match.group(1).lower()]
        when = _next_at(current, int(match.group(2)), int(match.group(3) or 0), match.group(4) or "", hour_only=False)
        if when is None:
            return None
        when = _roll_weekdays(when, {day})
        hhmm = f"{when.hour:02d}:{when.minute:02d}"
        return _spec(kind="weekly", task=match.group(5), when=when, time_hhmm=hhmm, weekdays=[day])
    match = _DAY_TRAIL.match(text)
    if match:
        day = _WEEKDAYS[match.group(2).lower()]
        when = _next_at(current, int(match.group(3)), int(match.group(4) or 0), match.group(5) or "", hour_only=False)
        if when is None:
            return None
        when = _roll_weekdays(when, {day})
        hhmm = f"{when.hour:02d}:{when.minute:02d}"
        return _spec(kind="weekly", task=match.group(1), when=when, time_hhmm=hhmm, weekdays=[day])
    match = _EVERY_MORNING_LEAD.match(text)
    if match:
        when = _next_at(current, 8, 0, "am", hour_only=False)
        if when is None:
            return None
        return _spec(kind="daily", task=match.group(1), when=when, time_hhmm="08:00", weekdays=list(range(7)))

    match = _REMIND_IN.match(text)
    if match:
        return _once_delay(match.group(1), match.group(2), match.group(3), current)
    match = _LEAD_DELAY.match(text)
    if match:
        return _once_delay(match.group(1), match.group(2), match.group(3), current)
    match = _AN_HOUR.match(text)
    if match:
        return _once_delay("1", "hour", match.group(1), current)
    match = _TRAIL_DELAY.match(text)
    if match:
        return _once_delay(match.group(2), match.group(3), match.group(1), current)

    if calendar and not explicit:
        return None

    match = _TOMORROW_LEAD.match(text)
    if match:
        return _tomorrow(match.group(1) or "", match.group(2) or "", match.group(3) or "", match.group(4) or "", match.group(5), current)
    match = _TOMORROW_TRAIL.match(text)
    if match:
        return _tomorrow(match.group(2) or "", match.group(3) or "", match.group(4) or "", match.group(5) or "", match.group(1), current)
    match = _REMIND_AT.match(text)
    if match:
        hour_only = not (match.group(2) or match.group(3))
        when = _next_at(current, int(match.group(1)), int(match.group(2) or 0), match.group(3) or "", hour_only=hour_only)
        if when is None:
            return None
        return _spec(kind="once", task=match.group(4), when=when, time_hhmm=f"{when.hour:02d}:{when.minute:02d}")
    match = _AT_TRAIL.match(text)
    if match and (match.group(3) or match.group(4)):
        when = _next_at(current, int(match.group(2)), int(match.group(3) or 0), match.group(4) or "", hour_only=False)
        if when is None:
            return None
        return _spec(kind="once", task=match.group(1), when=when, time_hhmm=f"{when.hour:02d}:{when.minute:02d}")
    return None


def _tomorrow(part: str, hour: str, minute: str, ampm: str, task: str, now: datetime) -> Optional[dict[str, Any]]:
    day = (now + timedelta(days=1)).replace(second=0, microsecond=0)
    if hour:
        parsed = _clock_hour(int(hour), int(minute or 0), ampm)
        if parsed is None:
            return None
        when = day.replace(hour=parsed[0], minute=parsed[1])
    else:
        when = day.replace(hour=_PART_HOUR.get((part or "").lower(), 9), minute=0)
    return _spec(kind="once", task=task, when=when, time_hhmm=f"{when.hour:02d}:{when.minute:02d}")


def _public(row: dict[str, Any]) -> dict[str, Any]:
    when = row.get("when")
    if isinstance(when, datetime):
        stamp = when.astimezone(timezone.utc).isoformat()
        label = _label(when)
    else:
        stamp = str(row.get("next_run_at") or "")
        label = str(row.get("when_label") or stamp)
    kind = str(row.get("kind") or "once")
    extra = ""
    if kind == "interval" and row.get("interval_sec"):
        sec = int(row["interval_sec"])
        if sec % 3600 == 0:
            extra = f" Then again every {sec // 3600} hour(s)."
        else:
            extra = f" Then again every {max(1, sec // 60)} minutes."
    elif kind == "daily" and row.get("time"):
        extra = f" Then again every day at {row['time']}."
    elif kind == "weekdays" and row.get("time"):
        extra = f" Then again on weekdays at {row['time']}."
    elif kind == "weekly" and row.get("time"):
        extra = f" Then again weekly at {row['time']}."
    quiet = ""
    if row.get("held_for_quiet_hours"):
        quiet = " Quiet hours are on, so the first run waits until that window ends."
    reply = (
        f"Scheduled for **{label}**.{extra}{quiet}\n\n"
        f"Task: {row.get('task') or _DEFAULT_TASK}\n\n"
        f"`{row.get('id')}` — `/schedule` lists these. `/schedule stop` cancels them for this chat."
    )
    return {
        "id": row.get("id"),
        "chat_id": row.get("chat_id") or "",
        "task": row.get("task") or _DEFAULT_TASK,
        "kind": kind,
        "next_run_at": stamp,
        "when_label": label,
        "interval_sec": int(row.get("interval_sec") or 0),
        "time": row.get("time") or "",
        "weekdays": list(row.get("weekdays") or []),
        "held_for_quiet_hours": bool(row.get("held_for_quiet_hours")),
        "reply": reply,
    }


_PER_CHAT_CAP = 40
_SCHEDULE_ROW_CAP = 400


def _cap_rows(items: list[dict[str, Any]], chat_id: str) -> list[dict[str, Any]]:
    """Keep at most 40 rows for each chat and 400 rows in the file.

    A chat under the per-chat cap is left intact while the file is under the
    global cap. Past that cap, the oldest rows are dropped. The newest row for
    the chat being saved is kept.
    """

    def stamp(item: dict[str, Any]) -> str:
        return str(item.get("created_at") or "")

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
    if len(kept) <= _SCHEDULE_ROW_CAP:
        return kept
    own = [row for row in kept if str(row.get("chat_id") or "") == str(chat_id or "")]
    protected = own[-1] if own else None
    ranked = sorted(kept, key=stamp)
    overflow = len(ranked) - _SCHEDULE_ROW_CAP
    droppable = [row for row in ranked if row is not protected]
    drop = {id(row) for row in droppable[:overflow]}
    return [row for row in kept if id(row) not in drop]


def defer_message(
    message: str,
    *,
    chat_id: str = "",
    coding_mode: bool = False,
    custom_agent_id: str = "",
    custom_agent_tools: Optional[list] = None,
    google_session_id: str = "",
    now: datetime | None = None,
) -> Optional[dict[str, Any]]:
    """Store a schedule parsed from the user message. None when there is no clock."""
    spec = parse_user_schedule(message, now=now)
    if not spec:
        return None
    when: datetime = spec["when"]
    row = {
        "id": "sch_" + uuid.uuid4().hex[:10],
        "chat_id": chat_id or "",
        "task": spec["task"],
        "kind": spec["kind"],
        "next_run_at": when.astimezone(timezone.utc).isoformat(),
        "when_label": _label(when),
        "requested_at": spec.get("requested_at") or "",
        "interval_sec": int(spec.get("interval_sec") or 0),
        "time": spec.get("time") or "",
        "weekdays": list(spec.get("weekdays") or []),
        "held_for_quiet_hours": bool(spec.get("held_for_quiet_hours")),
        "enabled": True,
        "created_at": _now(now).astimezone(timezone.utc).isoformat(),
        "fires": 0,
        "last_status": "",
        "last_error": "",
        "coding_mode": bool(coding_mode),
        "custom_agent_id": (custom_agent_id or "")[:80],
        "custom_agent_tools": list(custom_agent_tools) if isinstance(custom_agent_tools, list) else None,
        "google_session_id": (google_session_id or "")[:120],
        "when": when,
    }
    with _LOCK:
        items = [
            item
            for item in _load()
            if not (
                item.get("enabled", True)
                and item.get("chat_id") == row["chat_id"]
                and item.get("task") == row["task"]
                and item.get("kind") == row["kind"]
            )
        ]
        stored = {k: v for k, v in row.items() if k != "when"}
        items.append(stored)
        wrote = _save(_cap_rows(items, row["chat_id"]))
        if not wrote:
            return None
    return _public(row)


def _offers_path() -> Path:
    return _path().with_name("schedule_offers.json")


def _copy_offers(data: dict[str, Any]) -> dict[str, Any]:
    copied: dict[str, Any] = {}
    for key, row in data.items():
        if not isinstance(row, dict):
            continue
        item = dict(row)
        tools = item.get("custom_agent_tools")
        if isinstance(tools, list):
            item["custom_agent_tools"] = list(tools)
        copied[str(key)] = item
    return copied


def _read_offers() -> dict[str, Any]:
    global _OFFER_CACHE
    # Wave87: when JSON-off is armed, SQLite is product-authoritative.
    if _offers_json_off_active():
        if (
            _OFFER_CACHE is not None
            and _OFFER_CACHE[0] == _SQLITE_OFFER_KEY
        ):
            return _copy_offers(_OFFER_CACHE[3])
        data = _load_offers_from_sqlite()
        _OFFER_CACHE = (
            _SQLITE_OFFER_KEY,
            len(data),
            0,
            _copy_offers(data),
        )
        return _copy_offers(data)

    path = _offers_path()
    key = os.path.normcase(str(path))
    try:
        st = path.stat()
    except OSError:
        if _OFFER_CACHE is not None and _OFFER_CACHE[0] == key:
            _OFFER_CACHE = None
        return {}
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    if (
        _OFFER_CACHE is not None
        and _OFFER_CACHE[0] == key
        and _OFFER_CACHE[1] == stamp[0]
        and _OFFER_CACHE[2] == stamp[1]
    ):
        return _copy_offers(_OFFER_CACHE[3])
    if st.st_size > _OFFER_MAX:
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_OFFER_MAX)
            more = handle.read(1)
        if more:
            return {}
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        data = {}
    stored = _copy_offers(data)
    _OFFER_CACHE = (key, stamp[0], stamp[1], stored)
    return _copy_offers(stored)


def _offers_replace_ok(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return True
    if size == 0:
        return True
    if size > _OFFER_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_OFFER_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, dict)


def _write_offers(data: dict[str, Any]) -> bool:
    """Write the offer map. Oversized or unreadable bytes stay on disk."""
    global _OFFER_CACHE
    # Wave87: JSON-off skips schedule_offers.json; SQLite is durable.
    if _offers_json_off_active():
        _OFFER_CACHE = (
            _SQLITE_OFFER_KEY,
            len(data),
            0,
            _copy_offers(data),
        )
        _mirror_offers_to_sqlite(data)
        return True
    path = _offers_path()
    if not _offers_replace_ok(path):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    _mirror_offers_to_sqlite(data)
    try:
        st = path.stat()
    except OSError:
        _OFFER_CACHE = None
        return True
    _OFFER_CACHE = (
        os.path.normcase(str(path)),
        int(st.st_mtime_ns),
        int(st.st_size),
        _copy_offers(data),
    )
    return True


def _offer_fresh(row: dict[str, Any]) -> bool:
    when = _parse_stamp(str(row.get("offered_at") or ""))
    if when is None:
        return False
    return datetime.now(timezone.utc) - when.astimezone(timezone.utc) <= timedelta(hours=_OFFER_HOURS)


def looks_like_standing_check(message: str) -> bool:
    """True when the ask is a status the user is likely to want again."""
    text = re.sub(r"\s+", " ", (message or "").strip())
    if not text or text.startswith("/") or len(text) > 240:
        return False
    if _ONE_SHOT.search(text) and not _STRONG_WATCH.search(text):
        return False
    return bool(_STRONG_WATCH.search(text) or _WATCH.search(text))


def _acceptance_cadence(message: str) -> Optional[str]:
    """Cadence after a yes. '' means the default. None means this is not a yes."""
    text = re.sub(r"\s+", " ", (message or "").strip())
    match = _YES.match(text)
    if not match:
        return None
    rest = (match.group(1) or "").strip(" .,!")
    rest = re.sub(r"^(?:please|do it)$", "", rest, flags=re.I).strip(" .,!")
    if not rest:
        return ""
    if _CADENCE.match(rest):
        return rest
    return None


def _only_cadence(message: str) -> bool:
    """A clock phrase with no task of its own, so it can apply to the open offer."""
    spec = parse_user_schedule(message)
    return bool(spec) and spec.get("task") == _DEFAULT_TASK


def _phrase_for(cadence: str, task: str) -> str:
    chosen = (cadence or _DEFAULT_CADENCE).strip()
    if re.match(r"^(?:at|tomorrow)\b", chosen, re.I):
        return f"{task} {chosen}"
    return f"{chosen} {task}"


def _turn_context(state: dict[str, Any]) -> dict[str, Any]:
    tools = state.get("custom_agent_tools")
    return {
        "chat_id": str(state.get("chat_id") or ""),
        "coding_mode": bool(state.get("coding_mode")),
        "custom_agent_id": str(state.get("custom_agent_id") or ""),
        "custom_agent_tools": list(tools) if isinstance(tools, list) else None,
        "google_session_id": str(state.get("google_session_id") or ""),
    }


def remember_offer(message: str, **ctx: Any) -> None:
    from agents.lifecycles.schedule import OfferPhase, set_offer_phase

    chat_id = str(ctx.get("chat_id") or "")
    if not chat_id:
        return
    row = {
        "chat_id": chat_id,
        "task": _task(message),
        "coding_mode": bool(ctx.get("coding_mode")),
        "custom_agent_id": str(ctx.get("custom_agent_id") or "")[:80],
        "custom_agent_tools": list(ctx["custom_agent_tools"]) if isinstance(ctx.get("custom_agent_tools"), list) else None,
        "google_session_id": str(ctx.get("google_session_id") or "")[:120],
        "offered_at": datetime.now(timezone.utc).isoformat(),
        "phase": set_offer_phase(OfferPhase.NONE, OfferPhase.OFFERED).value,
    }
    with _LOCK:
        data = _read_offers()
        data[chat_id] = row
        _write_offers(data)


def clear_offer(chat_id: str, *, outcome: str = "declined") -> None:
    """Drop the standing-check offer. ``outcome`` is accepted|declined|expired."""
    from agents.lifecycles.schedule import OfferPhase, parse_offer_phase, set_offer_phase

    if not chat_id:
        return
    with _LOCK:
        data = _read_offers()
        row = data.get(chat_id)
        if not isinstance(row, dict):
            return
        # Transition is recorded for callers/tests; the row is then removed.
        set_offer_phase(
            parse_offer_phase(row.get("phase"), default=OfferPhase.OFFERED),
            outcome,
            strict=False,
        )
        data.pop(chat_id, None)
        _write_offers(data)


def get_offer(chat_id: str) -> Optional[dict[str, Any]]:
    if not chat_id:
        return None
    with _LOCK:
        data = _read_offers()
        row = data.get(chat_id)
        if not isinstance(row, dict):
            return None
        if not _offer_fresh(row):
            data.pop(chat_id, None)
            _write_offers(data)
            return None
        return dict(row)


def _already_scheduled(chat_id: str, task: str) -> bool:
    return any(row.get("chat_id") == chat_id and row.get("task") == task for row in list_schedules(chat_id))


def attach_schedule_offer(message: str, reply: str, **ctx: Any) -> str:
    """Append the schedule question and remember the task for a later yes."""
    text = (message or "").strip()
    body = reply or ""
    chat_id = str(ctx.get("chat_id") or "")
    if not text or not chat_id or text.startswith("/"):
        return body
    if "would you like me to schedule it" in body.lower():
        return body
    try:
        if parse_user_schedule(text) or _acceptance_cadence(text) is not None or _NO.match(text):
            return body
        if not looks_like_standing_check(text):
            return body
        task = _task(text)
        if _already_scheduled(chat_id, task):
            return body
        remember_offer(text, **ctx)
    except Exception:
        _LOG.warning("schedule offer failed", exc_info=True)
        return body
    return body.rstrip() + _SUGGESTION


def _accept_offer(message: str, offer: dict[str, Any]) -> Optional[dict[str, Any]]:
    cadence = _acceptance_cadence(message)
    if cadence is None and _only_cadence(message):
        cadence = re.sub(r"\s+", " ", message.strip())
    if cadence is None:
        return None
    saved = defer_message(
        _phrase_for(cadence, str(offer.get("task") or _DEFAULT_TASK)),
        chat_id=str(offer.get("chat_id") or ""),
        coding_mode=bool(offer.get("coding_mode")),
        custom_agent_id=str(offer.get("custom_agent_id") or ""),
        custom_agent_tools=offer.get("custom_agent_tools") if isinstance(offer.get("custom_agent_tools"), list) else None,
        google_session_id=str(offer.get("google_session_id") or ""),
    )
    if saved:
        clear_offer(str(offer.get("chat_id") or ""), outcome="accepted")
        return saved
    return {
        "id": None,
        "reply": "Say **yes**, or a time such as “every morning” or “every 2 hours”.",
        "task": offer.get("task") or "",
        "declined": False,
    }


def schedule_from_turn(state: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Defer this turn, or accept a yes to the last schedule offer.

    A fired row, a resume, and attachments stay live. Another real request
    drops the offer so a later yes cannot schedule a stale task.
    """
    if state.get("orchestrator_fire"):
        return None
    if str(state.get("resume_task_id") or "").strip():
        return None
    if state.get("attachment_paths"):
        return None
    message = str(state.get("message") or "")
    ctx = _turn_context(state)
    chat_id = ctx["chat_id"]
    try:
        offer = get_offer(chat_id)
        if offer and _NO.match(re.sub(r"\s+", " ", message.strip())):
            clear_offer(chat_id, outcome="declined")
            return {
                "id": None,
                "reply": "Okay. I won’t schedule that.",
                "task": offer.get("task") or "",
                "declined": True,
            }
        if offer:
            accepted = _accept_offer(message, offer)
            if accepted:
                return accepted
        saved = defer_message(message, **ctx)
        if saved:
            clear_offer(chat_id, outcome="accepted")
            return saved
        if offer:
            clear_offer(chat_id, outcome="declined")
        return None
    except Exception:
        _LOG.warning("orchestrator defer failed", exc_info=True)
        return None


def list_schedules(chat_id: str = "") -> list[dict[str, Any]]:
    items = [row for row in _load() if row.get("enabled", True)]
    if chat_id:
        items = [row for row in items if row.get("chat_id") == chat_id]
    return items


def stop_schedules(chat_id: str, schedule_id: str = "") -> int:
    with _LOCK:
        items = _load()
        before = len([row for row in items if row.get("enabled", True)])
        kept: list[dict[str, Any]] = []
        for row in items:
            same_chat = not chat_id or row.get("chat_id") == chat_id
            if schedule_id:
                if row.get("id") == schedule_id and same_chat:
                    row["enabled"] = False
                    row["next_run_at"] = ""
            elif same_chat and chat_id:
                row["enabled"] = False
                row["next_run_at"] = ""
            kept.append(row)
        if not _save(kept):
            return 0
        after = len([row for row in kept if row.get("enabled", True)])
        return before - after


def schedules_markdown(chat_id: str = "") -> str:
    items = list_schedules(chat_id)
    if not items:
        return (
            "No scheduled runs. Say “in 30 minutes, check the build” "
            "or use `/schedule in 30m check the build`. `/schedule stop` cancels this chat."
        )
    lines = ["# Scheduled", ""]
    for row in items:
        lines.append(
            f"- `{row.get('id')}` {row.get('kind')} — {str(row.get('task') or '')[:160]} "
            f"(next {row.get('when_label') or row.get('next_run_at') or '?'}, fires={row.get('fires') or 0})"
        )
    lines.extend(["", "`/schedule stop` cancels schedules for this chat."])
    return "\n".join(lines)


def _parse_stamp(raw: str) -> Optional[datetime]:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when


def _next_from_record(row: dict[str, Any], *, after: datetime) -> datetime:
    kind = str(row.get("kind") or "once")
    if kind == "interval":
        sec = int(row.get("interval_sec") or _MIN_INTERVAL_SEC)
        return after + timedelta(seconds=max(_MIN_INTERVAL_SEC, sec))
    hour, minute = 8, 0
    try:
        hour_s, minute_s = str(row.get("time") or "08:00").split(":", 1)
        hour, minute = int(hour_s), int(minute_s)
    except (TypeError, ValueError):
        hour, minute = 8, 0
    allowed = {int(d) for d in (row.get("weekdays") or []) if isinstance(d, int) or str(d).isdigit()}
    if not allowed:
        allowed = set(range(7))
    nxt = after.astimezone().replace(hour=hour, minute=minute, second=0, microsecond=0)
    if nxt <= after.astimezone():
        nxt += timedelta(days=1)
    return _roll_weekdays(nxt, allowed)


def _advance(schedule_id: str, status: str, error: str) -> None:
    from agents.lifecycles.schedule import set_fire_status

    with _LOCK:
        items = _load()
        for row in items:
            if row.get("id") != schedule_id:
                continue
            row["fires"] = int(row.get("fires") or 0) + 1
            row["last_status"] = set_fire_status(row.get("last_status") or "ok", status).value
            row["last_error"] = (error or "")[:240]
            row["last_run_at"] = datetime.now(timezone.utc).isoformat()
            if not row.get("enabled", True) or str(row.get("kind") or "once") == "once":
                row["enabled"] = False
                row["next_run_at"] = ""
                break
            nxt = _next_from_record(row, after=datetime.now(timezone.utc))
            held, quiet = _apply_quiet(nxt)
            row["next_run_at"] = held.astimezone(timezone.utc).isoformat()
            row["when_label"] = _label(held)
            row["held_for_quiet_hours"] = quiet
            break
        _save(items)


async def run_due(*, limit: int = 2) -> int:
    """Run due orchestrator schedules through the router. Quiet hours wait out the window."""
    now = datetime.now(timezone.utc)
    due: list[dict[str, Any]] = []
    with _LOCK:
        items = _load()
        changed = False
        for row in items:
            if not row.get("enabled", True):
                continue
            when = _parse_stamp(str(row.get("next_run_at") or ""))
            if when is None or when > now:
                continue
            local = now.astimezone()
            try:
                from config import in_quiet_hours

                if in_quiet_hours(local):
                    from custom_agents.schedule import quiet_hours_end

                    end = quiet_hours_end(local)
                    if end is not None:
                        row["next_run_at"] = end.astimezone(timezone.utc).isoformat()
                        row["when_label"] = _label(end)
                        from agents.lifecycles.schedule import ScheduleFireStatus, set_fire_status

                        row["last_status"] = set_fire_status(
                            row.get("last_status") or ScheduleFireStatus.OK,
                            ScheduleFireStatus.QUIET_HOURS,
                        ).value
                        row["held_for_quiet_hours"] = True
                        changed = True
                    continue
            except Exception:
                _LOG.warning("quiet-hours check failed", exc_info=True)
                continue
            # F26: apply trigger misfire before admitting the wake.
            try:
                from triggers.schedule_bridge import resolve_schedule_misfire

                interval_sec = None
                if str(row.get("kind") or "") == "interval":
                    try:
                        interval_sec = int(row.get("interval_sec") or _MIN_INTERVAL_SEC)
                    except (TypeError, ValueError):
                        interval_sec = _MIN_INTERVAL_SEC
                decision = resolve_schedule_misfire(
                    "orchestrator_schedule",
                    due_at=when,
                    now=now,
                    interval_sec=interval_sec,
                    misfire_policy=str(row.get("misfire_policy") or "") or None,
                )
                row["last_misfire"] = decision.as_dict()
                if decision.fire_count <= 0:
                    from agents.lifecycles.schedule import ScheduleFireStatus, set_fire_status

                    row["last_status"] = set_fire_status(
                        row.get("last_status") or ScheduleFireStatus.OK,
                        ScheduleFireStatus.SKIPPED,
                    ).value
                    row["last_error"] = "misfire_skip"
                    nxt = _next_from_record(row, after=now)
                    held, quiet = _apply_quiet(nxt)
                    row["next_run_at"] = held.astimezone(timezone.utc).isoformat()
                    row["when_label"] = _label(held)
                    row["held_for_quiet_hours"] = quiet
                    changed = True
                    continue
            except Exception:
                _LOG.warning("misfire policy failed", exc_info=True)
            due.append(dict(row))
        if changed:
            _save(items)
    fired = 0
    for row in due[: max(1, limit)]:
        await _fire_one(row)
        fired += 1
    return fired


async def _fire_one(row: dict[str, Any]) -> None:
    from agents.admission import enroll_internal_transport, finish_enrolled_turn
    from agents.graph_checkpoint import get_product_router_graph
    from config import get_llm_api_key, get_llm_provider
    from memory.chat_log import append_chat_log

    chat_id = str(row.get("chat_id") or "")
    task = str(row.get("task") or _DEFAULT_TASK)
    fire_id = str(row.get("id") or "") or "orch"
    state: dict[str, Any] = {
        "message": task,
        "chat_id": chat_id,
        "api_key": get_llm_api_key() or "",
        "provider": get_llm_provider(),
        "coding_mode": bool(row.get("coding_mode")),
        "coding_project_context": "",
        "orchestrator_fire": True,
        "google_session_id": row.get("google_session_id") or None,
    }
    agent = {}
    agent_id = str(row.get("custom_agent_id") or "").strip()
    if agent_id:
        try:
            from custom_agents.context import apply_unattended_tool_ceiling, build_agent_system_prompt
            from custom_agents.store import get_agent

            agent = get_agent(agent_id) or {}
            if agent and not agent.get("scope_ready", True):
                return
            tools = row.get("custom_agent_tools")
            if not isinstance(tools, list):
                tools = list(agent.get("tools") or [])
            tools = apply_unattended_tool_ceiling(tools)
            state["custom_agent_id"] = agent_id
            state["custom_agent_tools"] = list(tools)
            if agent:
                scheduled_agent = dict(agent)
                scheduled_agent["tools"] = list(tools)
                state["custom_agent_system"] = build_agent_system_prompt(scheduled_agent, task)
        except Exception:
            _LOG.warning("scheduled custom-agent context failed", exc_info=True)
    from agents.execution_policy import unattended_scope
    from agents.lifecycles.schedule import ScheduleFireStatus

    # Stable run id keeps reconnect / duplicate fire commits idempotent (F09).
    stable_run_id = f"orch-fire:{fire_id}:{row.get('next_run_at') or ''}"
    enrolled = enroll_internal_transport(
        transport="schedule_wake",
        message=task,
        chat_id=chat_id,
        task_id=fire_id,
        run_id=stable_run_id,
        custom_profile=agent or None,
    )
    state = enrolled.apply_to_state(state)
    status = ScheduleFireStatus.OK
    error = ""
    reply = ""
    try:
        graph = get_product_router_graph()
        # Plain schedules and custom-agent clocks share the unattended ceiling (F06).
        from agents.graph_checkpoint import ainvoke_with_config

        with unattended_scope(True):
            result = await ainvoke_with_config(graph, state)
        reply = ((result or {}).get("reply") or "").strip() or "No response."
    except Exception as exc:
        status = ScheduleFireStatus.ERROR
        error = str(exc)
        reply = f"Scheduled run failed: {error}"
    finally:
        finish_enrolled_turn(
            enrolled,
            status="complete" if status == ScheduleFireStatus.OK else "error",
        )
    if chat_id:
        try:
            from memory.chat_log import commit_turn_pair

            commit_turn_pair(
                chat_id,
                user_content=f"(scheduled) {task}",
                assistant_content=reply,
                run_id=enrolled.run_id
                or f"orch-fire:{fire_id}:{row.get('next_run_at') or ''}",
            )
        except Exception:
            try:
                append_chat_log("user", f"(scheduled) {task}", chat_id=chat_id)
                append_chat_log("assistant", reply, chat_id=chat_id)
            except Exception:
                _LOG.warning("scheduled chat append failed", exc_info=True)
    try:
        _advance(str(row.get("id") or ""), status.value, error)
    except Exception:
        _LOG.warning("scheduled advance failed", exc_info=True)
