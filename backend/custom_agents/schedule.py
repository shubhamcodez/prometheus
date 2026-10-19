"""Schedule math for agent routines (daily / weekly / once / interval) with IANA time zones."""
from __future__ import annotations

from datetime import datetime, timedelta, time as dtime
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def local_tzinfo():
    return datetime.now().astimezone().tzinfo


def parse_tz(name: Optional[str]):
    raw = (name or "").strip()
    if not raw or raw.lower() == "local":
        return local_tzinfo()
    try:
        return ZoneInfo(raw)
    except (ZoneInfoNotFoundError, Exception):
        return local_tzinfo()


def _parse_hhmm(value: str) -> tuple[int, int]:
    s = (value or "08:00").strip()
    try:
        hh, mm = s.split(":", 1)
        h = max(0, min(23, int(hh)))
        m = max(0, min(59, int(mm)))
        return h, m
    except (TypeError, ValueError):
        return 8, 0


def normalize_schedule(raw: Optional[dict[str, Any]]) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    kind = str(src.get("kind") or "daily").strip().lower()
    if kind not in ("daily", "weekly", "once", "interval"):
        kind = "daily"
    weekdays = src.get("weekdays")
    days: list[int] = []
    if isinstance(weekdays, list):
        for d in weekdays:
            try:
                n = int(d)
            except (TypeError, ValueError):
                continue
            if 0 <= n <= 6 and n not in days:
                days.append(n)
    if kind == "weekly" and not days:
        days = [0]
    if kind == "daily" and not days:
        days = list(range(7))
    interval = src.get("interval_minutes")
    try:
        interval_n = max(5, min(24 * 60, int(interval)))
    except (TypeError, ValueError):
        interval_n = 60
    at = str(src.get("at") or "").strip()
    return {
        "kind": kind,
        "time": f"{_parse_hhmm(str(src.get('time') or '08:00'))[0]:02d}:{_parse_hhmm(str(src.get('time') or '08:00'))[1]:02d}",
        "timezone": str(src.get("timezone") or "local")[:80],
        "weekdays": days,
        "at": at[:40],
        "interval_minutes": interval_n,
    }


def compute_next_run(schedule: dict[str, Any], *, after: Optional[datetime] = None) -> Optional[str]:
    sch = normalize_schedule(schedule)
    tz = parse_tz(sch.get("timezone"))
    now = (after or datetime.now(tz)).astimezone(tz)
    kind = sch["kind"]

    if kind == "once":
        raw = sch.get("at") or ""
        try:
            when = datetime.fromisoformat(raw)
            if when.tzinfo is None:
                when = when.replace(tzinfo=tz)
            else:
                when = when.astimezone(tz)
        except ValueError:
            return None
        if when > now:
            return when.astimezone(tz).isoformat()
        return None

    if kind == "interval":
        nxt = now + timedelta(minutes=int(sch["interval_minutes"]))
        return nxt.isoformat()

    hh, mm = _parse_hhmm(sch["time"])
    days = sch.get("weekdays") or list(range(7))
    start = now.replace(second=0, microsecond=0)
    for i in range(0, 15):
        day = start.date() + timedelta(days=i)
        if day.weekday() not in days:
            continue
        candidate = datetime.combine(day, dtime(hour=hh, minute=mm), tzinfo=tz)
        if candidate > now:
            return candidate.isoformat()
    return None


def _parse_hhmm_safe(value: str) -> tuple[int, int]:
    return _parse_hhmm(value)


def in_quiet_hours(now: Optional[datetime] = None, tz_name: Optional[str] = None) -> bool:
    try:
        from config import get_quiet_hours
    except Exception:
        return False
    qh = get_quiet_hours()
    if not qh.get("enabled"):
        return False
    tz = parse_tz(tz_name or qh.get("timezone"))
    current = (now or datetime.now(tz)).astimezone(tz)
    sh, sm = _parse_hhmm_safe(str(qh.get("start") or "23:00"))
    eh, em = _parse_hhmm_safe(str(qh.get("end") or "08:00"))
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    cur_m = current.hour * 60 + current.minute
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


def quiet_hours_end(now: Optional[datetime] = None, tz_name: Optional[str] = None) -> Optional[datetime]:
    try:
        from config import get_quiet_hours
    except Exception:
        return None
    qh = get_quiet_hours()
    tz = parse_tz(tz_name or qh.get("timezone"))
    current = (now or datetime.now(tz)).astimezone(tz)
    eh, em = _parse_hhmm_safe(str(qh.get("end") or "08:00"))
    end = current.replace(hour=eh, minute=em, second=0, microsecond=0)
    if end <= current:
        end = end + timedelta(days=1)
    return end


def is_due(routine: dict[str, Any], *, now: Optional[datetime] = None) -> bool:
    if not routine.get("enabled"):
        return False
    nxt = routine.get("next_run_at")
    if not nxt:
        return False
    tz = parse_tz((routine.get("schedule") or {}).get("timezone"))
    current = (now or datetime.now(tz)).astimezone(tz)
    try:
        when = datetime.fromisoformat(str(nxt))
        if when.tzinfo is None:
            when = when.replace(tzinfo=tz)
    except ValueError:
        return False
    if when > current:
        return False
    respect = routine.get("respect_quiet_hours")
    if respect is None:
        respect = True
    if respect and in_quiet_hours(current, (routine.get("schedule") or {}).get("timezone")):
        return False
    return True
