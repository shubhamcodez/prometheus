"""Apply a batch of ref actions. A stale version fails closed. Payment words are refused."""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from .snapshot import PageSnapshot

_HIGH_IMPACT = re.compile(
    r"\b(pay|purchase|buy|delete|transfer|unsubscribe|send money)\b",
    re.I,
)


def browser_key(key: str) -> str:
    """Playwright key names. Arrow Down and page down are accepted."""
    raw = (key or "").strip()
    compact = raw.lower().replace("_", "").replace(" ", "")
    aliases = {
        "enter": "Enter",
        "return": "Enter",
        "esc": "Escape",
        "escape": "Escape",
        "tab": "Tab",
        "down": "ArrowDown",
        "arrowdown": "ArrowDown",
        "up": "ArrowUp",
        "arrowup": "ArrowUp",
        "left": "ArrowLeft",
        "arrowleft": "ArrowLeft",
        "right": "ArrowRight",
        "arrowright": "ArrowRight",
        "pagedown": "PageDown",
        "pgdn": "PageDown",
        "pageup": "PageUp",
        "pgup": "PageUp",
        "control": "Control",
        "ctrl": "Control",
        "alt": "Alt",
        "shift": "Shift",
        "meta": "Meta",
        "cmd": "Meta",
        "command": "Meta",
    }
    return aliases.get(compact, raw or "Enter")


def browser_chord(keys: list) -> str:
    """A Playwright chord. Control and Arrow Down become Control+ArrowDown."""
    names = [browser_key(str(key)) for key in keys if str(key).strip()]
    return "+".join(names)


def _pointer_block(snap: PageSnapshot, ref: int, allow_high_impact: bool) -> str | None:
    blocked = _control_block(snap, ref)
    if blocked:
        return blocked
    el = snap.element(ref)
    if el is not None and is_high_impact(el.name) and not allow_high_impact:
        return f"blocked high-impact control: {el.name}"
    return None


def _control_block(snap: PageSnapshot, ref: int) -> str | None:
    el = snap.element(ref)
    if el is None:
        return f"unknown ref {ref}"
    if el.disabled:
        return f"disabled control: {el.name}"
    return None


_EXT_MIME = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".csv": "text/csv",
}


def file_allowed(path: str, context: str) -> bool:
    """True when the field lists no types, or this file matches one of them."""
    listed = ""
    for part in (context or "").split():
        if part.startswith("accept:"):
            listed = part[len("accept:") :]
            break
    if not listed:
        return True
    suffix = Path(path).suffix.lower()
    mime = _EXT_MIME.get(suffix, "")
    for token in listed.split(","):
        token = token.strip().lower()
        if token in {"*/*", "*"}:
            return True
        if token.startswith(".") and suffix == token:
            return True
        if token.endswith("/*") and mime.startswith(token[:-1]):
            return True
        if mime and token == mime:
            return True
    return False


_MONTHS = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


def _real_day(year: int, month: int, day: int) -> str:
    from datetime import date

    try:
        return date(year, month, day).isoformat()
    except (TypeError, ValueError):
        return ""


def _day(text: str) -> str:
    raw = " ".join((text or "").replace(",", " ").split())
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", raw)
    if match:
        return _real_day(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw)
    if match:
        return _real_day(int(match.group(3)), int(match.group(1)), int(match.group(2)))
    low = raw.lower()
    match = re.fullmatch(r"([a-z]+)\s+(\d{1,2})\s+(\d{4})", low)
    if match and match.group(1) in _MONTHS:
        return _real_day(int(match.group(3)), _MONTHS[match.group(1)], int(match.group(2)))
    match = re.fullmatch(r"(\d{1,2})\s+([a-z]+)\s+(\d{4})", low)
    if match and match.group(2) in _MONTHS:
        return _real_day(int(match.group(3)), _MONTHS[match.group(2)], int(match.group(1)))
    return ""


def _clock(text: str) -> str:
    raw = (text or "").strip().lower().replace(".", "")
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*(am|pm)?", raw)
    if not match:
        return ""
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    mark = match.group(3) or ""
    if mark:
        if hour < 1 or hour > 12 or minute > 59:
            return ""
        if mark == "pm" and hour != 12:
            hour += 12
        if mark == "am" and hour == 12:
            hour = 0
    elif hour > 23 or minute > 59:
        return ""
    return f"{hour:02d}:{minute:02d}"


def date_field_value(text: str, kind: str) -> str:
    """The value a date, time, or datetime-local field can store."""
    raw = " ".join((text or "").replace(",", " ").split())
    kind = (kind or "").strip().lower()
    if kind == "time":
        return _clock(raw)
    if kind == "date":
        return _day(raw)
    if kind != "datetime-local":
        return ""
    source = (text or "").strip()
    if "T" in source:
        day_part, _, time_part = source.partition("T")
        day = _day(day_part)
        clock = _clock(time_part)
        return f"{day}T{clock}" if day and clock else ""
    match = re.search(r"(\d{1,2}(?::\d{2}){1,2}\s*(?:am|pm)?|\d{1,2}\s*(?:am|pm))$", raw, re.I)
    if not match:
        return ""
    day = _day(raw[: match.start()])
    clock = _clock(match.group(1))
    return f"{day}T{clock}" if day and clock else ""


def is_high_impact(name: str) -> bool:
    return bool(_HIGH_IMPACT.search(name or ""))


def _activates_control(key: str) -> bool:
    """Enter and Space activate the focused control. Other keys only edit or move.

    ``browser_key`` turns a blank key, a newline, and a space character into
    Enter. Those have to count here, or a press skips the payment check and
    the session still submits the form.
    """
    pieces = (key or "").split("+") or [""]
    for part in pieces:
        name = browser_key(part).lower().replace(" ", "")
        if name in {"enter", "space", "numpadenter"}:
            return True
    return False


def _text_submits(text: str) -> bool:
    """A newline in typed text is an Enter key. Playwright's keyboard.type sends it."""
    return "\n" in (text or "") or "\r" in (text or "")


def _key_block(snap: PageSnapshot, ref: int | None, key: str, allow_high_impact: bool) -> str | None:
    """A key that would activate Pay, Buy, or Delete is the same refusal as a click.

    Enter in a text field submits the form, so the refusal is the page, not
    only the element named on the key.
    """
    if allow_high_impact or not _activates_control(key):
        return None
    if ref is not None:
        el = snap.element(ref)
        if el is not None and is_high_impact(el.name):
            return f"blocked high-impact control: {el.name}"
    name = _high_impact_name(snap)
    if name:
        return f"blocked high-impact control: {name}"
    return None


def _click_modifiers(value) -> list[str]:
    """Playwright modifier names. ctrl and shift are accepted."""
    aliases = {
        "ctrl": "Control",
        "control": "Control",
        "shift": "Shift",
        "alt": "Alt",
        "meta": "Meta",
        "cmd": "Meta",
        "command": "Meta",
    }
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list):
        return []
    names: list[str] = []
    for item in items:
        name = aliases.get(str(item).strip().lower().replace(" ", ""))
        if name and name not in names:
            names.append(name)
    return names


def _usable_point(x: float, y: float) -> str | None:
    if not math.isfinite(x) or not math.isfinite(y):
        return "That point is not a coordinate"
    if x < 0 or y < 0:
        return "That point is off the page"
    return None


def _on_region(region, x: float, y: float) -> bool:
    return region.x <= x <= region.x + region.w and region.y <= y <= region.y + region.h


def _point_on_region(snap, x: float, y: float) -> str | None:
    """A coordinate click lands on a listed drawing, or on a page with no controls."""
    regions = list(getattr(snap, "regions", None) or [])
    if not regions:
        if getattr(snap, "elements", None):
            return "That point is not on an unlabeled drawing"
        return None
    for region in regions:
        if _on_region(region, x, y):
            return None
    return "That point is not on an unlabeled drawing"


def _high_impact_name(snap) -> str:
    """A coordinate click cannot see which control is under the pointer.

    When the page lists a pay, buy, or delete control, the click is refused
    instead of landing on whatever overlaps the drawing.
    """
    for el in getattr(snap, "elements", None) or []:
        if is_high_impact(getattr(el, "name", "")):
            return str(el.name)
    for region in getattr(snap, "regions", None) or []:
        if is_high_impact(getattr(region, "name", "")):
            return str(region.name)
    return ""


def _drag_on_region(snap, x1: float, y1: float, x2: float, y2: float) -> str | None:
    """A pan stays on one drawing, or on a page with no controls."""
    regions = list(getattr(snap, "regions", None) or [])
    if not regions:
        if getattr(snap, "elements", None):
            return "That drag does not stay on one unlabeled drawing"
        return None
    for region in regions:
        if _on_region(region, x1, y1) and _on_region(region, x2, y2):
            return None
    return "That drag does not stay on one unlabeled drawing"


def _ref(action: dict[str, Any]) -> int | None:
    try:
        return int(action.get("ref"))
    except (TypeError, ValueError):
        return None


def _version_of(action: dict[str, Any], current: int) -> int:
    raw = action.get("version")
    if raw is None or raw == "":
        return current
    try:
        return int(raw)
    except (TypeError, ValueError):
        return -1


def _harness_fixture_url(url: str) -> bool:
    """True for the Wave27 E2E fixture origin (never ``file:``)."""
    try:
        from agents.browser_use.playwright_session import is_browser_fixture_url

        return bool(is_browser_fixture_url(url))
    except Exception:
        return False


def _click_url_allowed(href: str, page_url: str) -> bool:
    """A click may follow a public link. A private or script link is refused."""
    text = (href or "").strip()
    if not text or text.startswith("#"):
        return True
    low = text.lower()
    if low.startswith(("javascript:", "data:", "file:")):
        return False
    if low.startswith("//"):
        text = "https:" + text
        low = text.lower()
    page = (page_url or "").lower()
    if low.startswith("http://") or low.startswith("https://"):
        # Harness fixture origin: allow same-origin clicks only (open_fixture pages).
        if _harness_fixture_url(text):
            return _harness_fixture_url(page_url)
        from tools.web_research import host_resolves_public, public_web_url

        if public_web_url(text):
            return host_resolves_public(text)
        return popup_allowed(page, text)
    return True


def popup_target(opener: str, target: str) -> str | None:
    """The address a popup may keep. A password in the address is removed."""
    from urllib.parse import urlparse

    from tools.web_research import _without_userinfo

    raw = (target or "").strip()
    clean = _without_userinfo(raw)
    if urlparse(raw).username or urlparse(raw).password:
        if not clean or not popup_allowed(opener, clean):
            return None
        return clean
    if raw and not popup_allowed(opener, raw):
        return None
    return raw


def popup_allowed(opener: str, target: str) -> bool:
    """A popup may open a public page, or another page on the same host."""
    text = (target or "").strip()
    low = text.lower()
    if not text or low.startswith(("javascript:", "data:", "file:")):
        return False
    if low.startswith("http://") or low.startswith("https://"):
        if _harness_fixture_url(text):
            return _harness_fixture_url(opener)
        from urllib.parse import urlparse

        from tools.web_research import host_resolves_public, public_web_url

        if public_web_url(text):
            return host_resolves_public(text)
        opener_host = urlparse(opener).netloc
        return bool(opener_host) and opener_host == urlparse(text).netloc
    return True


def _web_url(url: str) -> str | None:
    """Public http(s) only. file, data, javascript, and private addresses are refused.

    A user name or password in the address is removed before the page is opened.
    """
    from tools.web_research import _without_userinfo, host_resolves_public

    text = _without_userinfo((url or "").strip())
    low = text.lower()
    if not (low.startswith("https://") or low.startswith("http://")):
        return None
    if not host_resolves_public(text):
        return None
    return text


def _audit_block(session, message: str) -> str:
    """Record a pay, buy, or delete refusal on the session that owns this page."""
    box = getattr(session, "sandbox", None)
    if box is not None and str(message).startswith("blocked high-impact"):
        box.note("high_impact", message)
    return message


def _session_navigation(session, url: str) -> str | None:
    """The address this session may open. A sandbox audits the refusal."""
    box = getattr(session, "sandbox", None)
    inspect = getattr(box, "inspect", None)
    if inspect is not None:
        return inspect(url)
    # Harness fixture origin (F24): never file:; only when open_fixture armed the session.
    allow_fixture = getattr(session, "fixture_navigation_url", None)
    if callable(allow_fixture):
        hit = allow_fixture(url)
        if hit:
            return hit
    return _web_url(url)


def navigation_url(url: str) -> str | None:
    """Public http(s) only. ``file:`` and other forbidden schemes are refused (F24 / NET-13)."""
    text = (url or "").strip()
    low = text.lower()
    if low.startswith("file:"):
        return None
    return _web_url(text)


def _prepare_prompt(session, action: dict[str, Any]) -> None:
    """Arm the reply for a prompt this action may open."""
    arm = getattr(session, "arm_prompt", None)
    if arm is None:
        return
    if "prompt" in action:
        arm(str(action.get("prompt") or "")[:200])
    else:
        arm(None)


def _with_prompt_note(session, message: str) -> str:
    take = getattr(session, "take_prompt_note", None)
    if take is None:
        return message
    note = str(take() or "")
    if note and note not in message:
        return f"{message}. {note}"
    return message


def apply_actions(
    session,
    actions: list[dict[str, Any]],
    *,
    allow_high_impact: bool = False,
) -> list[str]:
    """Run actions until the page version changes or one of them is refused.

    Filling several fields is one batch. A click that navigates ends the batch
    so the next decision sees the new page.
    """
    results: list[str] = []
    if not actions:
        return results
    snap: PageSnapshot = session.snapshot()
    start = snap.version
    for action in actions:
        act = str(action.get("action") or "").strip().lower()
        if act in ("", "done"):
            results.append("done")
            break
        if act == "note":
            results.append(str(action.get("text") or "")[:500])
            continue
        if _version_of(action, start) != start:
            results.append(
                f"stale ref: action is for version {action.get('version')}, page is version {start}"
            )
            break
        if act == "goto":
            target = _session_navigation(session, str(action.get("url") or ""))
            if target is None:
                results.append("Refusing that URL")
                break
            results.append(str(session.goto(target)))
        elif act == "click":
            ref = _ref(action)
            el = snap.element(ref) if ref is not None else None
            if el is None:
                results.append(f"unknown ref {action.get('ref')}")
                break
            if is_high_impact(el.name) and not allow_high_impact:
                results.append(_audit_block(session, f"blocked high-impact control: {el.name}"))
                break
            if el.disabled:
                results.append(f"disabled control: {el.name}")
                break
            if el.role == "file":
                results.append(f"That control is a file field. Use upload on {el.name}")
                break
            if not _click_url_allowed(getattr(el, "href", ""), snap.url):
                results.append("Refusing that URL")
                break
            href = str(getattr(el, "href", "") or "")
            from urllib.parse import urlparse

            if urlparse(href).username or urlparse(href).password:
                clean = _session_navigation(session, href)
                if clean is None or not hasattr(session, "goto"):
                    results.append("Refusing that URL")
                    break
                results.append(str(session.goto(clean)))
                break
            mods = _click_modifiers(action.get("modifiers"))
            _prepare_prompt(session, action)
            if mods:
                clicked = str(session.click(int(el.ref), mods))
            else:
                clicked = str(session.click(int(el.ref)))
            results.append(_with_prompt_note(session, clicked))
            if results[-1].startswith("That click is covered"):
                break
        elif act == "type":
            ref = _ref(action)
            el = snap.element(ref) if ref is not None else None
            if el is None:
                results.append(f"unknown ref {action.get('ref')}")
                break
            if el.disabled:
                results.append(f"disabled control: {el.name}")
                break
            if is_high_impact(el.name) and not allow_high_impact:
                results.append(_audit_block(session, f"blocked high-impact control: {el.name}"))
                break
            raw_text = str(action.get("text") or "")
            text = raw_text.strip()
            if not text:
                results.append("type requires text")
                break
            if not allow_high_impact and _text_submits(raw_text):
                blocked_name = _high_impact_name(snap)
                if blocked_name:
                    results.append(_audit_block(session, f"blocked high-impact control: {blocked_name}"))
                    break
            if action.get("keys") and hasattr(session, "type_keys"):
                typed = str(session.type_keys(int(el.ref), text))
            else:
                typed = str(session.type_text(int(el.ref), text))
            results.append(typed)
            if typed.startswith("Refusing that value"):
                break
        elif act == "click_xy":
            try:
                x = float(action.get("x"))
                y = float(action.get("y"))
            except (TypeError, ValueError):
                results.append("click_xy requires x and y")
                break
            unusable = _usable_point(x, y)
            if unusable:
                results.append(unusable)
                break
            refused = _point_on_region(snap, x, y)
            if refused:
                results.append(refused)
                break
            if not allow_high_impact:
                blocked_name = _high_impact_name(snap)
                if blocked_name:
                    results.append(_audit_block(session, f"blocked high-impact control: {blocked_name}"))
                    break
            click_xy = getattr(session, "click_xy", None)
            if click_xy is None:
                results.append("This page cannot click by coordinate")
                break
            results.append(str(click_xy(x, y)))
        elif act == "drag_xy":
            try:
                x1 = float(action.get("x"))
                y1 = float(action.get("y"))
                x2 = float(action.get("x2"))
                y2 = float(action.get("y2"))
            except (TypeError, ValueError):
                results.append("drag_xy requires x, y, x2, and y2")
                break
            unusable = _usable_point(x1, y1) or _usable_point(x2, y2)
            if unusable:
                results.append(unusable)
                break
            refused = _drag_on_region(snap, x1, y1, x2, y2)
            if refused:
                results.append(refused)
                break
            if not allow_high_impact:
                blocked_name = _high_impact_name(snap)
                if blocked_name:
                    results.append(_audit_block(session, f"blocked high-impact control: {blocked_name}"))
                    break
            drag_xy = getattr(session, "drag_xy", None)
            if drag_xy is None:
                results.append("This page cannot drag by coordinate")
                break
            results.append(str(drag_xy(x1, y1, x2, y2)))
        elif act == "drag":
            ref = _ref(action)
            drag = getattr(session, "drag", None)
            if ref is None or drag is None:
                results.append("This page cannot drag that control")
                break
            blocked = _pointer_block(snap, ref, allow_high_impact)
            if blocked:
                results.append(_audit_block(session, blocked))
                break
            results.append(str(drag(ref)))
        elif act == "press":
            ref = _ref(action)
            key = str(action.get("key") or "")
            held = _key_block(snap, ref, key, allow_high_impact)
            if held:
                results.append(_audit_block(session, held))
                break
            if ref is not None and hasattr(session, "press_ref"):
                blocked = _control_block(snap, ref)
                if blocked:
                    results.append(blocked)
                    break
                _prepare_prompt(session, action)
                results.append(_with_prompt_note(session, str(session.press_ref(ref, key))))
            else:
                _prepare_prompt(session, action)
                results.append(_with_prompt_note(session, str(session.press(key))))
        elif act == "hotkey":
            keys = action.get("keys")
            chord = browser_chord(keys) if isinstance(keys, list) else ""
            if not chord:
                results.append("hotkey requires keys")
                break
            ref = _ref(action)
            held = _key_block(snap, ref, chord, allow_high_impact)
            if held:
                results.append(_audit_block(session, held))
                break
            if ref is not None and hasattr(session, "press_ref"):
                blocked = _control_block(snap, ref)
                if blocked:
                    results.append(blocked)
                    break
                _prepare_prompt(session, action)
                results.append(_with_prompt_note(session, str(session.press_ref(ref, chord))))
            else:
                _prepare_prompt(session, action)
                results.append(_with_prompt_note(session, str(session.press(chord))))
        elif act == "select":
            ref = _ref(action)
            if ref is None or not hasattr(session, "select"):
                results.append("This page cannot select that option")
                break
            if ref is not None:
                blocked = _control_block(snap, ref)
                if blocked:
                    results.append(blocked)
                    break
            label = str(action.get("text") or action.get("value") or "").strip()
            if not label:
                results.append("select requires a label")
                break
            chosen = snap.element(ref)
            if not allow_high_impact and (
                (chosen is not None and is_high_impact(chosen.name)) or is_high_impact(label)
            ):
                shown = chosen.name if chosen is not None and is_high_impact(chosen.name) else label
                results.append(_audit_block(session, f"blocked high-impact control: {shown}"))
                break
            results.append(str(session.select(ref, label)))
        elif act == "back":
            go_back = getattr(session, "back", None)
            if go_back is None:
                results.append("This page cannot go back")
                break
            results.append(str(go_back()))
        elif act == "tab":
            opener = getattr(session, "new_tab", None)
            if opener is None:
                results.append("This browser cannot open a tab")
                break
            raw_url = str(action.get("url") or "").strip()
            if raw_url:
                # F24 / NET-13: file: never opens, including same-folder tabs.
                if raw_url.lower().startswith("file:"):
                    results.append("Refusing that URL")
                    break
                raw_url = _session_navigation(session, raw_url) or ""
                if not raw_url:
                    results.append("Refusing that URL")
                    break
            results.append(str(opener(raw_url)))
        elif act == "switch":
            switch = getattr(session, "switch_tab", None)
            if switch is None:
                results.append("This browser cannot switch tabs")
                break
            try:
                index = int(action.get("text") if action.get("text") not in (None, "") else action.get("ref"))
            except (TypeError, ValueError):
                results.append("switch requires a tab index")
                break
            results.append(str(switch(index)))
        elif act == "close_tab":
            closer = getattr(session, "close_tab", None)
            if closer is None:
                results.append("This browser cannot close a tab")
                break
            raw_index = action.get("text")
            if raw_index in (None, ""):
                results.append(str(closer()))
            else:
                try:
                    results.append(str(closer(int(raw_index))))
                except (TypeError, ValueError):
                    results.append("close_tab requires a tab index")
                    break
        elif act == "find":
            finder = getattr(session, "find", None)
            if finder is None:
                results.append("This page cannot find text")
                break
            query = str(action.get("text") or "").strip()
            if not query:
                results.append("find requires text")
                break
            results.append(str(finder(query)))
            break
        elif act == "wait":
            waiter = getattr(session, "wait_for", None)
            if waiter is None:
                results.append("This page cannot wait")
                break
            try:
                timeout = float(action.get("seconds") or 3)
            except (TypeError, ValueError):
                timeout = 3.0
            results.append(str(waiter(str(action.get("text") or ""), timeout)))
        elif act == "list":
            from tools.folder_grants import list_granted_dir

            got = list_granted_dir(str(action.get("path") or ""))
            if not got.get("ok"):
                results.append(str(got.get("error") or "list refused"))
                break
            lines = [f"{item['kind']} {item.get('path') or item['name']}" for item in got.get("entries") or []]
            note = "\n".join(lines)
            if got.get("truncated"):
                note = (note + "\nMore files are in that folder.").strip()
            results.append(note or "That folder is empty.")
        elif act == "read":
            from tools.folder_grants import read_granted_file

            got = read_granted_file(str(action.get("path") or ""))
            if not got.get("ok"):
                results.append(str(got.get("error") or "read refused"))
                break
            results.append(str(got.get("text") or "")[:500])
        elif act == "hover":
            ref = _ref(action)
            hover = getattr(session, "hover", None)
            if ref is None or hover is None:
                results.append("This page cannot hover that control")
                break
            blocked = _pointer_block(snap, ref, allow_high_impact)
            if blocked:
                results.append(_audit_block(session, blocked))
                break
            results.append(str(hover(ref)))
            if results[-1].startswith("That click is covered"):
                break
        elif act in {"right_click", "double_click"}:
            ref = _ref(action)
            method = getattr(session, act, None)
            if ref is None or method is None:
                results.append(f"This page cannot {act.replace('_', ' ')} that control")
                break
            blocked = _pointer_block(snap, ref, allow_high_impact)
            if blocked:
                results.append(_audit_block(session, blocked))
                break
            results.append(str(method(ref)))
            if results[-1].startswith("That click is covered"):
                break
        elif act == "scroll":
            try:
                dy = int(action.get("dy") or action.get("scroll_amount") or 3)
            except (TypeError, ValueError):
                dy = 3
            results.append(str(session.scroll(dy)))
        elif act == "upload":
            ref = _ref(action)
            from tools.folder_grants import resolve_upload

            raw_paths = action.get("paths")
            if isinstance(raw_paths, list) and any(str(item).strip() for item in raw_paths):
                requested = [str(item) for item in raw_paths if str(item).strip()]
            else:
                requested = [str(action.get("path") or "")]
            resolved: list[str] = []
            refused = ""
            for item in requested:
                allowed = resolve_upload(item)
                if not allowed.get("ok"):
                    refused = str(allowed.get("error") or "upload refused")
                    break
                resolved.append(str(allowed["path"]))
            if refused or not resolved:
                results.append(refused or "upload requires a path")
                break
            upload = getattr(session, "upload", None)
            if upload is None or ref is None:
                results.append("This page cannot upload that file")
                break
            el = snap.element(ref)
            if el is None:
                results.append(f"unknown ref {action.get('ref')}")
                break
            if el.disabled:
                results.append(f"disabled control: {el.name}")
                break
            if is_high_impact(el.name) and not allow_high_impact:
                results.append(_audit_block(session, f"blocked high-impact control: {el.name}"))
                break
            if el.role != "file":
                results.append(f"not a file field: {el.name}")
                break
            if len(resolved) > 1 and "multiple" not in (el.context or "").split():
                results.append(f"{el.name} accepts one file")
                break
            rejected = [Path(item).name for item in resolved if not file_allowed(item, el.context)]
            if rejected:
                results.append(f"{el.name} does not accept {', '.join(rejected)}")
                break
            results.append(str(upload(ref, resolved if len(resolved) > 1 else resolved[0])))
        elif act == "drop":
            ref = _ref(action)
            from tools.folder_grants import resolve_upload

            raw_paths = action.get("paths")
            if isinstance(raw_paths, list) and any(str(item).strip() for item in raw_paths):
                requested = [str(item) for item in raw_paths if str(item).strip()]
            else:
                requested = [str(action.get("path") or "")]
            resolved: list[str] = []
            refused = ""
            for item in requested:
                allowed = resolve_upload(item)
                if not allowed.get("ok"):
                    refused = str(allowed.get("error") or "upload refused")
                    break
                resolved.append(str(allowed["path"]))
            if refused or not resolved:
                results.append(refused or "drop requires a path")
                break
            drop = getattr(session, "drop_file", None)
            if drop is None or ref is None:
                results.append("This page cannot drop that file")
                break
            el = snap.element(ref)
            if el is None:
                results.append(f"unknown ref {action.get('ref')}")
                break
            if el.disabled:
                results.append(f"disabled control: {el.name}")
                break
            if is_high_impact(el.name) and not allow_high_impact:
                results.append(_audit_block(session, f"blocked high-impact control: {el.name}"))
                break
            results.append(str(drop(ref, resolved if len(resolved) > 1 else resolved[0])))
        elif act == "save":
            from tools.folder_grants import fresh_save_path, write_granted_file

            allowed = fresh_save_path(str(action.get("path") or ""))
            if not allowed.get("ok"):
                results.append(str(allowed.get("error") or "save refused"))
                break
            text = action.get("text")
            if text is None and hasattr(session, "body_text"):
                text = session.body_text()
            wrote = write_granted_file(allowed["path"], str(text or ""))
            if not wrote.get("ok"):
                results.append(str(wrote.get("error") or "save failed"))
                break
            results.append(f"Saved {wrote['path']}")
        else:
            results.append(f"unknown action: {act}")
            break
        snap = session.snapshot()
        if snap.version != start:
            break
    return results
