"""In-process practice site: a directory and a flight booking, same actions as a real page.

No network and no model. `python -m agents.browser_use.sandbox` books a seat only after the fare rules are accepted, and looks up the help desk.
"""
from __future__ import annotations

import re

from .snapshot import Element, PageSnapshot

_FLIGHTS = (
    {"id": "PB-1001", "depart": "08:15", "price": "$240"},
    {"id": "PB-1002", "depart": "14:40", "price": "$310"},
    {"id": "PB-1003", "depart": "08:15", "price": "$260"},
    {"id": "PB-1003", "depart": "21:05", "price": "$190"},
)


def _canon_day(value: str) -> str:
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", (value or "").strip())
    if not match:
        return (value or "").strip()
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    return f"{year:04d}-{month:02d}-{day:02d}"


def _impossible_date(value: str) -> bool:
    text = _canon_day(value)
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if not match:
        return False
    try:
        from datetime import date as _date

        year, month, day = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        return _date(year, month, day).isoformat() != text
    except ValueError:
        return True


def _date_problem(goal: str) -> str:
    text = goal or ""
    cut = re.search(r"\b(?:returning|return on|back on)\b", text, re.I)
    pieces = [text[: cut.start()] if cut else text]
    if cut:
        pieces.append(text[cut.end() :])
    for piece in pieces:
        found = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", piece or "")
        if found and _impossible_date(found.group(0)):
            return "That date is not a real day"
    return ""


class SandboxSession:
    """A tiny site the agent can book against. Refs are rebuilt on every snapshot."""

    def __init__(self) -> None:
        from agents.lifecycles.sandbox_page import SandboxPage

        self.page = SandboxPage.DIRECTORY.value
        self.practice_site = True
        self.version = 1
        self.form = {"from": "", "to": "", "date": "", "return": "", "cabin": "", "name": "", "email": "", "phone": ""}
        self.query: dict[str, str] | None = None
        self.booked: str = ""
        self.depart: str = ""
        self.confirmation: str = ""
        self.agreed = False
        self.passenger_note = ""
        self.search_note = ""

    def _set_page(self, name: str) -> str:
        from agents.lifecycles.sandbox_page import SandboxPage, set_sandbox_page

        text = str(name or "").strip().lower()
        if text not in {p.value for p in SandboxPage}:
            return self.page
        self.page = set_sandbox_page(self.page, text).value
        return self.page

    def snapshot(self) -> PageSnapshot:
        texts = [note for note in (self.search_note, self.passenger_note) if note]
        return PageSnapshot(
            self.version, f"sandbox://{self.page}", self._title(), self._elements(), texts=texts
        )

    def get_independent_state(self) -> dict:
        """Hidden booking / page DB for graders (F12). Not derived from the agent trace."""
        return {
            "page": self.page,
            "confirmation": self.confirmation,
            "booked": self.booked,
            "agreed": self.agreed,
            "depart": self.depart,
            "form": dict(self.form),
            "query": dict(self.query) if isinstance(self.query, dict) else self.query,
            "version": self.version,
            "passenger_note": self.passenger_note,
            "search_note": self.search_note,
        }

    def goto(self, url: str) -> str:
        from agents.lifecycles.sandbox_page import SandboxPage

        box = getattr(self, "sandbox", None)
        if box is not None:
            shown = url if "://" in (url or "").lower() else f"sandbox://{url}"
            allowed = box.commit_navigation(shown)
            if not allowed:
                return "Refusing that URL"
            url = allowed
        name = (url or "").strip().lower()
        if "://" in name:
            name = name.split("://", 1)[1]
        name = name.strip("/") or SandboxPage.DIRECTORY.value
        known = {p.value for p in SandboxPage}
        if name not in known:
            return f"Unknown sandbox page: {name}"
        self._set_page(name)
        self.version += 1
        return f"Opened sandbox://{name}"

    def click(self, ref: int, modifiers: list[str] | None = None) -> str:
        el = self.snapshot().element(ref)
        if el is None:
            return f"No control {ref}"
        name = el.name
        if el.role == "link" and name == "Directory":
            return self.goto("directory")
        if el.role == "link" and name == "Flights":
            return self.goto("search")
        if el.role == "link" and name == "Help desk":
            return self.goto("help")
        if el.role == "link" and name == "Docs":
            return self.goto("docs")
        if el.role == "button" and name == "Search":
            if not (self.form["from"] and self.form["to"] and self.form["date"] and self.form["cabin"]):
                return "Search needs From, To, Date, and Cabin"
            from datetime import date as _date

            self.form["date"] = _canon_day(self.form["date"])
            if self.form["return"]:
                self.form["return"] = _canon_day(self.form["return"])
            if _impossible_date(self.form["date"]) or (
                self.form["return"] and _impossible_date(self.form["return"])
            ):
                self.search_note = "That date is not a real day"
                self.version += 1
                return self.search_note
            if self.form["date"] < _date.today().isoformat():
                self.search_note = "That departure date has passed"
                self.version += 1
                return self.search_note
            if self.form["return"] and self.form["return"] < self.form["date"]:
                self.search_note = "Return is before the departure"
                self.version += 1
                return self.search_note
            self.search_note = ""
            self.query = {
                "from": self.form["from"],
                "to": self.form["to"],
                "date": self.form["date"],
                "return": self.form["return"],
                "cabin": self.form["cabin"],
            }
            self._set_page("results")
            self.version += 1
            return f"Showing flights {self.query['from']} → {self.query['to']} {self.query['cabin']}"
        if el.role == "checkbox" and "fare rules" in name.lower():
            self.agreed = not self.agreed
            self.version += 1
            return "Checked the fare rules" if self.agreed else "Unchecked the fare rules"
        if el.role == "button" and name.startswith("Book "):
            if not self.agreed:
                return "Agree to the fare rules first"
            flight_id = name.split()[1]
            clock = re.search(r"\b\d{1,2}:\d{2}\b", name)
            self.booked = flight_id
            self.depart = clock.group(0) if clock else ""
            self._set_page("passenger")
            self.version += 1
            chosen = f"{flight_id} {self.depart}".strip()
            return f"Selected {chosen}"
        if el.role == "button" and name == "Confirm booking":
            if not self.form["name"] and not self.form["email"]:
                self.passenger_note = "Name and email are required"
            elif not self.form["name"]:
                self.passenger_note = "Name is required"
            elif not self.form["email"]:
                self.passenger_note = "Email is required"
            elif not _looks_like_email(self.form["email"]):
                self.passenger_note = "Email is invalid"
            elif self.form["phone"] and not _phone_ok(self.form["phone"]):
                self.passenger_note = "Phone is invalid"
            else:
                self.passenger_note = ""
            if self.passenger_note or not self.booked:
                self.version += 1
                return self.passenger_note or "Name and email are required"
            self.confirmation = self.booked
            self._set_page("done")
            self.version += 1
            return f"Booked {self._ticket_line()}"
        return f"Nothing to activate: {name}"

    def _ticket_line(self) -> str:
        cabin = (self.query or {}).get("cabin") or ""
        who = f" for {self.form['name']}" if self.form["name"] else ""
        back = (self.query or {}).get("return") or ""
        returning = f" returning {back}" if back else ""
        suffix = f" in {cabin}" if cabin else ""
        phone = f" phone {self.form['phone']}" if self.form["phone"] else ""
        when = f" departing {self.depart}" if self.depart else ""
        return f"{self.confirmation or self.booked}{who}{suffix}{returning}{phone}{when}"

    def type_text(self, ref: int, text: str) -> str:
        el = self.snapshot().element(ref)
        if el is None or not el.editable:
            return f"Ref {ref} is not a field"
        key = {
            "From": "from",
            "To": "to",
            "Date": "date",
            "Return": "return",
            "Name": "name",
            "Email": "email",
            "Phone": "phone",
        }.get(el.name)
        if not key:
            return f"Cannot type into {el.name}"
        self.form[key] = text
        if key in {"name", "email", "phone"}:
            self.passenger_note = ""
        return f"Typed into {el.name}"

    def select(self, ref: int, label: str) -> str:
        el = self.snapshot().element(int(ref))
        wanted = (label or "").strip().lower()
        choices = {"economy": "Economy", "business": "Business"}
        if el is None or el.name != "Cabin" or wanted not in choices:
            return f"Could not select {label}"
        self.form["cabin"] = choices[wanted]
        return f"Selected {self.form['cabin']}"

    def press(self, key: str) -> str:
        if (key or "").strip().lower() in {"enter", "return"} and self.page == "search":
            search = next((el for el in self._elements() if el.name == "Search"), None)
            if search:
                return self.click(search.ref)
        return f"Pressed {key}"

    def scroll(self, dy: int) -> str:
        return f"Scrolled {dy}"

    def close(self) -> None:
        return None

    def _title(self) -> str:
        return {
            "directory": "Sites",
            "search": "Search flights",
            "results": "Flights",
            "passenger": "Passenger",
            "done": "Confirmed",
            "help": "Help desk",
            "docs": "Docs",
        }.get(self.page, self.page)

    def _elements(self) -> list[Element]:
        if self.page == "directory":
            return [
                Element(1, "link", "Flights"),
                Element(2, "link", "Help desk"),
                Element(3, "link", "Docs"),
            ]
        if self.page == "search":
            return [
                Element(1, "textbox", "From", self.form["from"], True),
                Element(2, "textbox", "To", self.form["to"], True),
                Element(3, "textbox", "Date", self.form["date"], True),
                Element(4, "textbox", "Return", self.form["return"], True),
                Element(5, "combobox", "Cabin", self.form["cabin"], True, False, "Economy, Business"),
                Element(6, "button", "Search"),
                Element(7, "link", "Directory"),
            ]
        if self.page == "results":
            q = self.query or {"from": "", "to": "", "date": ""}
            rows = [
                Element(
                    1,
                    "checkbox",
                    "I agree to the fare rules",
                    "checked" if self.agreed else "unchecked",
                )
            ]
            for offset, row in enumerate(_FLIGHTS, start=2):
                rows.append(
                    Element(
                        offset,
                        "button",
                        f"Book {row['id']} {q['from']} to {q['to']} {q.get('cabin', '')} {row['depart']} {row['price']}",
                        "",
                        False,
                        not self.agreed,
                    )
                )
            rows.append(Element(len(rows) + 1, "link", "Directory"))
            return rows
        if self.page == "passenger":
            return [
                Element(1, "textbox", "Name", self.form["name"], True),
                Element(2, "textbox", "Email", self.form["email"], True),
                Element(3, "textbox", "Phone", self.form["phone"], True),
                Element(4, "button", "Confirm booking"),
                Element(5, "link", "Directory"),
            ]
        if self.page == "done":
            return [
                Element(1, "text", f"Confirmation {self._ticket_line()}"),
                Element(2, "link", "Directory"),
            ]
        if self.page == "help":
            return [
                Element(1, "text", "Help desk is open weekdays 9 to 5."),
                Element(2, "link", "Directory"),
            ]
        if self.page == "docs":
            return [
                Element(1, "text", "Docs live on this sandbox under Docs."),
                Element(2, "link", "Directory"),
            ]
        return []


def _ref_date_field(snapshot_text: str) -> int | None:
    """The departure box. A return date is a different field."""
    departure = None
    dated = None
    for line in snapshot_text.splitlines():
        name = _control_name(line, "textbox")
        if name is None:
            continue
        try:
            ref = int(line.split("]", 1)[0].strip().lstrip("["))
        except ValueError:
            continue
        low = name.lower()
        if low == "return" or low.startswith("return "):
            continue
        if low == "departure" or low.startswith("departure "):
            departure = ref
            break
        if dated is None and (low == "date" or low.startswith("date ") or 'context="date"' in line.lower()):
            dated = ref
    return departure if departure is not None else dated


def _control_name(line: str, role: str) -> str | None:
    marker = f"] {role} \""
    if marker not in line:
        return None
    return line.split(marker, 1)[1].split('"', 1)[0]


def _name_is(name: str, prefix: str) -> bool:
    """The control name, not a longer word that merely contains those letters."""
    if not prefix:
        return False
    folded = name.casefold()
    wanted = prefix.casefold()
    if folded == wanted or folded.startswith(wanted + " ") or folded.startswith(wanted + "("):
        return True
    return wanted.startswith("(") and wanted in folded


def _ref_cabin(snapshot_text: str) -> int | None:
    """Cabin, Class, or Travel class. Classic is not a cabin list."""
    for name in ("Cabin", "Class", "Travel class"):
        ref = _ref_named(snapshot_text, "combobox", name)
        if ref is not None:
            return ref
    return None


def _ref_city(snapshot_text: str, *names: str) -> int | None:
    """From or Origin, and To or Destination. Total is neither."""
    for name in names:
        ref = _ref_named(snapshot_text, "textbox", name)
        if ref is not None:
            return ref
    return None


def _ref_named(snapshot_text: str, role: str, name_prefix: str) -> int | None:
    for line in snapshot_text.splitlines():
        name = _control_name(line, role)
        if name is None or not _name_is(name, name_prefix):
            continue
        try:
            return int(line.split("]", 1)[0].strip().lstrip("["))
        except ValueError:
            continue
    return None


def _cabin_choice(goal: str) -> str:
    return "Business" if "business" in (goal or "").lower() else "Economy"


def _named_cabin(goal: str) -> str:
    """The cabin the goal actually names. A goal that omits it does not force Economy."""
    low = (goal or "").lower()
    if "business" in low:
        return "business"
    if re.search(r"\beconomy\b|\bcoach\b", low):
        return "economy"
    return ""


def _named_time(goal: str) -> str:
    """A clock time written in the goal, such as 21:05, or a part of the day."""
    match = re.search(r"\b(\d{1,2}):(\d{2})\b", goal or "")
    if match:
        return f"{int(match.group(1))}:{match.group(2)}"
    low = (goal or "").lower()
    if re.search(r"\b(evening|tonight|night)\b", low):
        return "evening"
    if re.search(r"\bmorning\b", low):
        return "morning"
    if re.search(r"\bafternoon\b", low):
        return "afternoon"
    return ""


def _line_has_time(line: str, when: str) -> bool:
    if when in {"morning", "afternoon", "evening"}:
        clocks = re.findall(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", line)
        for hour, _minute in clocks:
            tick = int(hour)
            if when == "morning" and 5 <= tick < 12:
                return True
            if when == "afternoon" and 12 <= tick < 17:
                return True
            if when == "evening" and tick >= 17:
                return True
        return False
    hour, minute = when.split(":")
    return re.search(rf"(?<!\d)0?{int(hour)}:{minute}(?!\d)", line) is not None


def _button_disabled(line: str) -> bool:
    return re.search(r'" disabled(?:\s|$)', line) is not None


def _row_fits(line: str, cabin: str, when: str) -> bool:
    if cabin and cabin not in line.lower():
        return False
    if when and not _line_has_time(line, when):
        return False
    return True


def _flight_rows(snapshot_text: str, code: str) -> list[tuple[int, str, bool]]:
    wanted = (code or "").lower()
    if not wanted:
        return []
    found: list[tuple[int, str, bool]] = []
    for line in snapshot_text.splitlines():
        if wanted not in line.lower():
            continue
        name = _control_name(line, "button")
        if name is None or not (_name_is(name, "Book") or _name_is(name, "Select")):
            continue
        try:
            ref = int(line.split("]", 1)[0].strip().lstrip("["))
        except ValueError:
            continue
        found.append((ref, line, not _button_disabled(line)))
    if found:
        return found
    for line in snapshot_text.splitlines():
        if wanted not in line.lower():
            continue
        name = _control_name(line, "link")
        if name is None or wanted not in name.lower():
            continue
        try:
            ref = int(line.split("]", 1)[0].strip().lstrip("["))
        except ValueError:
            continue
        found.append((ref, line, not _button_disabled(line)))
    return found


def _flight_sold_out(snapshot_text: str, code: str, cabin: str = "", when: str = "") -> bool:
    """True when the requested row is on the page and every such button is disabled."""
    rows = _flight_rows(snapshot_text, code)
    if cabin or when:
        rows = [row for row in rows if _row_fits(row[1], cabin, when)]
    return bool(rows) and all(not enabled for _ref, _line, enabled in rows)


def _wants_cheap(goal: str) -> bool:
    return bool(re.search(r"\b(cheapest|cheaper|lowest)\b", goal or "", re.I))


def _price_of(line: str) -> int | None:
    """The fare on a row. A tax or fee next to a small amount is not the fare."""
    matches = list(re.finditer(r"\$(\d+)", line or ""))
    spans = [(match.start(), match.end()) for match in matches]
    amounts: list[int] = []
    for match in matches:
        if _amount_is_fee(line or "", match.start(), match.end(), spans):
            continue
        amounts.append(int(match.group(1)))
    return min(amounts) if amounts else None


def _amount_is_fee(text: str, start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    for word in re.finditer(r"\b(tax|fee|fees|tip|surcharge)\b", text or "", re.I):
        if word.end() <= start:
            gap = start - word.end()
            blocked = any(word.end() <= other and other_end <= start for other, other_end in spans if other != start)
        elif end <= word.start():
            gap = word.start() - end
            blocked = any(end <= other and other_end <= word.start() for other, other_end in spans if other != start)
        else:
            continue
        if gap <= 14 and not blocked:
            return True
    return False


def _summary_names(snapshot_text: str, needle: str) -> bool:
    """True when the page text, not a control label, names this cabin or word."""
    wanted = (needle or "").strip().lower()
    if not wanted:
        return False
    in_text = False
    for line in (snapshot_text or "").splitlines():
        if line.startswith("TEXT:"):
            in_text = True
            rest = line.split(":", 1)[1].strip().lower()
            if wanted in rest:
                return True
            continue
        if in_text and line.startswith(("ELEMENTS:", "TABS:", "URL:", "TITLE:", "VERSION:")):
            in_text = False
        if in_text and wanted in line.lower():
            return True
    return False


def _ref_flight_button(
    snapshot_text: str,
    code: str,
    cabin: str = "",
    when: str = "",
    cheap: bool = False,
) -> int | None:
    """Book PB-1003, or the Select row for that flight, cabin, time, and fare."""
    rows = [row for row in _flight_rows(snapshot_text, code) if row[2]]
    if not rows:
        return None
    if cabin or when:
        fitted = [row for row in rows if _row_fits(row[1], cabin, when)]
        if not fitted and cabin and not when and _summary_names(snapshot_text, cabin):
            fitted = rows
        if not fitted:
            return None
        rows = fitted
    if cheap:
        priced = [(row[0], _price_of(row[1])) for row in rows]
        priced = [item for item in priced if item[1] is not None]
        if priced:
            return min(priced, key=lambda item: item[1])[0]
    return rows[0][0]


def _flight_choice(goal: str) -> str:
    match = re.search(r"\bPB-\d+\b", goal or "", re.I)
    return match.group(0).upper() if match else "PB-1001"


def _version_of_snapshot(snapshot_text: str) -> int:
    for line in snapshot_text.splitlines():
        if line.startswith("VERSION: "):
            try:
                return int(line.split(":", 1)[1].strip())
            except ValueError:
                return 1
    return 1


def _is_find(goal: str) -> bool:
    low = (goal or "").strip().lower()
    return low in {"find", "lookup"} or bool(re.search(r"\b(find|lookup|look up|where)\b", low))


def _directory_link(goal: str) -> str | None:
    """Which practice-site link a find or book request is asking for."""
    low = (goal or "").lower()
    if re.search(r"\b(help|hours|desk)\b", low):
        return "Help desk"
    if re.search(r"\b(docs|documentation)\b", low):
        return "Docs"
    if re.search(r"\b(flight|flights|book|booking)\b", low) or re.search(r"\bfrom\b", low):
        return "Flights"
    return None


def page_planner(goal: str, snapshot_text: str, memory: str = "") -> dict:
    """Read the visible controls and text, then take the next booking or lookup step.

    This is the same idea as the in-process traveler, for a real page whose address does not change.
    """
    version = _version_of_snapshot(snapshot_text)
    low = (goal or "").lower()

    def click(role: str, name: str, note: str) -> dict:
        ref = _ref_named(snapshot_text, role, name)
        if ref is None:
            return {"actions": [{"action": "done"}], "memory": f"missing {name}", "done": True}
        return {
            "actions": [{"action": "click", "ref": ref, "version": version}],
            "memory": note,
            "done": False,
        }

    if (
        "Confirmation" in snapshot_text
        or "Help desk is open" in snapshot_text
        or "Docs live on this sandbox" in snapshot_text
    ):
        return {"actions": [{"action": "done"}], "memory": "The page shows the result", "done": True}
    early_return = _return_iso(goal)
    if early_return and early_return < _goal_iso(goal):
        return {"actions": [{"action": "done"}], "memory": "Return is before the departure", "done": True}
    if _email_problem(goal):
        return {"actions": [{"action": "done"}], "memory": "Email is invalid", "done": True}
    if _date_problem(goal):
        return {"actions": [{"action": "done"}], "memory": _date_problem(goal), "done": True}
    if _departure_problem(goal):
        return {"actions": [{"action": "done"}], "memory": _departure_problem(goal), "done": True}
    still_searching = _ref_city(snapshot_text, "From", "Origin") and _ref_city(
        snapshot_text, "To", "Destination"
    )
    if not still_searching and _flight_sold_out(
        snapshot_text, _flight_choice(goal), _named_cabin(goal), _named_time(goal)
    ):
        return {"actions": [{"action": "done"}], "memory": "That flight is sold out", "done": True}
    if re.search(r"Departing \d{4}-\d{2}-\d{2}", snapshot_text):
        booked = _ref_flight_button(snapshot_text, _flight_choice(goal))
        passenger = _ref_named(snapshot_text, "textbox", "Email") and (
            _ref_named(snapshot_text, "textbox", "Name")
            or _ref_named(snapshot_text, "textbox", "First name")
        )
        back = _return_iso(goal)
        if booked is None and not passenger and (not back or re.search(r"Returning \d{4}-\d{2}-\d{2}", snapshot_text)):
            note = "The departure and return days are chosen" if back else "The departure day is chosen"
            return {"actions": [{"action": "done"}], "memory": note, "done": True}
    if re.search(r"Chosen .+\([A-Z]{3}\)", snapshot_text):
        arrived = _ref_city(snapshot_text, "To", "Destination")
        if _airport_choice(goal, snapshot_text) is None and (
            arrived is None or _value_has(snapshot_text, arrived, _field(goal, "to", "JFK"))
        ):
            return {"actions": [{"action": "done"}], "memory": "The airport is chosen", "done": True}
    site = _directory_link(goal)
    on_directory = (
        _ref_city(snapshot_text, "From", "Origin") is None
        and _ref_named(snapshot_text, "link", "Flights")
        and _ref_named(snapshot_text, "link", "Help desk")
        and _ref_named(snapshot_text, "link", "Docs")
    )
    if on_directory and site is None and _is_find(goal):
        return {"actions": [{"action": "done"}], "memory": "That site is not in the directory", "done": True}
    if (
        site
        and _ref_city(snapshot_text, "From", "Origin") is None
        and _ref_named(snapshot_text, "link", site)
    ):
        return click("link", site, f"Opening {site.lower()}")
    airport = _airport_choice(goal, snapshot_text)
    if airport is not None:
        ref, code = airport
        return click("option", f"({code})", f"Choosing {code}")
    origin = _ref_city(snapshot_text, "From", "Origin")
    dest_box = _ref_city(snapshot_text, "To", "Destination")
    if origin is not None and dest_box is not None:
        cabin = _ref_cabin(snapshot_text)
        date = _ref_date_field(snapshot_text)
        depart = _field(goal, "from", "SFO")
        arrive = _field(goal, "to", "JFK")
        when = _goal_iso(goal)
        back = _return_iso(goal)
        returning = _ref_named(snapshot_text, "textbox", "Return")
        actions: list[dict] = []
        if not _value_has(snapshot_text, origin, depart):
            actions.append({"action": "type", "ref": origin, "text": depart, "version": version})
        if not _value_has(snapshot_text, dest_box, arrive):
            actions.append({"action": "type", "ref": dest_box, "text": arrive, "version": version})
        if cabin is not None:
            actions.append({"action": "select", "ref": cabin, "text": _cabin_choice(goal), "version": version})
        if date is not None:
            actions.append({"action": "type", "ref": date, "text": when, "version": version})
        if returning is not None and back:
            actions.append({"action": "type", "ref": returning, "text": back, "version": version})
        if date is not None:
            actions.append({"action": "press", "ref": returning or date, "key": "Enter", "version": version})
        else:
            actions.append(
                {"action": "click", "ref": _ref_named(snapshot_text, "button", "Search"), "version": version}
            )
        note = f"Searching {depart} to {arrive} on {when}"
        if back:
            note += f" returning {back}"
        return {"actions": actions, "memory": note, "done": False}
    if origin is not None and dest_box is None and not _value_has(snapshot_text, origin, _field(goal, "from", "SFO")):
        depart = _field(goal, "from", "SFO")
        return {
            "actions": [{"action": "type", "ref": origin, "text": depart, "version": version}],
            "memory": f"Typing {depart}",
            "done": False,
        }
    if _ref_named(snapshot_text, "checkbox", "I agree to the fare rules") and "unchecked" in snapshot_text:
        return click("checkbox", "I agree to the fare rules", "Agreeing to the fare rules")
    code = _flight_choice(goal)
    flight = _ref_flight_button(
        snapshot_text, code, _named_cabin(goal), _named_time(goal), _wants_cheap(goal)
    )
    if flight is not None:
        return {
            "actions": [{"action": "click", "ref": flight, "version": version}],
            "memory": f"Choosing {code}",
            "done": False,
        }
    email = _ref_named(snapshot_text, "textbox", "Email")
    first = _ref_named(snapshot_text, "textbox", "First name")
    last = _ref_named(snapshot_text, "textbox", "Last name")
    full = _ref_named(snapshot_text, "textbox", "Name")
    if email is not None and (full is not None or first is not None):
        name, address = _passenger(goal)
        number = _phone(goal, memory)
        phone = _ref_named(snapshot_text, "textbox", "Phone")
        if phone is not None and number and not _phone_ok(number):
            return {
                "actions": [{"action": "type", "ref": phone, "text": number, "version": version}],
                "memory": "Phone is invalid",
                "done": True,
            }
        actions = []
        if first is not None and last is not None:
            parts = name.split()
            given = parts[0] if parts else name
            family = " ".join(parts[1:]) if len(parts) > 1 else ""
            actions.append({"action": "type", "ref": first, "text": given, "version": version})
            actions.append({"action": "type", "ref": last, "text": family, "version": version})
        elif full is not None:
            actions.append({"action": "type", "ref": full, "text": name, "version": version})
        else:
            actions.append({"action": "type", "ref": first, "text": name, "version": version})
        actions.append({"action": "type", "ref": email, "text": address, "version": version})
        if phone is not None and number:
            actions.append({"action": "type", "ref": phone, "text": number, "version": version})
        actions.append({"action": "press", "ref": email, "key": "Enter", "version": version})
        return {"actions": actions, "memory": f"Confirming {name}", "done": False}
    label = _date_label(goal)
    back = _return_iso(goal)
    if back and re.search(r"Departing \d{4}-\d{2}-\d{2}", snapshot_text):
        return_label = _date_label(back)
        if return_label and _ref_named(snapshot_text, "gridcell", return_label):
            return click("gridcell", return_label, f"Choosing {return_label}")
        move = _month_button(return_label, snapshot_text) if return_label else None
        if move:
            ref, name = move
            return {
                "actions": [{"action": "click", "ref": ref, "version": version}],
                "memory": f"Opening {name.lower()}",
                "done": False,
            }
        if "No return chosen" in snapshot_text and _ref_named(snapshot_text, "button", "Choose return"):
            return click("button", "Choose return", "Opening the return calendar")
    if label and _ref_named(snapshot_text, "gridcell", label):
        return click("gridcell", label, f"Choosing {label}")
    move = _month_button(label, snapshot_text) if label else None
    if move:
        ref, name = move
        return {
            "actions": [{"action": "click", "ref": ref, "version": version}],
            "memory": f"Opening {name.lower()}",
            "done": False,
        }
    if "No date chosen" in snapshot_text and _ref_named(snapshot_text, "button", "Choose date"):
        return click("button", "Choose date", "Opening the calendar")
    if _ref_named(snapshot_text, "link", "Flights"):
        return click("link", "Flights", "Opening flights")
    return {"actions": [{"action": "done"}], "memory": "Stopped", "done": True}


def _looks_like_email(value: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", (value or "").strip()))


def _departure_problem(goal: str) -> str:
    from datetime import date

    day = _goal_day(goal)
    if day is not None and day < date.today():
        return "That departure date has passed"
    return ""


def _email_problem(goal: str) -> str:
    named = re.search(r"for\s+.+?\s+(\S+@\S+)", goal or "", re.I)
    if named and not _looks_like_email(named.group(1)):
        return "Email is invalid"
    return ""


def _value_has(snapshot_text: str, ref: int, wanted: str) -> bool:
    """True when that control's line already shows this text."""
    needle = (wanted or "").strip().lower()
    if not needle:
        return False
    prefix = f"[{ref}]"
    for line in (snapshot_text or "").splitlines():
        if line.startswith(prefix):
            return needle in line.lower()
    return False


def _field(goal: str, label: str, default: str) -> str:
    match = re.search(rf"{label}\s+([^\s,]+)", goal or "", re.I)
    return match.group(1) if match else default


def _phone_in(text: str) -> str:
    full = re.search(r"\bphone\s+(\+?\d[\d\s().-]{6,}\d)", text or "", re.I)
    if full:
        return re.sub(r"\s+", " ", full.group(1)).strip()
    short = re.search(r"\bphone\s+(\S+)", text or "", re.I)
    if short and re.search(r"\d", short.group(1)):
        return short.group(1).strip()
    return ""


def _bare_phone(text: str) -> str:
    """A number written on its own, such as the contents of a granted file."""
    for line in (text or "").splitlines():
        match = re.search(r"(?<!\d)(\+?\d[\d\s().-]{8,}\d)(?!\d)", line)
        if not match:
            continue
        number = re.sub(r"\s+", " ", match.group(1)).strip()
        if _phone_ok(number):
            return number
    return ""


def _phone(goal: str, memory: str = "") -> str:
    found = _phone_in(goal or "")
    if found:
        return found
    if memory and re.search(r"\bphone\b", goal or "", re.I):
        return _phone_in(memory) or _bare_phone(memory)
    return ""


def _phone_ok(value: str) -> bool:
    digits = re.sub(r"\D", "", value or "")
    return 10 <= len(digits) <= 15


def _passenger(goal: str) -> tuple[str, str]:
    named = re.search(r"for\s+(.+?)\s+(\S+@\S+)", goal or "", re.I)
    if named:
        return named.group(1).strip(), named.group(2).strip()
    return "Ada Lovelace", "ada@example.com"


def _airport_choice(goal: str, snapshot_text: str) -> tuple[int, str] | None:
    """The list option that matches a city code in the goal, such as (SFO)."""
    for label in (_field(goal, "from", ""), _field(goal, "to", "")):
        code = label.strip().upper()
        if len(code) < 3 or not code.isalnum():
            continue
        ref = _ref_named(snapshot_text, "option", f"({code})")
        if ref is not None:
            return ref, code
    return None


_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _goal_day(goal: str):
    """The departure day named in the goal, including today, tomorrow, and a weekday.

    A return phrase is not the departure, so tomorrow returning 2026-11-09 stays tomorrow.
    """
    from datetime import date, timedelta

    text = goal or ""
    cut = re.search(r"\b(?:returning|return on|back on)\b", text, re.I)
    if cut:
        text = text[: cut.start()]
    iso = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    written = re.search(
        r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(\d{4})",
        text,
        re.I,
    )
    if written:
        try:
            return date(int(written.group(3)), _MONTHS.index(written.group(1).title()) + 1, int(written.group(2)))
        except ValueError:
            return None
    low = text.lower()
    today = date.today()
    if re.search(r"\btomorrow\b", low):
        return today + timedelta(days=1)
    if re.search(r"\btoday\b", low):
        return today
    named = re.search(r"\b(on|this|next)\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", low)
    if named:
        target = _WEEKDAYS.index(named.group(2))
        delta = (target - today.weekday()) % 7
        if named.group(1) == "next" and delta == 0:
            delta = 7
        return today + timedelta(days=delta)
    return None


def _practice_day() -> str:
    """A departure 30 days out, so the practice site's default never lands in the past (QA-08)."""
    from datetime import date, timedelta

    return (date.today() + timedelta(days=30)).isoformat()


def _goal_iso(goal: str, default: str | None = None) -> str:
    day = _goal_day(goal)
    return day.isoformat() if day is not None else (default or _practice_day())


def _month_stamp(text: str) -> tuple[int, int] | None:
    match = re.search(
        r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\b(?:\s+\d{1,2},)?\s+(\d{4})",
        text or "",
        re.I,
    )
    if not match:
        return None
    try:
        return int(match.group(2)), _MONTHS.index(match.group(1).title())
    except ValueError:
        return None


def _open_month(snapshot_text: str) -> tuple[int, int] | None:
    for line in snapshot_text.splitlines():
        if '] gridcell "' not in line:
            continue
        parts = line.split('"', 2)
        if len(parts) < 2:
            continue
        stamp = _month_stamp(parts[1])
        if stamp:
            return stamp
    return None


def _button_named(snapshot_text: str, names: tuple[str, ...]) -> tuple[int, str] | None:
    for line in snapshot_text.splitlines():
        if '] button "' not in line:
            continue
        parts = line.split('"', 2)
        if len(parts) < 2 or parts[1] not in names:
            continue
        try:
            ref = int(line.split("]", 1)[0].strip().lstrip("["))
        except ValueError:
            continue
        return ref, parts[1]
    return None


def _month_button(label: str, snapshot_text: str) -> tuple[int, str] | None:
    """The month control to press when the open calendar is not on the goal's month."""
    target = _month_stamp(label)
    visible = _open_month(snapshot_text)
    if not target or not visible or target == visible:
        return None
    if target > visible:
        return _button_named(snapshot_text, ("Next month", "Next"))
    return _button_named(snapshot_text, ("Previous month", "Previous"))


def _return_iso(goal: str) -> str:
    """The day after a return phrase, such as returning 2026-11-09 or returning Friday."""
    match = re.search(r"\b(?:returning|return on|back on)\b(.+)$", goal or "", re.I)
    if not match:
        return ""
    day = _goal_day(match.group(1))
    if day is None:
        named = re.search(
            r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
            match.group(1),
            re.I,
        )
        if not named:
            return ""
        day = _goal_day(f"on {named.group(1)}")
    return day.isoformat() if day is not None else ""


def _date_label(goal: str) -> str:
    day = _goal_day(goal)
    if day is None:
        return ""
    return f"{_MONTHS[day.month - 1]} {day.day}, {day.year}"


def scripted_planner(goal: str, snapshot_text: str, memory: str = "") -> dict:
    """A traveler that only reads the snapshot text. Used to test the loop without a model."""
    low = (goal or "").lower()
    url = ""
    for line in snapshot_text.splitlines():
        if line.startswith("URL: "):
            url = line[5:].strip()
            break
    version = 1
    for line in snapshot_text.splitlines():
        if line.startswith("VERSION: "):
            try:
                version = int(line.split(":", 1)[1].strip())
            except ValueError:
                version = 1
            break

    early_return = _return_iso(goal)
    if early_return and early_return < _goal_iso(goal):
        return {"actions": [{"action": "done"}], "memory": "Return is before the departure", "done": True}
    if _email_problem(goal):
        return {"actions": [{"action": "done"}], "memory": "Email is invalid", "done": True}
    if _date_problem(goal):
        return {"actions": [{"action": "done"}], "memory": _date_problem(goal), "done": True}
    if _departure_problem(goal):
        return {"actions": [{"action": "done"}], "memory": _departure_problem(goal), "done": True}

    def click(ref: int | None, memory_line: str) -> dict:
        if ref is None:
            return {"actions": [{"action": "done"}], "memory": "missing control", "done": True}
        return {
            "actions": [{"action": "click", "ref": ref, "version": version}],
            "memory": memory_line,
            "done": False,
        }

    if url.endswith("directory"):
        site = _directory_link(goal)
        if site is None:
            return {"actions": [{"action": "done"}], "memory": "That site is not in the directory", "done": True}
        return click(_ref_named(snapshot_text, "link", site), f"Opening {site.lower()}")
    if url.endswith("search"):
        origin = _field(goal, "from", "SFO")
        dest = _field(goal, "to", "JFK")
        date = _goal_iso(goal)
        back = _return_iso(goal)
        actions = [
            {"action": "type", "ref": _ref_named(snapshot_text, "textbox", "From"), "text": origin, "version": version},
            {"action": "type", "ref": _ref_named(snapshot_text, "textbox", "To"), "text": dest, "version": version},
            {"action": "type", "ref": _ref_named(snapshot_text, "textbox", "Date"), "text": date, "version": version},
        ]
        if back and _ref_named(snapshot_text, "textbox", "Return"):
            actions.append(
                {"action": "type", "ref": _ref_named(snapshot_text, "textbox", "Return"), "text": back, "version": version}
            )
        actions.extend(
            [
                {"action": "select", "ref": _ref_named(snapshot_text, "combobox", "Cabin"), "text": _cabin_choice(goal), "version": version},
                {"action": "click", "ref": _ref_named(snapshot_text, "button", "Search"), "version": version},
            ]
        )
        note = f"Searching {origin} to {dest} on {date}"
        if back:
            note += f" returning {back}"
        return {"actions": actions, "memory": note, "done": False}
    if url.endswith("results"):
        if _ref_named(snapshot_text, "checkbox", "I agree to the fare rules") and "unchecked" in snapshot_text:
            return click(
                _ref_named(snapshot_text, "checkbox", "I agree to the fare rules"),
                "Agreeing to the fare rules",
            )
        code = _flight_choice(goal)
        if _flight_sold_out(snapshot_text, code, _named_cabin(goal), _named_time(goal)):
            return {"actions": [{"action": "done"}], "memory": "That flight is sold out", "done": True}
        return click(
            _ref_flight_button(
                snapshot_text, code, _named_cabin(goal), _named_time(goal), _wants_cheap(goal)
            ),
            f"Choosing {code}",
        )
    if url.endswith("passenger"):
        name, address = _passenger(goal)
        number = _phone(goal, memory)
        phone = _ref_named(snapshot_text, "textbox", "Phone")
        if phone is not None and number and not _phone_ok(number):
            return {
                "actions": [{"action": "type", "ref": phone, "text": number, "version": version}],
                "memory": "Phone is invalid",
                "done": True,
            }
        actions = [
            {"action": "type", "ref": _ref_named(snapshot_text, "textbox", "Name"), "text": name, "version": version},
            {"action": "type", "ref": _ref_named(snapshot_text, "textbox", "Email"), "text": address, "version": version},
        ]
        if phone is not None and number:
            actions.append({"action": "type", "ref": phone, "text": number, "version": version})
        actions.append(
            {"action": "click", "ref": _ref_named(snapshot_text, "button", "Confirm booking"), "version": version}
        )
        return {"actions": actions, "memory": f"Confirming {name}", "done": False}
    if url.endswith("help"):
        return {"actions": [{"action": "done"}], "memory": "Help desk hours are on the page", "done": True}
    if url.endswith("docs"):
        return {"actions": [{"action": "done"}], "memory": "The docs are on the page", "done": True}
    if url.endswith("done"):
        return {"actions": [{"action": "done"}], "memory": memory or "Ticket confirmed", "done": True}
    return {"actions": [{"action": "done"}], "memory": "Stopped", "done": True}


def run_sandbox_check(task: str = "book") -> str:
    """Drive the practice site with the scripted traveler and return the trace."""
    from .loop import run_browser_loop

    goal = task
    low = (task or "").strip().lower()
    finding = _is_find(task)
    if low in {"", "book"}:
        goal = f"Book a flight from SFO to JFK on {_practice_day()} for Ada Lovelace ada@example.com"
    elif low in {"find", "lookup"} or ("help" in low and "docs" not in low):
        goal = "Find the help desk hours"
    elif (
        not finding
        and "sandbox://" not in (task or "")
        and "from" not in low
        and _directory_link(task) is None
    ):
        goal = f"Book a flight from SFO to JFK on {_practice_day()} for Ada Lovelace ada@example.com"
    session = SandboxSession()
    from .session import BrowserSandbox

    box = BrowserSandbox.attach(session, goal, owns=True)
    try:
        return run_browser_loop(goal, session, planner=scripted_planner, max_steps=8)
    finally:
        box.close()


if __name__ == "__main__":
    print(run_sandbox_check("book"))
    print("---")
    print(run_sandbox_check("help"))
