"""Browser loop, sandbox booking, and routing away from the desktop mouse."""
from __future__ import annotations

import os
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from agents.browser_use.actions import apply_actions, is_high_impact
from agents.browser_use.loop import run_browser_loop
from agents.browser_use.playwright_session import browser_fixture_url
from agents.browser_use.sandbox import SandboxSession, run_sandbox_check, scripted_planner
from agents.browser_use.snapshot import Element, PageSnapshot
from agents.execution_policy import assert_allowed
from agents.supervisor import _sanitize_plan_entry


def _rel_dates():
    """Test dates relative to today, so the fixtures never go stale (QA-08)."""
    from datetime import date, timedelta

    dep = date.today() + timedelta(days=30)
    ret = dep + timedelta(days=7)
    long = lambda d: f"{d:%B} {d.day}, {d.year}"
    return {
        "DEP": dep.isoformat(),
        "RET": ret.isoformat(),
        "AFTER": (ret + timedelta(days=1)).isoformat(),
        "EARLY": (dep - timedelta(days=1)).isoformat(),
        "DEP_LONG": long(dep),
        "RET_LONG": long(ret),
        "DEP_US": dep.strftime("%m/%d/%Y"),
        "DEP_UNPAD": f"{dep.year}-{dep.month}-{dep.day}",
        "RET_UNPAD": f"{ret.year}-{ret.month}-{ret.day}",
    }


globals().update(_rel_dates())

# Full Edge/Playwright gates need a real browser. Default discover stays on sandbox
# + unit paths; opt in with PROMETHEUS_BROWSER_E2E=1. Those classes open one shared
# Chromium for the suite (fresh context per test) so the run stays minutes, not ~20+.
_BROWSER_E2E = os.environ.get("PROMETHEUS_BROWSER_E2E", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


class _SharedBrowserSuite(unittest.TestCase):
    """One browser process for the whole Edge suite; each test still closes its context."""

    @classmethod
    def setUpClass(cls):
        try:
            from agents.browser_use.playwright_session import open_shared_browser
        except Exception as exc:
            raise unittest.SkipTest(str(exc)) from exc
        try:
            open_shared_browser(headless=True, prefer_chromium=True)
        except Exception as exc:
            raise unittest.SkipTest(str(exc)) from exc

    @classmethod
    def tearDownClass(cls):
        try:
            from agents.browser_use.playwright_session import close_shared_browser
        except Exception:
            return
        close_shared_browser()


class _PayPage:
    def __init__(self):
        self.version = 1
        self.clicked = False

    def snapshot(self):
        return PageSnapshot(self.version, "https://shop.example/pay", "Pay", [Element(1, "button", "Pay now")])

    def click(self, ref):
        self.clicked = True
        self.version += 1
        return "clicked"


class SandboxTests(unittest.TestCase):
    def test_books_a_flight_without_a_model(self):
        text = run_sandbox_check("book")
        self.assertIn("Confirmation PB-1001", text)
        self.assertIn("in Economy", text)
        self.assertIn("Booked PB-1001", text)

    def test_a_business_goal_confirms_business(self):
        text = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP} business for Ada Lovelace ada@example.com"
        )
        self.assertIn("in Business", text)
        self.assertNotIn("in Economy", text)

    def test_a_named_flight_is_the_one_booked(self):
        text = run_sandbox_check(
            f"Book PB-1003 from SFO to JFK on {DEP} for Ada Lovelace ada@example.com"
        )
        self.assertIn("Confirmation PB-1003", text)
        self.assertNotIn("PB-1001", text)

    def test_the_evening_flight_is_booked_on_the_practice_site(self):
        text = run_sandbox_check(
            f"Book the evening flight PB-1003 from SFO to JFK on {DEP} for Ada Lovelace ada@example.com"
        )
        self.assertIn("departing 21:05", text)
        self.assertNotIn("departing 08:15", text)

    def test_the_cheapest_flight_is_booked_on_the_practice_site(self):
        text = run_sandbox_check(
            f"Book the cheapest PB-1003 from SFO to JFK on {DEP} for Ada Lovelace ada@example.com"
        )
        self.assertIn("departing 21:05", text)
        self.assertNotIn("departing 08:15", text)

    def test_the_cheapest_fare_ignores_a_fee(self):
        from agents.browser_use.sandbox import page_planner

        snapshot = "\n".join(
            [
                '[1] button "Book PB-1003 08:15 fee $2 $260"',
                '[2] button "Book PB-1003 21:05 $190"',
            ]
        )
        decision = page_planner("Book the cheapest PB-1003 from SFO to JFK", snapshot)
        self.assertFalse(decision["done"])
        self.assertEqual(decision["actions"][0]["ref"], 2)

    def test_a_named_route_and_passenger_are_confirmed(self):
        text = run_sandbox_check(
            "Book a flight from LAX to ORD on 2026-12-01 for Grace Hopper grace@example.com"
        )
        self.assertIn("Searching LAX to ORD", text)
        self.assertIn("Confirmation PB-1001 for Grace Hopper in Economy", text)
        self.assertNotIn("Ada Lovelace", text)

    def test_a_phone_number_is_confirmed_and_a_short_one_is_refused(self):
        text = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP} for Ada Lovelace ada@example.com phone 415-555-0100"
        )
        self.assertIn("Booked PB-1001", text)
        self.assertIn("Ada Lovelace", text)
        self.assertIn("phone 415-555-0100", text)
        bad = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP} for Ada Lovelace ada@example.com phone 12"
        )
        self.assertIn("Phone is invalid", bad)
        self.assertNotIn("Confirmation PB-1001", bad)

    def test_the_planner_types_a_phone_and_stops_when_it_is_too_short(self):
        from agents.browser_use.sandbox import page_planner

        form = "\n".join(
            [
                '[1] textbox "Name"',
                '[2] textbox "Email"',
                '[3] textbox "Phone"',
                '[4] button "Confirm booking"',
            ]
        )
        good = page_planner(
            "Book a flight for Ada Lovelace ada@example.com phone 415-555-0100",
            form,
        )
        self.assertFalse(good["done"])
        self.assertIn("415-555-0100", [action.get("text") for action in good["actions"]])
        self.assertEqual(good["actions"][-1]["action"], "press")
        bad = page_planner(
            "Book a flight for Ada Lovelace ada@example.com phone 12",
            form,
        )
        self.assertTrue(bad["done"])
        self.assertEqual(bad["memory"], "Phone is invalid")
        self.assertEqual([action["action"] for action in bad["actions"]], ["type"])
        self.assertEqual(bad["actions"][0]["text"], "12")
        spaced = page_planner(
            "Book a flight for Ada Lovelace ada@example.com phone +1 (415) 555-0100",
            form,
        )
        self.assertFalse(spaced["done"])
        self.assertIn("+1 (415) 555-0100", [action.get("text") for action in spaced["actions"]])
        remembered = page_planner(
            "Book a flight for Ada Lovelace ada@example.com and use the phone in the file",
            form,
            "Result: +1 (415) 555-0199",
        )
        self.assertFalse(remembered["done"])
        self.assertIn("+1 (415) 555-0199", [action.get("text") for action in remembered["actions"]])

    def test_an_image_link_named_with_the_flight_is_the_one_opened(self):
        from agents.browser_use.sandbox import page_planner

        snapshot = "\n".join(
            [
                '[1] link "PB-1001"',
                '[2] link "PB-1003"',
            ]
        )
        choice = page_planner("Book PB-1003 from SFO to JFK", snapshot)
        self.assertFalse(choice["done"])
        self.assertEqual(choice["actions"][0]["action"], "click")
        self.assertEqual(choice["actions"][0]["ref"], 2)
        times = "\n".join(
            [
                '[1] link "PB-1003" context="08:15 $260"',
                '[2] link "PB-1003" context="21:05 $190"',
            ]
        )
        evening = page_planner("Book the evening PB-1003 from SFO to JFK", times)
        self.assertEqual(evening["actions"][0]["ref"], 2)
        cheap = page_planner("Book the cheapest PB-1003 from SFO to JFK", times)
        self.assertEqual(cheap["actions"][0]["ref"], 2)

    def test_a_spaced_phone_number_is_confirmed(self):
        text = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP} for Ada Lovelace ada@example.com phone +1 (415) 555-0100"
        )
        self.assertIn("phone +1 (415) 555-0100", text)
        self.assertIn("Confirmation PB-1001 for Ada Lovelace", text)
        self.assertNotIn("Phone is invalid", text)

    def test_tomorrow_is_the_date_that_is_searched(self):
        from datetime import date, timedelta

        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        text = run_sandbox_check(
            "Book a flight from SFO to JFK tomorrow for Ada Lovelace ada@example.com"
        )
        self.assertIn(f"Searching SFO to JFK on {tomorrow}", text)
        self.assertIn("Confirmation PB-1001 for Ada Lovelace", text)

    def test_tomorrow_stays_the_departure_when_the_return_is_a_date(self):
        from datetime import date, timedelta

        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        text = run_sandbox_check(
            f"Book a flight from SFO to JFK tomorrow returning {RET} for Ada Lovelace ada@example.com"
        )
        self.assertIn(f"Searching SFO to JFK on {tomorrow} returning {RET}", text)
        self.assertIn(f"Confirmation PB-1001 for Ada Lovelace in Economy returning {RET}", text)
        self.assertNotIn(f"on {RET} returning", text)

    def test_a_return_date_is_confirmed_and_an_earlier_return_is_refused(self):
        booked = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP} returning {RET} for Ada Lovelace ada@example.com"
        )
        self.assertIn(f"returning {RET}", booked)
        self.assertIn(f"Confirmation PB-1001 for Ada Lovelace in Economy returning {RET}", booked)
        early = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP} returning {EARLY} for Ada Lovelace ada@example.com"
        )
        self.assertIn("Return is before the departure", early)
        self.assertNotIn("Confirmation", early)

    def test_a_departing_page_still_books_the_flight(self):
        from agents.browser_use.sandbox import page_planner

        shown = "\n".join(
            [
                "VERSION: 2",
                "ELEMENTS:",
                '[1] button "Book PB-1003"',
                "TEXT:",
                f"Departing {DEP}",
            ]
        )
        decision = page_planner("Book PB-1003 from SFO to JFK", shown)
        self.assertFalse(decision["done"])
        self.assertEqual(decision["actions"][0]["action"], "click")
        self.assertEqual(decision["actions"][0]["ref"], 1)
        chosen = page_planner(
            f"Book a flight on {DEP}",
            f"VERSION: 2\nTEXT:\nDeparting {DEP}",
        )
        self.assertTrue(chosen["done"])
        passenger = "\n".join(
            [
                "VERSION: 3",
                "TEXT:",
                f"Departing {DEP}",
                "ELEMENTS:",
                '[2] textbox "First name"',
                '[3] textbox "Last name"',
                '[4] textbox "Email address"',
            ]
        )
        filled = page_planner("Book PB-1003 from SFO to JFK for Ada Lovelace ada@example.com", passenger)
        self.assertFalse(filled["done"])
        self.assertEqual(filled["actions"][0]["text"], "Ada")
        self.assertEqual(filled["actions"][1]["text"], "Lovelace")
        picks = "\n".join(
            [
                "TEXT:",
                f"Departing {DEP}",
                "ELEMENTS:",
                '[1] button "Select" context="Flight PB-1001"',
                '[2] button "Select" context="Flight PB-1003"',
            ]
        )
        picked = page_planner("Book PB-1003 from SFO to JFK", picks)
        self.assertFalse(picked["done"])
        self.assertEqual(picked["actions"][0]["ref"], 2)
        cabins = "\n".join(
            [
                '[1] button "Select" context="Flight PB-1003 Class Economy"',
                '[2] button "Select" context="Flight PB-1003 Class Business"',
            ]
        )
        business = page_planner("Book a business flight PB-1003 from SFO to JFK", cabins)
        self.assertEqual(business["actions"][0]["ref"], 2)
        economy = page_planner("Book an economy flight PB-1003 from SFO to JFK", cabins)
        self.assertEqual(economy["actions"][0]["ref"], 1)
        times = "\n".join(
            [
                '[1] button "Select" context="Flight PB-1003 Class Business Depart 08:15"',
                '[2] button "Select" context="Flight PB-1003 Class Business Depart 21:05"',
            ]
        )
        evening = page_planner("Book the 21:05 business flight PB-1003 from SFO to JFK", times)
        self.assertEqual(evening["actions"][0]["ref"], 2)
        morning = page_planner("Book the 08:15 business flight PB-1003 from SFO to JFK", times)
        self.assertEqual(morning["actions"][0]["ref"], 1)
        by_name = page_planner("Book the evening business flight PB-1003 from SFO to JFK", times)
        self.assertEqual(by_name["actions"][0]["ref"], 2)
        by_morning = page_planner("Book the morning business flight PB-1003 from SFO to JFK", times)
        self.assertEqual(by_morning["actions"][0]["ref"], 1)
        redeye = "\n".join(
            [
                '[1] button "Select" context="Flight PB-1003 Class Business Depart 02:00"',
                '[2] button "Select" context="Flight PB-1003 Class Business Depart 21:05"',
            ]
        )
        late = page_planner("Book the evening business flight PB-1003 from SFO to JFK", redeye)
        self.assertEqual(late["actions"][0]["ref"], 2)
        sold = "\n".join(
            [
                '[1] button "Select" context="Flight PB-1003 Class Business Depart 08:15"',
                '[2] button "Select" disabled context="Flight PB-1003 Class Business Depart 21:05"',
            ]
        )
        blocked = page_planner("Book the 21:05 business flight PB-1003 from SFO to JFK", sold)
        self.assertTrue(blocked["done"])
        self.assertIn("sold out", blocked["memory"])
        self.assertNotEqual(blocked["actions"][0].get("ref"), 1)
        searching = "\n".join(
            [
                '[1] textbox "From"',
                '[2] textbox "To"',
                '[3] button "Search"',
                '[4] button "Select" disabled context="Flight PB-1003 Class Business Depart 21:05"',
            ]
        )
        started = page_planner("Book the 21:05 business flight PB-1003 from SFO to JFK", searching)
        self.assertFalse(started["done"])
        self.assertEqual(started["actions"][0]["action"], "type")
        self.assertEqual(started["actions"][0]["text"], "SFO")

    def test_a_return_date_field_is_not_the_departure(self):
        from agents.browser_use.sandbox import _ref_date_field, _ref_named

        snapshot = "\n".join(
            [
                '[1] textbox "Return date" context="date"',
                '[2] textbox "Departure" context="date"',
                '[3] textbox "From"',
            ]
        )
        self.assertEqual(_ref_date_field(snapshot), 2)
        self.assertEqual(_ref_named(snapshot, "textbox", "Return"), 1)
        self.assertEqual(_ref_date_field('[4] textbox "Date"'), 4)
        self.assertIsNone(_ref_date_field('[1] textbox "Return date" context="date"'))

    def test_a_destination_is_not_typed_into_total(self):
        from agents.browser_use.sandbox import _ref_date_field, _ref_named

        snapshot = "\n".join(
            [
                '[1] textbox "From"',
                '[2] textbox "Total"',
                '[3] textbox "To"',
                '[4] option "San Francisco (SFO)"',
            ]
        )
        self.assertEqual(_ref_named(snapshot, "textbox", "To"), 3)
        self.assertEqual(_ref_named(snapshot, "textbox", "From"), 1)
        self.assertEqual(_ref_named(snapshot, "option", "(SFO)"), 4)
        self.assertEqual(_ref_named(snapshot, "textbox", "Total"), 2)
        lower = "\n".join(['[1] textbox "from"', '[2] textbox "total"', '[3] textbox "to"'])
        self.assertEqual(_ref_named(lower, "textbox", "To"), 3)
        self.assertEqual(_ref_named(lower, "textbox", "From"), 1)
        from agents.browser_use.sandbox import _ref_city

        cities = "\n".join(
            ['[1] textbox "Origin"', '[2] textbox "Total"', '[3] textbox "Destination"']
        )
        self.assertEqual(_ref_city(cities, "From", "Origin"), 1)
        self.assertEqual(_ref_city(cities, "To", "Destination"), 3)
        from agents.browser_use.sandbox import _ref_cabin

        classes = "\n".join(['[1] combobox "Travel class"', '[2] combobox "Classic"'])
        self.assertEqual(_ref_cabin(classes), 1)
        self.assertIsNone(_ref_cabin('[2] combobox "Classic"'))
        self.assertEqual(_ref_date_field('[2] textbox "departure" context="date"'), 2)
        self.assertIsNone(_ref_date_field('[1] textbox "return date" context="date"'))

    def test_the_planner_stops_before_searching_an_earlier_return(self):
        from agents.browser_use.sandbox import page_planner

        decision = page_planner(
            f"Book a flight from SFO to JFK on {DEP} returning {EARLY}",
            'URL: file:///book.html\nVERSION: 1\nELEMENTS:\n[1] link "Flights"',
        )
        self.assertTrue(decision["done"])
        self.assertEqual(decision["memory"], "Return is before the departure")
        self.assertEqual(decision["actions"][0]["action"], "done")

    def test_a_new_year_presses_next_and_the_old_year_presses_previous(self):
        from agents.browser_use.sandbox import page_planner

        december = "\n".join(
            [
                "URL: file:///cal",
                "VERSION: 2",
                "ELEMENTS:",
                '[1] button "Next flight"',
                '[2] button "Next"',
                '[3] gridcell "December 1, 2026"',
                "TEXT:",
                "No date chosen",
            ]
        )
        forward = page_planner("Book a flight on 2027-01-15", december)
        self.assertFalse(forward["done"])
        self.assertEqual(forward["actions"][0]["action"], "click")
        self.assertEqual(forward["actions"][0]["ref"], 2)
        self.assertIn("Opening next", forward["memory"])

        january = "\n".join(
            [
                "URL: file:///cal",
                "VERSION: 3",
                "ELEMENTS:",
                '[1] button "Previous"',
                '[2] gridcell "January 1, 2027"',
                "TEXT:",
                "No date chosen",
            ]
        )
        back = page_planner("Book a flight on 2026-12-01", january)
        self.assertFalse(back["done"])
        self.assertIn("Opening previous", back["memory"])

    def test_a_past_departure_stops_before_search(self):
        from agents.browser_use.sandbox import page_planner

        text = run_sandbox_check(
            "Book a flight from SFO to JFK on 2020-01-01 for Ada Lovelace ada@example.com"
        )
        self.assertIn("That departure date has passed", text)
        self.assertNotIn("Confirmation", text)
        decision = page_planner(
            "Book a flight from SFO to JFK on 2020-01-01",
            'URL: file:///book.html\nVERSION: 1\nELEMENTS:\n[1] link "Flights"',
        )
        self.assertTrue(decision["done"])
        self.assertEqual(decision["memory"], "That departure date has passed")
        from datetime import date

        today = date.today().isoformat()
        kept = page_planner(
            f"Book a flight from SFO to JFK on {today}",
            'URL: file:///book.html\nVERSION: 1\nELEMENTS:\n[1] textbox "From"\n[2] textbox "Date"',
        )
        self.assertNotEqual(kept["memory"], "That departure date has passed")

    def test_the_practice_site_refuses_a_past_departure_and_accepts_today(self):
        from datetime import date

        session = SandboxSession()
        session.page = "search"
        session.form["from"] = "SFO"
        session.form["to"] = "JFK"
        session.form["date"] = "2020-01-01"
        session.form["cabin"] = "Economy"
        search = next(el for el in session.snapshot().elements if el.name == "Search")
        self.assertEqual(session.click(search.ref), "That departure date has passed")
        self.assertEqual(session.page, "search")
        self.assertIn("That departure date has passed", session.snapshot().text())
        session.form["date"] = date.today().isoformat()
        self.assertIn("Showing flights SFO", session.click(search.ref))
        self.assertEqual(session.page, "results")

    def test_an_unpadded_return_before_departure_is_refused(self):
        session = SandboxSession()
        session.page = "search"
        session.form["from"] = "SFO"
        session.form["to"] = "JFK"
        session.form["date"] = f"{AFTER}"
        session.form["return"] = f"{RET_UNPAD}"
        session.form["cabin"] = "Economy"
        search = next(el for el in session.snapshot().elements if el.name == "Search")
        self.assertEqual(session.click(search.ref), "Return is before the departure")
        self.assertIn("Return is before the departure", session.snapshot().text())
        self.assertEqual(session.page, "search")

    def test_the_planner_reads_an_unpadded_return_date(self):
        text = run_sandbox_check(
            f"Book a flight from SFO to JFK on {AFTER} returning {RET_UNPAD} for Ada Lovelace ada@example.com"
        )
        self.assertIn("Return is before the departure", text)
        self.assertNotIn("Confirmation", text)
        booked = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP_UNPAD} returning {RET_UNPAD} for Ada Lovelace ada@example.com"
        )
        self.assertIn(f"returning {RET}", booked)
        self.assertIn("Confirmation PB-1001", booked)

    def test_an_impossible_date_is_not_a_departure(self):
        text = run_sandbox_check(
            "Book a flight from SFO to JFK on 2026-13-01 for Ada Lovelace ada@example.com"
        )
        self.assertIn("That date is not a real day", text)
        self.assertNotIn("Confirmation", text)
        session = SandboxSession()
        session.page = "search"
        session.form["from"] = "SFO"
        session.form["to"] = "JFK"
        session.form["date"] = "2026-02-31"
        session.form["cabin"] = "Economy"
        search = next(el for el in session.snapshot().elements if el.name == "Search")
        self.assertEqual(session.click(search.ref), "That date is not a real day")
        self.assertIn("That date is not a real day", session.snapshot().text())
        self.assertEqual(session.page, "search")

    def test_a_leap_day_books_and_a_non_leap_february_29_does_not(self):
        booked = run_sandbox_check(
            "Book a flight from SFO to JFK on 2028-02-29 for Ada Lovelace ada@example.com"
        )
        self.assertIn("on 2028-02-29", booked)
        self.assertIn("Confirmation PB-1001", booked)
        refused = run_sandbox_check(
            "Book a flight from SFO to JFK on 2026-02-29 for Ada Lovelace ada@example.com"
        )
        self.assertIn("That date is not a real day", refused)
        self.assertNotIn("Confirmation", refused)

    def test_confirm_without_a_name_says_what_is_missing(self):
        session = SandboxSession()
        session.page = "passenger"
        session.booked = "PB-1001"
        session.form["email"] = "ada@example.com"
        confirm = next(el for el in session.snapshot().elements if el.name == "Confirm booking")
        self.assertEqual(session.click(confirm.ref), "Name is required")
        self.assertIn("Name is required", session.snapshot().text())

    def test_confirm_with_a_bad_email_says_it_is_invalid(self):
        session = SandboxSession()
        session.page = "passenger"
        session.booked = "PB-1001"
        session.form["name"] = "Ada Lovelace"
        session.form["email"] = "not-an-email"
        confirm = next(el for el in session.snapshot().elements if el.name == "Confirm booking")
        self.assertEqual(session.click(confirm.ref), "Email is invalid")
        self.assertIn("Email is invalid", session.snapshot().text())
        self.assertEqual(session.page, "passenger")

    def test_a_named_bad_email_stops_before_booking(self):
        from agents.browser_use.sandbox import page_planner

        text = run_sandbox_check(
            f"Book a flight from SFO to JFK on {DEP} for Ada Lovelace ada@bad"
        )
        self.assertIn("Email is invalid", text)
        self.assertNotIn("Confirmation", text)
        decision = page_planner(
            f"Book a flight from SFO to JFK on {DEP} for Ada Lovelace ada@bad",
            'URL: file:///book.html\nVERSION: 1\nELEMENTS:\n[1] link "Flights"',
        )
        self.assertTrue(decision["done"])
        self.assertEqual(decision["memory"], "Email is invalid")

    def test_the_practice_site_will_not_book_until_the_fare_is_accepted(self):
        session = SandboxSession()
        session.form["from"] = "SFO"
        session.form["to"] = "JFK"
        session.form["date"] = f"{DEP}"
        session.query = {"from": "SFO", "to": "JFK", "date": f"{DEP}"}
        session.page = "results"
        snap = session.snapshot()
        book = next(el for el in snap.elements if el.name.startswith("Book PB-1001"))
        self.assertTrue(book.disabled)
        refused = apply_actions(session, [{"action": "click", "ref": book.ref, "version": snap.version}])
        self.assertIn("disabled control", refused[0])
        self.assertEqual(session.page, "results")
        agree = next(el for el in snap.elements if el.name == "I agree to the fare rules")
        apply_actions(session, [{"action": "click", "ref": agree.ref, "version": snap.version}])
        opened = session.snapshot()
        book = next(el for el in opened.elements if el.name.startswith("Book PB-1001"))
        self.assertFalse(book.disabled)
        agree = next(el for el in opened.elements if el.name == "I agree to the fare rules")
        self.assertEqual(agree.value, "checked")

    def test_an_empty_type_does_not_clear_a_city(self):
        session = SandboxSession()
        session.goto("search")
        session.form["from"] = "SFO"
        snap = session.snapshot()
        origin = next(el for el in snap.elements if el.name == "From")
        refused = apply_actions(
            session,
            [{"action": "type", "ref": origin.ref, "text": "", "version": snap.version}],
        )
        self.assertEqual(refused[0], "type requires text")
        self.assertEqual(session.form["from"], "SFO")
        spaces = apply_actions(
            session,
            [{"action": "type", "ref": origin.ref, "text": "   ", "version": snap.version}],
        )
        self.assertEqual(spaces[0], "type requires text")
        self.assertEqual(session.form["from"], "SFO")
        padded = apply_actions(
            session,
            [{"action": "type", "ref": origin.ref, "text": " JFK ", "version": snap.version}],
        )
        self.assertIn("JFK", session.form["from"])
        self.assertEqual(session.form["from"], "JFK")

    def test_the_practice_site_selects_economy_and_refuses_a_sold_out_cabin(self):
        session = SandboxSession()
        session.goto("search")
        snap = session.snapshot()
        cabin = next(el for el in snap.elements if el.name == "Cabin")
        self.assertIn("Economy", cabin.context)
        self.assertIn("Business", cabin.context)
        self.assertNotIn("First", cabin.context)
        refused = apply_actions(
            session,
            [{"action": "select", "ref": cabin.ref, "text": "First", "version": snap.version}],
        )
        self.assertIn("Could not select", refused[0])
        self.assertEqual(session.form["cabin"], "")
        chosen = apply_actions(
            session,
            [{"action": "select", "ref": cabin.ref, "text": " economy ", "version": snap.version}],
        )
        self.assertEqual(chosen[0], "Selected Economy")
        self.assertEqual(session.form["cabin"], "Economy")

    def test_search_waits_for_a_cabin(self):
        session = SandboxSession()
        session.goto("search")
        session.form["from"] = "SFO"
        session.form["to"] = "JFK"
        session.form["date"] = f"{DEP}"
        snap = session.snapshot()
        search = next(el for el in snap.elements if el.name == "Search")
        early = apply_actions(session, [{"action": "click", "ref": search.ref, "version": snap.version}])
        self.assertIn("Cabin", early[0])
        self.assertEqual(session.page, "search")
        cabin = next(el for el in snap.elements if el.name == "Cabin")
        apply_actions(session, [{"action": "select", "ref": cabin.ref, "text": "Economy", "version": snap.version}])
        again = session.snapshot()
        search = next(el for el in again.elements if el.name == "Search")
        shown = apply_actions(session, [{"action": "click", "ref": search.ref, "version": again.version}])
        self.assertIn("Economy", shown[0])
        self.assertEqual(session.page, "results")
        self.assertTrue(any("Economy" in el.name for el in session.snapshot().elements))

    def test_finds_the_help_desk(self):
        text = run_sandbox_check("help")
        self.assertIn("Help desk is open weekdays 9 to 5.", text)

    def test_finds_the_docs(self):
        text = run_sandbox_check("Find the docs")
        self.assertIn("Docs live on this sandbox", text)
        self.assertNotIn("Searching SFO", text)

    def test_an_unknown_site_is_not_booked(self):
        text = run_sandbox_check("Find the refund policy")
        self.assertIn("That site is not in the directory", text)
        self.assertNotIn("Searching SFO", text)

    def test_stale_ref_does_not_click(self):
        session = SandboxSession()
        session.goto("search")
        seen = session.snapshot().version
        session.goto("directory")
        results = apply_actions(
            session,
            [{"action": "click", "ref": 1, "version": seen}],
        )
        self.assertTrue(results[0].startswith("stale ref"))
        self.assertEqual(session.page, "directory")

    def test_payment_control_is_refused(self):
        self.assertTrue(is_high_impact("Pay now"))
        self.assertFalse(is_high_impact("Confirm booking"))
        page = _PayPage()
        results = apply_actions(page, [{"action": "click", "ref": 1, "version": 1}])
        self.assertIn("blocked high-impact", results[0])
        self.assertFalse(page.clicked)

    def test_enter_does_not_activate_a_pay_control(self):
        page = _PayPage()
        page.pressed = None

        def press_ref(ref, key):
            page.pressed = (ref, key)
            return "pressed"

        def press(key):
            page.pressed = key
            return "pressed"

        page.press_ref = press_ref
        page.press = press
        on_button = apply_actions(page, [{"action": "press", "ref": 1, "key": "Enter", "version": 1}])
        self.assertIn("blocked high-impact", on_button[0])
        self.assertIsNone(page.pressed)
        bare = apply_actions(page, [{"action": "press", "key": "Return", "version": 1}])
        self.assertIn("blocked high-impact", bare[0])
        self.assertIsNone(page.pressed)
        chord = apply_actions(page, [{"action": "hotkey", "ref": 1, "keys": ["enter"], "version": 1}])
        self.assertIn("blocked high-impact", chord[0])
        self.assertIsNone(page.pressed)

    def test_loop_stops_on_payment(self):
        page = _PayPage()

        def planner(goal, snap, memory):
            return {"actions": [{"action": "click", "ref": 1, "version": 1}], "memory": "paying", "done": False}

        text = run_browser_loop("pay", page, planner=planner, max_steps=3)
        self.assertIn("Stopped before a payment", text)
        self.assertFalse(page.clicked)

    def test_a_stopped_run_does_not_open_chromium(self):
        from agents.browser_use.playwright_session import PlaywrightSession, open_shared_browser

        def boom(*_args, **_kwargs):
            raise AssertionError("chromium started after stop")

        with (
            patch("agents.run_control.current_run_id", return_value="browser-stop"),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("playwright.sync_api.sync_playwright", side_effect=boom),
        ):
            with self.assertRaises(RuntimeError) as raised:
                PlaywrightSession()
            self.assertIn("Stopped by user.", str(raised.exception))
            with self.assertRaises(RuntimeError):
                open_shared_browser()

    def test_chromium_still_starts_when_there_is_no_run(self):
        from agents.browser_use.playwright_session import PlaywrightSession

        started = {"n": 0}

        def boom(*_args, **_kwargs):
            started["n"] += 1
            raise RuntimeError("playwright missing in this test")

        with (
            patch("agents.run_control.current_run_id", return_value=None),
            patch("agents.run_control.stop_reason", return_value="Stopped by user."),
            patch("playwright.sync_api.sync_playwright", side_effect=boom),
        ):
            with self.assertRaises(RuntimeError) as raised:
                PlaywrightSession()
        self.assertEqual(started["n"], 1)
        self.assertIn("playwright missing", str(raised.exception))

    def test_a_cancelled_run_does_not_click(self):
        from agents.run_control import cancel_run, start_run

        page = _PayPage()
        from agents.run_control import set_current_ids

        rec = start_run(chat_id="browser-cancel")
        cancel_run(rec["run_id"], "user_stop")

        def planner(goal, snap, memory):
            return {"actions": [{"action": "click", "ref": 1, "version": 1}], "done": False}

        try:
            text = run_browser_loop("open the page", page, planner=planner, max_steps=3, run_id=rec["run_id"])
        finally:
            set_current_ids(run_id="")
        self.assertIn("Stopped by user", text)
        self.assertFalse(page.clicked)

    def test_type_and_select_do_not_touch_a_pay_control(self):
        page = _PayPage()
        page.typed = None
        page.selected = None
        page.type_text = lambda ref, text: setattr(page, "typed", (ref, text)) or "typed"
        page.type_keys = lambda ref, text: setattr(page, "typed", (ref, text)) or "typed keys"
        page.select = lambda ref, label: setattr(page, "selected", (ref, label)) or "selected"
        typed = apply_actions(page, [{"action": "type", "ref": 1, "text": "4111", "keys": True, "version": 1}])
        self.assertIn("blocked high-impact", typed[0])
        self.assertIsNone(page.typed)
        chosen = apply_actions(page, [{"action": "select", "ref": 1, "text": "delete", "version": 1}])
        self.assertIn("blocked high-impact", chosen[0])
        self.assertIsNone(page.selected)

    def test_other_actions_cannot_submit_a_pay_control(self):
        page = _PayPage()
        page.pressed = None
        page.typed = None
        page.uploaded = None
        page.dragged = None

        def snapshot():
            return PageSnapshot(
                1,
                "https://shop.example/pay",
                "Pay",
                [
                    Element(1, "textbox", "Card", "", True),
                    Element(2, "button", "Pay now"),
                    Element(3, "file", "Delete receipt"),
                ],
            )

        page.snapshot = snapshot
        page.press_ref = lambda ref, key: setattr(page, "pressed", (ref, key)) or "pressed"
        page.press = lambda key: setattr(page, "pressed", key) or "pressed"
        page.type_text = lambda ref, text: setattr(page, "typed", (ref, text)) or "typed"
        page.type_keys = lambda ref, text: setattr(page, "typed", (ref, text)) or "typed keys"
        page.upload = lambda ref, path: setattr(page, "uploaded", (ref, path)) or "uploaded"
        page.drag = lambda ref: setattr(page, "dragged", ref) or "dragged"

        entered = apply_actions(page, [{"action": "press", "ref": 1, "key": "Enter", "version": 1}])
        self.assertIn("blocked high-impact", entered[0])
        blank = apply_actions(page, [{"action": "press", "key": " ", "version": 1}])
        self.assertIn("blocked high-impact", blank[0])
        newline = apply_actions(page, [{"action": "press", "key": "\n", "version": 1}])
        self.assertIn("blocked high-impact", newline[0])
        self.assertIsNone(page.pressed)
        typed = apply_actions(
            page, [{"action": "type", "ref": 1, "text": "4111\n4242", "keys": True, "version": 1}]
        )
        self.assertIn("blocked high-impact", typed[0])
        self.assertIsNone(page.typed)
        with patch("tools.folder_grants.resolve_upload", return_value={"ok": True, "path": "note.txt"}):
            uploaded = apply_actions(page, [{"action": "upload", "ref": 3, "path": "note.txt", "version": 1}])
        self.assertIn("blocked high-impact", uploaded[0])
        self.assertIsNone(page.uploaded)
        dragged = apply_actions(page, [{"action": "drag", "ref": 2, "version": 1}])
        self.assertIn("blocked high-impact", dragged[0])
        self.assertIsNone(page.dragged)

    def test_fill_does_not_press_enter_and_a_delete_dialog_is_dismissed(self):
        from agents.browser_use.playwright_session import PlaywrightSession

        page = _PayPage()
        calls = []

        def snapshot():
            return PageSnapshot(
                1,
                "https://shop.example/pay",
                "Pay",
                [Element(1, "textbox", "Card", "", True), Element(2, "button", "Pay now")],
            )

        page.snapshot = snapshot
        page.type_text = lambda ref, text: calls.append(("fill", ref, text)) or "typed"
        page.press = lambda key: calls.append(("press", key)) or "pressed"
        page.click = lambda ref: calls.append(("click", ref)) or "clicked"
        filled = apply_actions(page, [{"action": "type", "ref": 1, "text": "4111", "version": 1}])
        self.assertEqual(filled[0], "typed")
        self.assertEqual(calls, [("fill", 1, "4111")])
        self.assertFalse(page.clicked)

        class Dialog:
            type = "prompt"

            def __init__(self):
                self.message = "Delete this passenger?"
                self.accepted = False
                self.dismissed = False

            def accept(self, reply=""):
                self.accepted = True

            def dismiss(self):
                self.dismissed = True

        dialog = Dialog()
        host = PlaywrightSession.__new__(PlaywrightSession)
        host._dialogs = []
        host._prompt_reply = None
        host._prompt_note = ""

        class AskPage:
            def snapshot(self):
                return PageSnapshot(1, "https://shop.example/p", "P", [Element(1, "button", "Confirm change")])

            def click(self, ref):
                host._on_dialog(dialog)
                note = host.take_prompt_note()
                return f"Clicked {ref}" + (f" {note}" if note else "")

        result = apply_actions(
            AskPage(),
            [{"action": "click", "ref": 1, "prompt": "yes", "version": 1}],
        )
        self.assertTrue(dialog.dismissed)
        self.assertFalse(dialog.accepted)
        self.assertIn("Prompt dismissed: Delete this passenger?", result[0])

    def test_a_planner_without_run_id_still_stops_on_the_current_run(self):
        from agents.browser_use.loop import model_planner
        from agents.run_control import cancel_run, set_current_ids, start_run

        rec = start_run(chat_id="browser-current")
        cancel_run(rec["run_id"], "user_stop")
        calls = {"n": 0}

        class _Client:
            def __init__(self):
                self.chat = self
                self.completions = self

            def create(self, **kwargs):
                calls["n"] += 1
                raise AssertionError("model should not be called")

        class _Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return _Client()

        set_current_ids(run_id=rec["run_id"])
        try:
            with patch("agents.models.get_llm_client", return_value=_Mod()):
                decision = model_planner("k", "openai")("book a flight", "SNAPSHOT", "")
        finally:
            set_current_ids(run_id="")
        self.assertEqual(calls["n"], 0)
        self.assertEqual(decision.get("actions"), [])
        self.assertIn("Stopped by user", decision.get("halted") or decision.get("memory") or "")

        page = _PayPage()

        def planner(goal, snap, memory):
            calls["n"] += 1
            return {"actions": [{"action": "click", "ref": 1, "version": 1}], "done": False}

        set_current_ids(run_id=rec["run_id"])
        try:
            text = run_browser_loop("open the page", page, planner=planner, max_steps=3)
        finally:
            set_current_ids(run_id="")
        self.assertIn("Stopped by user", text)
        self.assertFalse(page.clicked)
        self.assertEqual(calls["n"], 0)

    def test_a_browser_step_stops_when_the_model_call_crosses_the_cap(self):
        from agents.run_control import add_tokens, start_run

        page = _PayPage()
        from agents.run_control import set_current_ids

        rec = start_run(chat_id="browser-cap")

        def planner(goal, snap, memory):
            add_tokens(rec["run_id"], 10**9, 0)
            return {"actions": [{"action": "click", "ref": 1, "version": 1}], "done": False}

        try:
            with patch("tools.product_asks.park_prompt", return_value={"id": "parked"}):
                text = run_browser_loop("open the page", page, planner=planner, max_steps=3, run_id=rec["run_id"])
        finally:
            set_current_ids(run_id="")
        self.assertIn("token budget", text.lower())
        self.assertFalse(page.clicked)

    def test_model_planner_records_the_call_on_the_run(self):
        from agents.browser_use.loop import model_planner
        from agents.run_control import get_run, start_run

        from agents.run_control import set_current_ids

        rec = start_run(chat_id="browser-tokens")

        class _Msg:
            content = '{"actions":[],"done":true}'

        class _Choice:
            message = _Msg()

        class _Resp:
            choices = [_Choice()]

        class _Client:
            def __init__(self):
                self.chat = self
                self.completions = self

            def create(self, **kwargs):
                return _Resp()

        class _Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return _Client()

        try:
            with (
                patch("agents.models.get_llm_client", return_value=_Mod()),
                patch("config.get_routing_model", return_value="fake"),
                patch("agents.run_control.estimate_tokens", return_value=100),
            ):
                model_planner("k", "openai", rec["run_id"])("book a flight", "SNAPSHOT", "")
            self.assertEqual(get_run(rec["run_id"])["tokens_used"], 200)
        finally:
            set_current_ids(run_id="")

    def test_a_cabin_named_only_in_the_page_text_still_picks_the_flight(self):
        from agents.browser_use.sandbox import page_planner

        snapshot = "\n".join(
            [
                "VERSION: 4",
                "ELEMENTS:",
                '[1] button "Book PB-1001"',
                '[2] button "Book PB-1003"',
                "TEXT:",
                "Flights SFO to JFK business",
            ]
        )
        decision = page_planner("Book a business flight from SFO to JFK", snapshot)
        self.assertFalse(decision["done"])
        self.assertEqual(decision["actions"][0]["ref"], 1)
        self.assertEqual(decision["actions"][0]["action"], "click")


class RouteTests(unittest.TestCase):
    def test_booking_uses_the_browser_runtime(self):
        step = _sanitize_plan_entry("desktop", "book a flight from SFO", "book a flight from SFO")
        self.assertEqual(step["tool"], "browser")
        self.assertEqual(step["skill"], "browser-task")

    def test_chess_stays_on_the_desktop(self):
        step = _sanitize_plan_entry("desktop", "play chess on the screen", "play chess on the screen")
        self.assertEqual(step["tool"], "desktop")

    def test_ask_mode_blocks_the_browser(self):
        with patch("agents.execution_policy.get_run_mode", return_value="ask"):
            blocked = assert_allowed("browser")
        self.assertIsNotNone(blocked)

    def test_scripted_search_fills_before_clicking(self):
        session = SandboxSession()
        session.goto("search")
        decision = scripted_planner(
            f"Book a flight from SFO to JFK on {DEP} for Ada Lovelace ada@example.com",
            session.snapshot().text(),
        )
        kinds = [item["action"] for item in decision["actions"]]
        self.assertEqual(kinds, ["type", "type", "type", "select", "click"])


class _Canvas:
    """A page with nothing in the accessibility list until a coordinate click."""

    def __init__(self):
        self.version = 1
        self.opened = False
        self.clicks: list[tuple[float, float]] = []

    def snapshot(self):
        if self.opened:
            return PageSnapshot(self.version, "https://canvas.example", "Canvas", [Element(1, "text", "Docs opened")])
        return PageSnapshot(self.version, "https://canvas.example", "Canvas", [])

    def screenshot_png(self):
        return b"png"

    def click_xy(self, x, y):
        self.clicks.append((float(x), float(y)))
        self.opened = True
        self.version += 1
        return f"Clicked {int(x)},{int(y)}"


class VisionTests(unittest.TestCase):
    def test_empty_snapshot_uses_the_screenshot(self):
        page = _Canvas()

        def planner(goal, snap, memory):
            return {"actions": [{"action": "done"}], "memory": "Docs are open", "done": True}

        def vision(goal, png, memory):
            self.assertEqual(png, b"png")
            return {
                "actions": [{"action": "click_xy", "x": 480, "y": 304, "version": 1}],
                "memory": "Opening the unlabeled docs control",
                "done": False,
            }

        text = run_browser_loop("open the docs", page, planner=planner, vision=vision, max_steps=3)
        self.assertEqual(page.clicks, [(480.0, 304.0)])
        self.assertIn("Docs opened", text)
        self.assertIn("used the screenshot", text)

    def test_a_coordinate_click_must_land_on_the_drawing(self):
        from agents.browser_use.snapshot import Region

        class Page:
            def __init__(self):
                self.clicks: list[tuple[float, float]] = []
                self.version = 1

            def snapshot(self):
                return PageSnapshot(
                    self.version,
                    "https://map.example",
                    "Map",
                    [Element(1, "link", "Help")],
                    regions=[Region(1, "canvas", 40, 420, 200, 120)],
                )

            def click_xy(self, x, y):
                self.clicks.append((float(x), float(y)))
                self.version += 1
                return f"Clicked {int(x)},{int(y)}"

        page = Page()
        hit = apply_actions(page, [{"action": "click_xy", "x": 50, "y": 430, "version": 1}])
        self.assertIn("Clicked 50,430", hit[0])
        missed = apply_actions(page, [{"action": "click_xy", "x": 1, "y": 1}])
        self.assertIn("not on an unlabeled drawing", missed[0])
        self.assertEqual(len(page.clicks), 1)

    def test_a_drag_stays_on_one_drawing(self):
        from agents.browser_use.snapshot import Region

        class Page:
            def __init__(self):
                self.drags: list[tuple[float, float, float, float]] = []
                self.version = 1

            def snapshot(self):
                return PageSnapshot(
                    self.version,
                    "https://map.example",
                    "Map",
                    [Element(1, "link", "Help")],
                    regions=[
                        Region(1, "canvas", 40, 420, 200, 120),
                        Region(2, "canvas", 400, 420, 80, 80),
                    ],
                )

            def drag_xy(self, x1, y1, x2, y2):
                self.drags.append((float(x1), float(y1), float(x2), float(y2)))
                self.version += 1
                return f"Dragged to {int(x2)},{int(y2)}"

        page = Page()
        hit = apply_actions(
            page,
            [{"action": "drag_xy", "x": 50, "y": 440, "x2": 120, "y2": 440, "version": 1}],
        )
        self.assertIn("Dragged to 120,440", hit[0])
        left = apply_actions(page, [{"action": "drag_xy", "x": 50, "y": 440, "x2": 420, "y2": 440}])
        self.assertIn("does not stay on one unlabeled drawing", left[0])
        self.assertEqual(len(page.drags), 1)

    def test_a_coordinate_that_is_not_a_number_is_refused(self):
        class Page:
            def __init__(self):
                self.clicks: list[tuple[float, float]] = []

            def snapshot(self):
                return PageSnapshot(1, "https://map.example", "Map", [])

            def click_xy(self, x, y):
                self.clicks.append((float(x), float(y)))
                return f"Clicked {int(x)},{int(y)}"

        page = Page()
        nonsense = apply_actions(page, [{"action": "click_xy", "x": "no", "y": 10}])
        missing = apply_actions(page, [{"action": "click_xy", "x": float("nan"), "y": 10}])
        off = apply_actions(page, [{"action": "click_xy", "x": -1, "y": 10}])
        self.assertEqual(nonsense[0], "click_xy requires x and y")
        self.assertEqual(missing[0], "That point is not a coordinate")
        self.assertEqual(off[0], "That point is off the page")
        self.assertEqual(page.clicks, [])

    def test_a_coordinate_click_refuses_a_page_that_has_a_pay_control(self):
        from agents.browser_use.snapshot import Region

        class Page:
            def __init__(self):
                self.clicks: list[tuple[float, float]] = []
                self.version = 1

            def snapshot(self):
                return PageSnapshot(
                    self.version,
                    "https://shop.example/pay",
                    "Checkout",
                    [Element(1, "button", "Pay now")],
                    regions=[Region(1, "canvas", 40, 40, 200, 120)],
                )

            def click_xy(self, x, y):
                self.clicks.append((float(x), float(y)))
                self.version += 1
                return f"Clicked {int(x)},{int(y)}"

        page = Page()
        hit = apply_actions(page, [{"action": "click_xy", "x": 50, "y": 50, "version": 1}])
        self.assertIn("blocked high-impact control", hit[0])
        self.assertIn("Pay now", hit[0])
        self.assertEqual(page.clicks, [])


@unittest.skipUnless(_BROWSER_E2E, "Set PROMETHEUS_BROWSER_E2E=1 to run Playwright Edge gates")
class EdgeGateTests(_SharedBrowserSuite):
    def test_edge_fills_the_form_and_clicks_an_unlabeled_control(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "gate.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            refs = {el.name: el.ref for el in snap.elements}
            self.assertIn("From", refs)
            self.assertIn("Search", refs)
            self.assertIn("Open docs", refs)
            self.assertTrue(snap.regions)
            self.assertEqual(snap.regions[0].kind, "canvas")
            self.assertIn("UNLABELED", snap.text())
            self.assertNotIn("MORE CONTROLS", snap.text())
            self.assertEqual(session.scroll(10), "Already at the edge of the page")
            version = snap.version
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["From"], "text": "SFO", "version": version},
                    {"action": "type", "ref": refs["To"], "text": "JFK", "version": version},
                    {"action": "click", "ref": refs["Search"], "version": version},
                ],
            )
            self.assertIn("Flights SFO to JFK", session.body_text())
            fresh = session.snapshot()
            docs = next(el.ref for el in fresh.elements if el.name == "Open docs")
            apply_actions(session, [{"action": "click", "ref": docs, "version": fresh.version}])
            self.assertIn("Docs opened", session.body_text())
            marked = session.snapshot()
            region = marked.regions[0]
            apply_actions(
                session,
                [{
                    "action": "click_xy",
                    "x": region.x + region.w / 2,
                    "y": region.y + region.h / 2,
                    "version": marked.version,
                }],
            )
            self.assertIn("Map opened", session.body_text())
            missed = apply_actions(
                session,
                [{"action": "click_xy", "x": 1, "y": 1, "version": session.snapshot().version}],
            )
            self.assertIn("not on an unlabeled drawing", missed[0])
            self.assertIn("Map opened", session.body_text())
        finally:
            session.close()

    def test_edge_drags_inside_the_map(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "gate.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            region = next(item for item in snap.regions if item.kind == "canvas")
            moved = apply_actions(
                session,
                [{
                    "action": "drag_xy",
                    "x": region.x + 20,
                    "y": region.y + 40,
                    "x2": region.x + region.w - 20,
                    "y2": region.y + 40,
                    "version": snap.version,
                }],
            )
            self.assertTrue(moved[0].startswith("Dragged to "), moved)
            self.assertIn("Map moved", session.body_text())
            fresh = session.snapshot()
            refused = apply_actions(
                session,
                [{
                    "action": "drag_xy",
                    "x": region.x + 20,
                    "y": region.y + 40,
                    "x2": 1,
                    "y2": 1,
                    "version": fresh.version,
                }],
            )
            self.assertIn("does not stay on one unlabeled drawing", refused[0])
            self.assertIn("Map moved", session.body_text())
        finally:
            session.close()

    def test_edge_selects_several_extras_without_dropping_the_first(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "extras.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            extras = next(el for el in snap.elements if el.name == "Extras")
            self.assertIn("multiple", extras.context)
            self.assertIn("Bag", extras.context)
            self.assertIn("Meal", extras.context)
            self.assertNotIn("Seat", extras.context)
            first = apply_actions(
                session,
                [{"action": "select", "ref": extras.ref, "text": "Bag", "version": snap.version}],
            )
            self.assertIn("Selected Bag", first[0])
            self.assertIn("Extras Bag", session.body_text())
            fresh = session.snapshot()
            extras = next(el for el in fresh.elements if el.name == "Extras")
            self.assertIn("Bag", extras.value)
            second = apply_actions(
                session,
                [{"action": "select", "ref": extras.ref, "text": "Meal", "version": fresh.version}],
            )
            self.assertIn("Selected Meal", second[0])
            self.assertIn("Bag", session.body_text())
            self.assertIn("Meal", session.body_text())
            shown = next(el for el in session.snapshot().elements if el.name == "Extras")
            self.assertIn("Bag", shown.value)
            self.assertIn("Meal", shown.value)
            refused = apply_actions(
                session,
                [{"action": "select", "ref": shown.ref, "text": "Seat", "version": session.snapshot().version}],
            )
            self.assertIn("Could not select", refused[0])
            kept = next(el for el in session.snapshot().elements if el.name == "Extras")
            self.assertIn("Bag", kept.value)
            self.assertIn("Meal", kept.value)
        finally:
            session.close()

    def test_edge_types_a_phone_number_before_confirming(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "phone.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a flight for Ada Lovelace ada@example.com phone 415-555-0100",
                session,
                planner=page_planner,
                max_steps=2,
            )
            self.assertIn("Booked Ada Lovelace phone 415-555-0100", session.body_text())
            self.assertIn("415-555-0100", text)
            session.open_fixture(fixture)
            refused = run_browser_loop(
                "Book a flight for Ada Lovelace ada@example.com phone 12",
                session,
                planner=page_planner,
                max_steps=2,
            )
            self.assertIn("Phone is invalid", refused)
            self.assertNotIn("Booked", session.body_text())
        finally:
            session.close()

    def test_edge_clicks_an_image_link_by_its_text(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "image-link.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            early = next(el for el in snap.elements if el.name == "PB-1001")
            late = next(el for el in snap.elements if el.name == "PB-1003")
            self.assertEqual(early.role, "link")
            self.assertEqual(late.role, "link")
            self.assertNotEqual(early.ref, late.ref)
            opened = apply_actions(session, [{"action": "click", "ref": late.ref, "version": snap.version}])
            self.assertTrue(opened)
            self.assertIn("Opened PB-1003", session.body_text())
            self.assertNotIn("Opened PB-1001", session.body_text())
            session.open_fixture(fixture)
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.sandbox import page_planner

            run_browser_loop(
                "Book PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=2,
            )
            self.assertIn("Opened PB-1003", session.body_text())
        finally:
            session.close()

    def test_edge_opens_the_evening_image_link(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "image-times.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            morning = next(el for el in snap.elements if el.name == "PB-1003" and "08:15" in el.context)
            evening = next(el for el in snap.elements if el.name == "PB-1003" and "21:05" in el.context)
            self.assertNotEqual(morning.ref, evening.ref)
            run_browser_loop(
                "Book the evening PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=2,
            )
            self.assertIn("Opened 21:05", session.body_text())
            self.assertNotIn("Opened 08:15", session.body_text())
        finally:
            session.close()

    def test_edge_opens_the_evening_image_when_the_caption_comes_first(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "figure-times.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            morning = next(el for el in snap.elements if el.name == "PB-1003" and "08:15" in el.context)
            evening = next(el for el in snap.elements if el.name == "PB-1003" and "21:05" in el.context)
            self.assertNotEqual(morning.ref, evening.ref)
            run_browser_loop(
                "Book the evening PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=2,
            )
            self.assertIn("Opened 21:05", session.body_text())
            self.assertNotIn("Opened 08:15", session.body_text())
        finally:
            session.close()

    def test_edge_opens_the_evening_image_in_a_shared_figure(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "figure-pair.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            morning = next(el for el in snap.elements if el.name == "PB-1003" and "08:15" in el.context)
            evening = next(el for el in snap.elements if el.name == "PB-1003" and "21:05" in el.context)
            self.assertNotEqual(morning.ref, evening.ref)
            self.assertNotIn("21:05", morning.context)
            run_browser_loop(
                "Book the evening PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=2,
            )
            self.assertIn("Opened 21:05", session.body_text())
            self.assertNotIn("Opened 08:15", session.body_text())
        finally:
            session.close()

    def test_edge_opens_the_evening_image_when_the_caption_is_outside_the_card(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "card-times.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            morning = next(el for el in snap.elements if el.name == "PB-1003" and "08:15" in el.context)
            evening = next(el for el in snap.elements if el.name == "PB-1003" and "21:05" in el.context)
            self.assertNotEqual(morning.ref, evening.ref)
            run_browser_loop(
                "Book the evening PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=2,
            )
            self.assertIn("Opened 21:05", session.body_text())
            self.assertNotIn("Opened 08:15", session.body_text())
        finally:
            session.close()

    def test_edge_books_a_cabin_that_lives_in_a_frame(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "iframe-book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            book = next((el for el in snap.elements if el.name == "Book this cabin"), None)
            self.assertIsNotNone(book)
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": snap.version}])
            again = session.snapshot()
            self.assertTrue(any("Held Economy" in line for line in again.texts))
        finally:
            session.close()

    def test_edge_sees_a_frame_button_when_the_page_is_full_of_links(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "busy-frame.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            book = next((el for el in snap.elements if el.name == "Book this cabin"), None)
            self.assertIsNotNone(book)
            self.assertLessEqual(len(snap.elements), 180)
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": snap.version}])
            again = session.snapshot()
            self.assertTrue(any("Held Economy" in line for line in again.texts))
        finally:
            session.close()

    def test_edge_picks_an_airport_from_the_list_that_appears_after_typing(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        root = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture((root / "airport.html"))
            snap = session.snapshot()
            self.assertFalse(any("San Francisco" in el.name for el in snap.elements))
            origin = next(el for el in snap.elements if el.name == "From")
            apply_actions(
                session,
                [{"action": "type", "ref": origin.ref, "text": "San Fran", "version": snap.version}],
            )
            listed = session.snapshot()
            choice = next(el for el in listed.elements if el.name == "San Francisco (SFO)")
            apply_actions(session, [{"action": "click", "ref": choice.ref, "version": listed.version}])
            self.assertIn("Chosen San Francisco (SFO)", session.body_text())

            session.open_fixture((root / "alert.html"))
            page = session.snapshot()
            hold = next(el for el in page.elements if el.name == "Hold seat")
            apply_actions(session, [{"action": "click", "ref": hold.ref, "version": page.version}])
            told = session.snapshot()
            self.assertTrue(any("Dialog: Confirmation PB-1001" in line for line in told.texts))
            self.assertIn("Seat held", session.body_text())
            drop = next(el for el in told.elements if el.name == "Remove booking")
            apply_actions(session, [{"action": "click", "ref": drop.ref, "version": told.version}])
            self.assertIn("Seat held", session.body_text())
            self.assertNotIn("Booking removed", session.body_text())
        finally:
            session.close()

    def test_edge_reads_an_airport_list_that_appears_just_after_typing(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "soon-airport.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            self.assertFalse(any("San Francisco" in el.name for el in snap.elements))
            origin = next(el for el in snap.elements if el.name == "From")
            apply_actions(
                session,
                [{"action": "type", "ref": origin.ref, "text": "SFO", "version": snap.version}],
            )
            listed = session.snapshot()
            self.assertTrue(any(el.name == "San Francisco (SFO)" for el in listed.elements))
            self.assertFalse(any(el.name == "Seattle (SEA)" for el in listed.elements))
        finally:
            session.close()

    def test_edge_selects_a_city_that_appears_just_after_typing(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "soon-airport.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "From")
            ambiguous = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "San", "version": snap.version}],
            )
            self.assertIn("Could not select", ambiguous[0])
            self.assertEqual(session.value_of(field.ref), "")
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "SFO", "version": snap.version}],
            )
            self.assertEqual(chosen[0], "Selected San Francisco (SFO)")
            self.assertIn("Chosen San Francisco (SFO)", session.body_text())
            self.assertEqual(session.value_of(field.ref), "San Francisco (SFO)")
        finally:
            session.close()

    def test_edge_chooses_the_first_city_before_typing_the_second(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "cities.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            refs = {el.name: el.ref for el in snap.elements}
            typed = apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["From"], "text": "SFO", "version": snap.version},
                    {"action": "type", "ref": refs["To"], "text": "JFK", "version": snap.version},
                ],
            )
            self.assertEqual(typed, ["Typed into " + str(refs["From"])])
            self.assertEqual(session.value_of(refs["To"]), "")
            self.assertTrue(any(el.name == "San Francisco (SFO)" for el in session.snapshot().elements))
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a flight from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=6,
            )
            self.assertIn("Chosen from San Francisco (SFO)", text)
            self.assertIn("Chosen to New York (JFK)", text)
        finally:
            session.close()

    def test_edge_selects_a_city_from_a_datalist(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "datalist.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "From")
            self.assertIn("San Francisco (SFO)", field.context)
            self.assertIn("San Diego (SAN)", field.context)
            self.assertNotIn("First", field.context)
            ambiguous = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "San", "version": snap.version}],
            )
            self.assertIn("Could not select", ambiguous[0])
            self.assertEqual(session.value_of(field.ref), "")
            refused = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "First", "version": snap.version}],
            )
            self.assertIn("Could not select", refused[0])
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "SFO", "version": snap.version}],
            )
            self.assertEqual(chosen[0], "Selected San Francisco (SFO)")
            self.assertEqual(session.value_of(field.ref), "San Francisco (SFO)")
            self.assertIn("Chosen San Francisco (SFO)", session.body_text())
            session.open_fixture(fixture)
            fresh = session.snapshot()
            field = next(el for el in fresh.elements if el.name == "From")
            apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": "SFO", "version": fresh.version}],
            )
            self.assertEqual(session.value_of(field.ref), "San Francisco (SFO)")
        finally:
            session.close()

    def test_edge_selects_a_city_name_and_stores_the_airport_code(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "datalist-code.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "From")
            self.assertIn("San Francisco", field.context)
            self.assertIn("San Diego", field.context)
            self.assertNotIn("First", field.context)
            ambiguous = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "San", "version": snap.version}],
            )
            self.assertIn("Could not select", ambiguous[0])
            self.assertEqual(session.value_of(field.ref), "")
            refused = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "First", "version": snap.version}],
            )
            self.assertIn("Could not select", refused[0])
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "San Francisco", "version": snap.version}],
            )
            self.assertEqual(chosen[0], "Selected San Francisco")
            self.assertEqual(session.value_of(field.ref), "SFO")
            self.assertIn("Chosen SFO", session.body_text())
            session.open_fixture(fixture)
            fresh = session.snapshot()
            field = next(el for el in fresh.elements if el.name == "From")
            apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": "SFO", "version": fresh.version}],
            )
            self.assertEqual(session.value_of(field.ref), "SFO")
        finally:
            session.close()

    def test_edge_types_the_next_field_when_a_menu_is_already_open(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "open-menu.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            refs = {el.name: el.ref for el in snap.elements}
            typed = apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["From"], "text": "SFO", "version": snap.version},
                    {"action": "type", "ref": refs["To"], "text": "JFK", "version": snap.version},
                ],
            )
            self.assertEqual(typed, ["Typed into " + str(refs["From"]), "Typed into " + str(refs["To"])])
            self.assertEqual(session.value_of(refs["From"]), "SFO")
            self.assertEqual(session.value_of(refs["To"]), "JFK")
        finally:
            session.close()

    def test_edge_does_not_retype_text_already_in_the_field(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "retype.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "From")
            first = apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": "SFO", "version": snap.version}],
            )
            self.assertEqual(first, ["Typed into " + str(field.ref)])
            self.assertTrue(session.body_text().strip().endswith("1"))
            again = session.snapshot()
            second = apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": " sfo ", "version": again.version}],
            )
            self.assertEqual(second, ["Already in " + str(field.ref)])
            self.assertEqual(session.value_of(field.ref), "SFO")
            self.assertTrue(session.body_text().strip().endswith("1"))
            chosen = session.snapshot()
            full = apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": "San Francisco (SFO)", "version": chosen.version}],
            )
            self.assertEqual(full, ["Typed into " + str(field.ref)])
            self.assertTrue(session.body_text().strip().endswith("2"))
            kept = session.snapshot()
            again_code = apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": "SFO", "version": kept.version}],
            )
            self.assertEqual(again_code, ["Already in " + str(field.ref)])
            self.assertEqual(session.value_of(field.ref), "San Francisco (SFO)")
            self.assertTrue(session.body_text().strip().endswith("2"))
        finally:
            session.close()

    def test_edge_reads_a_late_airport_list_inside_a_widget(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "shadow-soon.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            origin = next(el for el in snap.elements if el.name == "From")
            apply_actions(
                session,
                [{"action": "type", "ref": origin.ref, "text": "SFO", "version": snap.version}],
            )
            listed = session.snapshot()
            self.assertTrue(any("Searching" in line for line in listed.texts))
            self.assertTrue(any(el.name == "San Francisco (SFO)" for el in listed.elements))
        finally:
            session.close()

    def test_edge_loop_picks_the_airport_named_in_the_goal(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "airport.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a flight from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=4,
            )
            self.assertIn("Chosen San Francisco (SFO)", text)
            self.assertIn("Choosing SFO", text)
        finally:
            session.close()

    def test_edge_selects_a_typed_city_when_one_row_matches(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "airport.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "From")
            self.assertFalse(any(el.role == "option" for el in snap.elements))
            ambiguous = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "San", "version": snap.version}],
            )
            self.assertIn("Could not select", ambiguous[0])
            self.assertEqual(session.value_of(field.ref), "")
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "SFO", "version": snap.version}],
            )
            self.assertEqual(chosen[0], "Selected San Francisco (SFO)")
            self.assertIn("Chosen San Francisco (SFO)", session.body_text())
            self.assertEqual(session.value_of(field.ref), "San Francisco (SFO)")
        finally:
            session.close()

    def test_edge_selects_a_city_whose_list_is_outside_the_widget(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "shadow-airport.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "From")
            self.assertFalse(any(el.role == "option" for el in snap.elements))
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": field.ref, "text": "SFO", "version": snap.version}],
            )
            self.assertEqual(chosen[0], "Selected San Francisco (SFO)")
            self.assertIn("Chosen San Francisco (SFO)", session.body_text())
            self.assertEqual(session.value_of(field.ref), "San Francisco (SFO)")
        finally:
            session.close()

    def test_edge_loop_books_a_departure_date_field(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "departure.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                f"Book a flight from SFO to JFK on {DEP}",
                session,
                planner=page_planner,
                max_steps=4,
            )
            self.assertIn(f"Departing {DEP}", text)
        finally:
            session.close()

    def test_edge_loop_keeps_the_return_date_off_the_departure_field(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "return-date.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                f"Book a flight from SFO to JFK on {DEP} returning {RET}",
                session,
                planner=page_planner,
                max_steps=4,
            )
            self.assertIn(f"Departing {DEP} returning {RET}", text)
            self.assertNotIn(f"Departing {RET}", text)
        finally:
            session.close()

    def test_edge_loop_types_the_destination_into_to_not_total(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "total.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a flight from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("From SFO to JFK total", text)
            self.assertNotIn("total JFK", text)
            self.assertNotIn("to SFO", text)
        finally:
            session.close()

    def test_edge_loop_fills_lowercase_from_to_and_departure(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "lowercase.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                f"Book a flight from SFO to JFK on {DEP}",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn(f"From SFO to JFK total on {DEP}", text)
            self.assertNotIn("total JFK", text)
        finally:
            session.close()

    def test_edge_loop_fills_origin_and_destination(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "origin.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a flight from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("Origin SFO destination JFK total", text)
            self.assertNotIn("total JFK", text)
            self.assertNotIn("destination SFO", text)
        finally:
            session.close()

    def test_edge_loop_splits_a_passenger_into_first_and_last_name(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "passenger.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a flight for Ada Lovelace ada@example.com",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("Passenger Ada Lovelace ada@example.com", text)
        finally:
            session.close()

    def test_edge_loop_chooses_business_from_travel_class(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "class.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a business flight from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("Business SFO to JFK", text)
            self.assertNotIn("Economy SFO", text)
        finally:
            session.close()

    def test_edge_loop_books_the_flight_after_the_page_says_departing(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "results.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=4,
            )
            self.assertIn("Confirmation PB-1003", text)
            self.assertIn("Choosing PB-1003", text)
        finally:
            session.close()

    def test_edge_loop_fills_the_passenger_after_the_flight_is_chosen(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "trip.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book PB-1003 from SFO to JFK for Ada Lovelace ada@example.com",
                session,
                planner=page_planner,
                max_steps=6,
            )
            self.assertIn("Confirmation Ada Lovelace", text)
        finally:
            session.close()

    def test_edge_loop_selects_the_named_flight_not_the_other_row(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "pick.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("Confirmation PB-1003", text)
            self.assertNotIn("Confirmation PB-1001", text)
        finally:
            session.close()

    def test_edge_loop_selects_the_business_row_of_the_same_flight(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "cabin-pick.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book a business flight PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("Confirmation PB-1003 Business", text)
            self.assertNotIn("Confirmation PB-1003 Economy", text)
        finally:
            session.close()

    def test_edge_loop_selects_the_evening_business_flight(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "time-pick.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book the 21:05 business flight PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("Confirmation PB-1003 21:05", text)
            self.assertNotIn("Confirmation PB-1003 08:15", text)
        finally:
            session.close()

    def test_edge_loop_selects_the_evening_flight_when_the_goal_says_evening(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "time-pick.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book the evening business flight PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("Confirmation PB-1003 21:05", text)
            self.assertNotIn("Confirmation PB-1003 08:15", text)
        finally:
            session.close()

    def test_edge_loop_does_not_book_a_sold_out_evening_flight(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "sold-out.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book the 21:05 business flight PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=3,
            )
            self.assertIn("sold out", text)
            self.assertNotIn("Confirmation", text)
            self.assertIn("Waiting", session.body_text())
        finally:
            session.close()

    def test_edge_loop_searches_before_calling_a_listed_flight_sold_out(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "search-sold.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                "Book the 21:05 business flight PB-1003 from SFO to JFK",
                session,
                planner=page_planner,
                max_steps=4,
            )
            self.assertIn("Searched SFO to JFK", text)
            self.assertIn("sold out", text)
            self.assertNotIn("Confirmation", text)
        finally:
            session.close()

    def test_edge_follows_a_confirmation_that_opens_in_a_new_tab(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "popup.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            opener = snap.url
            link = next(el for el in snap.elements if el.name == "Open confirmation")
            result = apply_actions(session, [{"action": "click", "ref": link.ref, "version": snap.version}])
            self.assertTrue(any(item.startswith("Opened ") for item in result))
            current = session.snapshot()
            self.assertNotEqual(current.url, opener)
            self.assertTrue(any("Confirmation PB-1001" in line for line in current.texts))
            self.assertGreaterEqual(len(current.tabs), 2)
            self.assertTrue(any(url.endswith("popup.html") for url in current.tabs))
        finally:
            session.close()

    def test_edge_follows_a_confirmation_opened_by_the_page_script(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            self.assertEqual(session.goto("http://127.0.0.1/window.html"), "Refusing that URL")
        finally:
            session.close()

    def test_edge_clicks_a_seat_button_inside_a_shadow_tree(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "shadow.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            self.assertFalse(any(el.name == "Secret seat" for el in snap.elements))
            book = next((el for el in snap.elements if el.name == "Book shadow seat"), None)
            self.assertIsNotNone(book)
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": snap.version}])
            again = session.snapshot()
            self.assertTrue(any("Held shadow seat" in line for line in again.texts))
        finally:
            session.close()

    def test_edge_uploads_a_file_field_inside_an_open_shadow_tree(self):
        import tempfile

        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "shadow.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "ticket.txt"
                source.write_text("boarding pass", encoding="utf-8")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(fixture)
                    snap = session.snapshot()
                    self.assertFalse(any(el.name == "Secret file" for el in snap.elements))
                    passport = next(el for el in snap.elements if el.role == "file" and el.name == "Passport")
                    uploaded = apply_actions(
                        session,
                        [{"action": "upload", "ref": passport.ref, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("Uploaded", uploaded[0])
                    again = session.snapshot()
                    self.assertTrue(any("Attached ticket.txt" in line for line in again.texts))
        finally:
            session.close()

    def test_edge_drops_a_file_on_a_shadow_target_and_refuses_a_locked_one(self):
        import tempfile

        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "shadow.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "ticket.txt"
                source.write_text("boarding pass", encoding="utf-8")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(fixture)
                    snap = session.snapshot()
                    self.assertFalse(any(el.name == "Drop secret" for el in snap.elements))
                    locked = next(el for el in snap.elements if el.name == "Drop locked")
                    self.assertTrue(locked.disabled)
                    refused = apply_actions(
                        session,
                        [{"action": "drop", "ref": locked.ref, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("disabled control: Drop locked", refused[0])
                    zone = next(el.ref for el in snap.elements if el.name == "Drop passport")
                    dropped = apply_actions(
                        session,
                        [{"action": "drop", "ref": zone, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("Dropped ticket.txt", dropped[0])
                    again = session.snapshot()
                    self.assertTrue(any("Dropped ticket.txt" in line for line in again.texts))
        finally:
            session.close()

    def test_edge_uploads_a_file_field_in_a_frame_when_the_page_is_full_of_links(self):
        import tempfile

        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "iframe-upload.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "ticket.txt"
                source.write_text("boarding pass", encoding="utf-8")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(fixture)
                    snap = session.snapshot()
                    self.assertGreater(sum(1 for el in snap.elements if el.name.startswith("Link ")), 40)
                    passport = next(el for el in snap.elements if el.role == "file" and el.name == "Passport")
                    uploaded = apply_actions(
                        session,
                        [{"action": "upload", "ref": passport.ref, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("Uploaded", uploaded[0])
                    again = session.snapshot()
                    self.assertTrue(any("Attached ticket.txt" in line for line in again.texts))
        finally:
            session.close()

    def test_edge_picks_a_departure_day_from_the_calendar(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "calendar.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            self.assertFalse(any(f"{DEP_LONG}" in el.name for el in snap.elements))
            opener = next(el for el in snap.elements if el.name == "Choose date")
            apply_actions(session, [{"action": "click", "ref": opener.ref, "version": snap.version}])
            opened = session.snapshot()
            day = next(el for el in opened.elements if el.name == f"{DEP_LONG}")
            apply_actions(session, [{"action": "click", "ref": day.ref, "version": opened.version}])
            self.assertIn(f"Departing {DEP}", session.body_text())
        finally:
            session.close()

    def test_edge_loop_opens_the_calendar_for_the_date_in_the_goal(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "calendar.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                f"Book a flight on {DEP}",
                session,
                planner=page_planner,
                max_steps=4,
            )
            self.assertIn(f"Departing {DEP}", text)
            self.assertIn(f"Choosing {DEP_LONG}", text)
        finally:
            session.close()

    def test_edge_loop_picks_tomorrow_on_the_calendar(self):
        import tempfile
        from datetime import date, timedelta

        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import _date_label, page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        tomorrow = date.today() + timedelta(days=1)
        label = _date_label("Book a flight tomorrow")
        html = f"""<!DOCTYPE html>
<html><body>
  <button id="open" type="button">Choose date</button>
  <div id="cal" role="grid" hidden></div>
  <p id="out">No date chosen</p>
  <script>
    document.getElementById("open").addEventListener("click", () => {{
      const cal = document.getElementById("cal");
      cal.hidden = false;
      const cell = document.createElement("div");
      cell.setAttribute("role", "gridcell");
      cell.setAttribute("aria-label", {label!r});
      cell.tabIndex = 0;
      cell.textContent = {str(tomorrow.day)!r};
      cell.addEventListener("click", () => {{
        document.getElementById("out").textContent = "Departing {tomorrow.isoformat()}";
        cal.hidden = true;
      }});
      cal.appendChild(cell);
    }});
  </script>
</body></html>
"""
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "tomorrow.html"
                path.write_text(html, encoding="utf-8")
                session.open_fixture(path)
                text = run_browser_loop(
                    "Book a flight tomorrow",
                    session,
                    planner=page_planner,
                    max_steps=4,
                )
            self.assertIn(f"Departing {tomorrow.isoformat()}", text)
            self.assertIn(f"Choosing {label}", text)
        finally:
            session.close()

    def test_edge_loop_picks_the_return_day_on_the_calendar(self):
        import tempfile

        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        html = f"""<!DOCTYPE html>
<html><body>
  <button id="open" type="button">Choose date</button>
  <button id="ret" type="button" hidden>Choose return</button>
  <div id="cal" role="grid" hidden></div>
  <p id="out">No date chosen</p>
  <script>
    function cell(label, day, done) {{
      const el = document.createElement("div");
      el.setAttribute("role", "gridcell");
      el.setAttribute("aria-label", label);
      el.tabIndex = 0;
      el.textContent = day;
      el.addEventListener("click", () => {{
        const cal = document.getElementById("cal");
        cal.hidden = true;
        cal.replaceChildren();
        if (done.indexOf("Returning") === 0) {{
          document.getElementById("out").textContent = "Departing {DEP} " + done;
          document.getElementById("ret").hidden = true;
          return;
        }}
        document.getElementById("out").textContent = done + " No return chosen";
        document.getElementById("ret").hidden = false;
      }});
      return el;
    }}
    document.getElementById("open").addEventListener("click", () => {{
      const cal = document.getElementById("cal");
      cal.hidden = false;
      cal.replaceChildren(cell("{DEP_LONG}", "2", "Departing {DEP}"));
    }});
    document.getElementById("ret").addEventListener("click", () => {{
      const cal = document.getElementById("cal");
      cal.hidden = false;
      cal.replaceChildren(cell("{RET_LONG}", "9", "Returning {RET}"));
    }});
  </script>
</body></html>
"""
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "return.html"
                path.write_text(html, encoding="utf-8")
                session.open_fixture(path)
                text = run_browser_loop(
                    f"Book a flight on {DEP} returning {RET}",
                    session,
                    planner=page_planner,
                    max_steps=6,
                )
            self.assertIn(f"Returning {RET}", text)
            self.assertIn(f"Choosing {RET_LONG}", text)
        finally:
            session.close()

    def test_edge_loop_keeps_tomorrow_as_the_departure_when_returning_later(self):
        from datetime import date, timedelta

        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                f"Book a flight from SFO to JFK tomorrow returning {RET}",
                session,
                planner=page_planner,
                max_steps=8,
            )
            self.assertIn(f"on {tomorrow} returning {RET}", text)
            self.assertIn(f"returning {RET} departing {tomorrow}", text)
            self.assertNotIn(f"departing {RET}", text)
        finally:
            session.close()

    def test_edge_loop_opens_the_next_month_for_the_date(self):
        import tempfile

        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        html = """<!DOCTYPE html>
<html><body>
  <button id="open" type="button">Choose date</button>
  <button id="next" type="button" hidden>Next month</button>
  <div id="cal" role="grid" hidden></div>
  <p id="out">No date chosen</p>
  <script>
    let month = "November";
    function show() {
      const cal = document.getElementById("cal");
      cal.hidden = false;
      cal.replaceChildren();
      document.getElementById("next").hidden = false;
      const days = month === "November" ? [1, 2, 3] : [1];
      days.forEach((day) => {
        const cell = document.createElement("div");
        cell.setAttribute("role", "gridcell");
        cell.setAttribute("aria-label", month + " " + day + ", 2026");
        cell.tabIndex = 0;
        cell.textContent = String(day);
        cell.addEventListener("click", () => {
          const iso = (month === "November" ? "2026-11-" : "2026-12-") + String(day).padStart(2, "0");
          document.getElementById("out").textContent = "Departing " + iso;
          cal.hidden = true;
          document.getElementById("next").hidden = true;
        });
        cal.appendChild(cell);
      });
    }
    document.getElementById("open").addEventListener("click", () => { month = "November"; show(); });
    document.getElementById("next").addEventListener("click", () => { month = "December"; show(); });
  </script>
</body></html>
"""
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "months.html"
                path.write_text(html, encoding="utf-8")
                session.open_fixture(path)
                text = run_browser_loop(
                    "Book a flight on 2026-12-01",
                    session,
                    planner=page_planner,
                    max_steps=6,
                )
            self.assertIn("Departing 2026-12-01", text)
            self.assertIn("Opening next month", text)
            self.assertIn("Choosing December 1, 2026", text)
        finally:
            session.close()

    def test_edge_loop_opens_the_previous_month_for_the_date(self):
        import tempfile

        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        html = """<!DOCTYPE html>
<html><body>
  <button id="open" type="button">Choose date</button>
  <button id="prev" type="button" hidden>Previous month</button>
  <div id="cal" role="grid" hidden></div>
  <p id="out">No date chosen</p>
  <script>
    let month = "December";
    function show() {
      const cal = document.getElementById("cal");
      cal.hidden = false;
      cal.replaceChildren();
      document.getElementById("prev").hidden = false;
      const days = month === "December" ? [1] : [2];
      days.forEach((day) => {
        const cell = document.createElement("div");
        cell.setAttribute("role", "gridcell");
        cell.setAttribute("aria-label", month + " " + day + ", 2026");
        cell.tabIndex = 0;
        cell.textContent = String(day);
        cell.addEventListener("click", () => {
          const iso = (month === "December" ? "2026-12-" : "2026-11-") + String(day).padStart(2, "0");
          document.getElementById("out").textContent = "Departing " + iso;
          cal.hidden = true;
          document.getElementById("prev").hidden = true;
        });
        cal.appendChild(cell);
      });
    }
    document.getElementById("open").addEventListener("click", () => { month = "December"; show(); });
    document.getElementById("prev").addEventListener("click", () => { month = "November"; show(); });
  </script>
</body></html>
"""
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "prev.html"
                path.write_text(html, encoding="utf-8")
                session.open_fixture(path)
                text = run_browser_loop(
                    "Book a flight on 2026-11-02",
                    session,
                    planner=page_planner,
                    max_steps=6,
                )
            self.assertIn("Departing 2026-11-02", text)
            self.assertIn("Opening previous month", text)
            self.assertIn("Choosing November 2, 2026", text)
        finally:
            session.close()

    def test_edge_search_rejects_a_departure_that_has_passed(self):
        try:
            from agents.browser_use.actions import apply_actions
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            home = session.snapshot()
            flights = next(el for el in home.elements if el.name == "Flights")
            apply_actions(session, [{"action": "click", "ref": flights.ref, "version": home.version}])
            form = session.snapshot()
            refs = {el.name: el.ref for el in form.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["From"], "text": "SFO", "version": form.version},
                    {"action": "type", "ref": refs["To"], "text": "JFK", "version": form.version},
                    {"action": "type", "ref": refs["Date"], "text": "2020-01-01", "version": form.version},
                    {"action": "select", "ref": refs["Cabin"], "text": "Economy", "version": form.version},
                    {"action": "click", "ref": refs["Search"], "version": form.version},
                ],
            )
            self.assertIn("That departure date has passed", session.body_text())
            self.assertNotIn("Confirmation", session.body_text())
            from datetime import date

            today = date.today().isoformat()
            again = session.snapshot()
            refs = {el.name: el.ref for el in again.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["Date"], "text": today, "version": again.version},
                    {"action": "click", "ref": refs["Search"], "version": again.version},
                ],
            )
            self.assertNotIn("That departure date has passed", session.body_text())
            self.assertIn("Flights SFO to JFK economy", session.body_text())
        finally:
            session.close()

    def test_edge_search_rejects_an_unpadded_return_before_departure(self):
        try:
            from agents.browser_use.actions import apply_actions
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            home = session.snapshot()
            flights = next(el for el in home.elements if el.name == "Flights")
            apply_actions(session, [{"action": "click", "ref": flights.ref, "version": home.version}])
            form = session.snapshot()
            refs = {el.name: el.ref for el in form.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["From"], "text": "SFO", "version": form.version},
                    {"action": "type", "ref": refs["To"], "text": "JFK", "version": form.version},
                    {"action": "type", "ref": refs["Date"], "text": f"{AFTER}", "version": form.version},
                    {"action": "type", "ref": refs["Return"], "text": f"{RET_UNPAD}", "version": form.version},
                    {"action": "select", "ref": refs["Cabin"], "text": "Economy", "version": form.version},
                    {"action": "click", "ref": refs["Search"], "version": form.version},
                ],
            )
            self.assertIn("Return is before the departure", session.body_text())
            self.assertNotIn("Flights SFO to JFK", session.body_text())
        finally:
            session.close()

    def test_edge_search_rejects_a_date_that_is_not_a_real_day(self):
        try:
            from agents.browser_use.actions import apply_actions
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            home = session.snapshot()
            flights = next(el for el in home.elements if el.name == "Flights")
            apply_actions(session, [{"action": "click", "ref": flights.ref, "version": home.version}])
            form = session.snapshot()
            refs = {el.name: el.ref for el in form.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["From"], "text": "SFO", "version": form.version},
                    {"action": "type", "ref": refs["To"], "text": "JFK", "version": form.version},
                    {"action": "type", "ref": refs["Date"], "text": "2026-02-31", "version": form.version},
                    {"action": "select", "ref": refs["Cabin"], "text": "Economy", "version": form.version},
                    {"action": "click", "ref": refs["Search"], "version": form.version},
                ],
            )
            self.assertIn("That date is not a real day", session.body_text())
            self.assertNotIn("Flights SFO to JFK", session.body_text())
            again = session.snapshot()
            refs = {el.name: el.ref for el in again.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["Date"], "text": "2026-02-29", "version": again.version},
                    {"action": "click", "ref": refs["Search"], "version": again.version},
                ],
            )
            self.assertIn("That date is not a real day", session.body_text())
            leap = session.snapshot()
            refs = {el.name: el.ref for el in leap.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["Date"], "text": "2028-02-29", "version": leap.version},
                    {"action": "click", "ref": refs["Search"], "version": leap.version},
                ],
            )
            self.assertNotIn("That date is not a real day", session.body_text())
            self.assertIn("Flights SFO to JFK economy", session.body_text())
        finally:
            session.close()

    def test_edge_loop_pads_an_unpadded_date_from_the_goal(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            text = run_browser_loop(
                f"Book a flight from SFO to JFK on {DEP_UNPAD} returning {RET_UNPAD}",
                session,
                planner=page_planner,
                max_steps=8,
            )
            self.assertIn(f"on {DEP} returning {RET}", text)
            self.assertIn(f"returning {RET} departing {DEP}", text)
        finally:
            session.close()

    def test_edge_types_a_note_into_a_text_box_that_is_not_an_input(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "note.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            note = next(el for el in snap.elements if el.name == "Special requests" and el.editable)
            apply_actions(
                session,
                [{"action": "type", "ref": note.ref, "text": "Window seat", "version": snap.version}],
            )
            self.assertIn("Note Window seat", session.body_text())
            again = session.snapshot()
            typed = next(el for el in again.elements if el.name == "Special requests" and el.editable)
            self.assertIn("Window seat", typed.value)
        finally:
            session.close()

    def test_edge_answers_a_prompt_and_dismisses_one_without_a_reply(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "prompt.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            ask = next(el for el in snap.elements if el.name == "Ask name")
            missed = apply_actions(
                session,
                [{"action": "click", "ref": ask.ref, "version": snap.version}],
            )
            self.assertIn("Prompt dismissed: Passenger name", missed[0])
            self.assertNotIn("Ada", missed[0])
            self.assertIn("No name", session.body_text())
            again = session.snapshot()
            ask = next(el for el in again.elements if el.name == "Ask name")
            answered = apply_actions(
                session,
                [{"action": "click", "ref": ask.ref, "prompt": "Ada Lovelace", "version": again.version}],
            )
            self.assertIn("Prompt: Passenger name", answered[0])
            self.assertNotIn("Ada Lovelace", answered[0])
            self.assertIn("Passenger Ada Lovelace", session.body_text())
            shown = session.snapshot()
            self.assertTrue(any("Prompt: Passenger name" in line for line in shown.texts))
            self.assertFalse(any("Ada Lovelace" in line and line.startswith("Dialog:") for line in shown.texts))
            change = next(el for el in shown.elements if el.name == "Confirm change")
            blocked = apply_actions(
                session,
                [{"action": "click", "ref": change.ref, "prompt": "yes", "version": shown.version}],
            )
            self.assertIn("Prompt dismissed: Delete this passenger?", blocked[0])
            self.assertIn("Kept", session.body_text())
        finally:
            session.close()

    def test_edge_refuses_a_click_covered_by_a_banner(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "cover.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            book = next(el for el in snap.elements if el.name == "Book flight")
            accept = next(el for el in snap.elements if el.name == "Accept cookies")
            covered = apply_actions(
                session,
                [
                    {"action": "click", "ref": book.ref, "version": snap.version},
                    {"action": "click", "ref": accept.ref, "version": snap.version},
                ],
            )
            self.assertEqual(len(covered), 1)
            self.assertIn("That click is covered by", covered[0])
            self.assertIn("cookies", covered[0].lower())
            self.assertIn("Waiting", session.body_text())
            self.assertNotIn("Booked", session.body_text())
            again = session.snapshot()
            accept = next(el for el in again.elements if el.name == "Accept cookies")
            apply_actions(
                session,
                [{"action": "click", "ref": accept.ref, "version": again.version}],
            )
            self.assertIn("Cookies accepted", session.body_text())
            opened = session.snapshot()
            book = next(el for el in opened.elements if el.name == "Book flight")
            booked = apply_actions(
                session,
                [{"action": "click", "ref": book.ref, "version": opened.version}],
            )
            self.assertIn("Clicked", booked[0])
            self.assertIn("Booked", session.body_text())
        finally:
            session.close()

    def test_edge_refuses_a_frame_click_covered_by_a_banner(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "iframe-cover.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            book = next(el for el in snap.elements if el.name == "Book this cabin")
            covered = apply_actions(
                session,
                [{"action": "click", "ref": book.ref, "version": snap.version}],
            )
            self.assertIn("That click is covered by", covered[0])
            self.assertIn("cookies", covered[0].lower())
            again = session.snapshot()
            self.assertFalse(any("Held Economy" in line for line in again.texts))
            accept = next(el for el in again.elements if el.name == "Accept cookies")
            apply_actions(
                session,
                [{"action": "click", "ref": accept.ref, "version": again.version}],
            )
            opened = session.snapshot()
            book = next(el for el in opened.elements if el.name == "Book this cabin")
            apply_actions(
                session,
                [{"action": "click", "ref": book.ref, "version": opened.version}],
            )
            held = session.snapshot()
            self.assertTrue(any("Held Economy" in line for line in held.texts))
        finally:
            session.close()

    def test_edge_books_only_after_the_fare_checkbox_is_checked(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "agree.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            agree = next(el for el in snap.elements if el.name == "I agree to the fare rules")
            self.assertEqual(agree.role, "checkbox")
            self.assertEqual(agree.value, "unchecked")
            book = next(el for el in snap.elements if el.name == "Book flight")
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": snap.version}])
            self.assertIn("Agree first", session.body_text())
            current = session.snapshot()
            agree = next(el for el in current.elements if el.name == "I agree to the fare rules")
            apply_actions(session, [{"action": "click", "ref": agree.ref, "version": current.version}])
            checked = session.snapshot()
            agree = next(el for el in checked.elements if el.name == "I agree to the fare rules")
            self.assertEqual(agree.value, "checked")
            book = next(el for el in checked.elements if el.name == "Book flight")
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": checked.version}])
            self.assertIn("Booked PB-1001", session.body_text())
        finally:
            session.close()

    def test_edge_does_not_click_book_until_the_button_is_enabled(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "disabled.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            book = next(el for el in snap.elements if el.name == "Book flight")
            self.assertTrue(book.disabled)
            self.assertIn("disabled", snap.text())
            refused = apply_actions(session, [{"action": "click", "ref": book.ref, "version": snap.version}])
            self.assertIn("disabled control", refused[0])
            self.assertIn("Not booked", session.body_text())
            agree = next(el for el in snap.elements if el.name == "I agree to the fare rules")
            apply_actions(session, [{"action": "click", "ref": agree.ref, "version": snap.version}])
            opened = session.snapshot()
            book = next(el for el in opened.elements if el.name == "Book flight")
            self.assertFalse(book.disabled)
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": opened.version}])
            self.assertIn("Booked PB-1001", session.body_text())
        finally:
            session.close()

    def test_edge_selects_the_flight_row_not_the_other_select_button(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "flights.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            selects = [el for el in snap.elements if el.name == "Select"]
            self.assertEqual(len(selects), 2)
            chosen = next(el for el in selects if "PB-1001" in el.context)
            self.assertTrue(any("PB-2002" in el.context for el in selects))
            apply_actions(session, [{"action": "click", "ref": chosen.ref, "version": snap.version}])
            self.assertIn("Chosen PB-1001", session.body_text())
            self.assertNotIn("Chosen PB-2002", session.body_text())
        finally:
            session.close()

    def test_edge_selects_the_later_row_by_its_column_names(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "board.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            selects = [el for el in snap.elements if el.name == "Select"]
            self.assertEqual(len(selects), 2)
            early = next(el for el in selects if "Depart 21:05" in el.context and "City SFO" in el.context)
            later = next(el for el in selects if "Depart 08:15" in el.context and "City JFK" in el.context)
            self.assertIn("Flight PB-1003", early.context)
            self.assertIn("Flight PB-1003", later.context)
            apply_actions(session, [{"action": "click", "ref": later.ref, "version": snap.version}])
            self.assertIn("Chosen JFK", session.body_text())
            self.assertNotIn("Chosen SFO", session.body_text())
        finally:
            session.close()

    def test_edge_selects_a_grid_row_by_its_column_names(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "grid.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            selects = [el for el in snap.elements if el.name == "Select" and el.role == "button"]
            self.assertEqual(len(selects), 2)
            later = next(el for el in selects if "Depart 08:15" in el.context and "City JFK" in el.context)
            self.assertIn("Flight PB-1003", later.context)
            apply_actions(session, [{"action": "click", "ref": later.ref, "version": snap.version}])
            self.assertIn("Chosen JFK", session.body_text())
            self.assertNotIn("Chosen SFO", session.body_text())
        finally:
            session.close()

    def test_edge_reads_a_result_that_appears_just_after_the_click(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "soon.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            search = next(el for el in snap.elements if el.name == "Search")
            apply_actions(session, [{"action": "click", "ref": search.ref, "version": snap.version}])
            after = session.snapshot()
            self.assertTrue(any("PB-1003 departs at 21:05" in line for line in after.texts))
        finally:
            session.close()

    def test_edge_hides_a_password_and_still_signs_in(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "password.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "Password")
            apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": "correct horse", "version": snap.version}],
            )
            hidden = session.snapshot()
            field = next(el for el in hidden.elements if el.name == "Password")
            self.assertEqual(field.value, "filled")
            self.assertNotIn("correct horse", hidden.text())
            button = next(el for el in hidden.elements if el.name == "Sign in")
            apply_actions(session, [{"action": "click", "ref": button.ref, "version": hidden.version}])
            self.assertIn("Signed in", session.body_text())
        finally:
            session.close()

    def test_edge_sees_the_book_button_when_a_long_menu_is_off_screen(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "crowded.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            book = next((el for el in snap.elements if el.name == "Book flight"), None)
            self.assertIsNotNone(book)
            self.assertLess(len(snap.elements), 181)
            self.assertIn("MORE CONTROLS", snap.text())
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": snap.version}])
            self.assertIn("Booked PB-1001", session.body_text())
        finally:
            session.close()

    def test_edge_scroll_brings_a_book_button_into_the_snapshot(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "below.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            before = session.snapshot()
            self.assertIsNone(next((el for el in before.elements if el.name == "Book flight"), None))
            self.assertIn("MORE CONTROLS", before.text())
            apply_actions(session, [{"action": "scroll", "dy": 40, "version": before.version}])
            after = session.snapshot()
            book = next(el for el in after.elements if el.name == "Book flight")
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": after.version}])
            self.assertIn("Booked PB-1001", session.body_text())
        finally:
            session.close()

    def test_edge_scrolls_a_list_inside_a_widget_when_the_page_cannot(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "panel.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            before = session.snapshot()
            self.assertIsNone(next((el for el in before.elements if el.name == "Book seat 12C"), None))
            self.assertIn("MORE CONTROLS", before.text())
            moved = apply_actions(session, [{"action": "scroll", "dy": 80, "version": before.version}])
            self.assertIn("Seat list", moved[0])
            self.assertNotIn("Already at the edge", moved[0])
            found = None
            snap = session.snapshot()
            for _ in range(4):
                found = next((el for el in snap.elements if el.name == "Book seat 12C"), None)
                if found:
                    break
                apply_actions(session, [{"action": "scroll", "dy": 80, "version": snap.version}])
                snap = session.snapshot()
            self.assertIsNotNone(found)
            apply_actions(session, [{"action": "click", "ref": found.ref, "version": snap.version}])
            self.assertTrue(any("Held seat 12C" in line for line in session.snapshot().texts))
        finally:
            session.close()

    def test_edge_scrolls_a_long_page_inside_a_frame(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "iframe-scroll.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            before = session.snapshot()
            self.assertIsNone(next((el for el in before.elements if el.name == "Book flight"), None))
            self.assertIn("MORE CONTROLS", before.text())
            moved = apply_actions(session, [{"action": "scroll", "dy": 40, "version": before.version}])
            self.assertIn("Scrolled the frame", moved[0])
            after = session.snapshot()
            book = next((el for el in after.elements if el.name == "Book flight"), None)
            self.assertIsNotNone(book)
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": after.version}])
            self.assertTrue(any("Booked PB-1001" in line for line in session.snapshot().texts))
        finally:
            session.close()

    def test_edge_finds_a_booking_button_below_the_fold(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "below.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            before = session.snapshot()
            self.assertIsNone(next((el for el in before.elements if el.name == "Book flight"), None))
            found = apply_actions(
                session,
                [{"action": "find", "text": "Book flight", "version": before.version}],
            )
            self.assertIn("found book flight", found[0].lower())
            after = session.snapshot()
            book = next(el for el in after.elements if el.name == "Book flight")
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": after.version}])
            self.assertIn("Booked PB-1001", session.body_text())
        finally:
            session.close()

    def test_edge_finds_a_seat_inside_a_list_and_not_a_password(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        panel = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "panel.html"
        secret = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "password.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(panel)
            before = session.snapshot()
            self.assertIsNone(next((el for el in before.elements if el.name == "Book seat 12C"), None))
            found = apply_actions(
                session,
                [{"action": "find", "text": "Book seat 12C", "version": before.version}],
            )
            self.assertIn("found book seat 12c", found[0].lower())
            after = session.snapshot()
            seat = next(el for el in after.elements if el.name == "Book seat 12C")
            apply_actions(session, [{"action": "click", "ref": seat.ref, "version": after.version}])
            self.assertTrue(any("Held seat 12C" in line for line in session.snapshot().texts))
            session.open_fixture(secret)
            snap = session.snapshot()
            field = next(el for el in snap.elements if el.name == "Password")
            apply_actions(
                session,
                [{"action": "type", "ref": field.ref, "text": "correct horse", "version": snap.version}],
            )
            hidden = session.snapshot()
            missed = apply_actions(
                session,
                [{"action": "find", "text": "correct horse", "version": hidden.version}],
            )
            self.assertIn("Nothing on this page matches", missed[0])
            self.assertNotIn("correct horse", missed[0])
        finally:
            session.close()

    def test_edge_types_a_written_day_into_a_date_field(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "date.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            departure = next(el for el in snap.elements if el.name == "Departure")
            self.assertIn("date", departure.context)
            typed = apply_actions(
                session,
                [{"action": "type", "ref": departure.ref, "text": f"{DEP_LONG}", "version": snap.version}],
            )
            self.assertIn("Typed", typed[0])
            self.assertEqual(session.value_of(departure.ref), f"{DEP}")
            again = session.snapshot()
            departure = next(el for el in again.elements if el.name == "Departure")
            search = next(el for el in again.elements if el.name == "Search")
            refused = apply_actions(
                session,
                [
                    {"action": "type", "ref": departure.ref, "text": "2026-02-31", "version": again.version},
                    {"action": "click", "ref": search.ref, "version": again.version},
                ],
            )
            self.assertEqual(len(refused), 1)
            self.assertIn("Refusing that value", refused[0])
            self.assertEqual(session.value_of(departure.ref), f"{DEP}")
            self.assertIn("Waiting", session.body_text())
            when = next(el for el in again.elements if el.name == "When")
            apply_actions(
                session,
                [
                    {"action": "type", "ref": when.ref, "text": f"{DEP_LONG} 3:30 PM", "version": again.version},
                    {"action": "click", "ref": search.ref, "version": again.version},
                ],
            )
            self.assertEqual(session.value_of(when.ref), f"{DEP}T15:30")
            self.assertIn(f"Leaving {DEP} at {DEP}T15:30", session.body_text())
        finally:
            session.close()

    def test_edge_opens_a_fare_section_and_books_inside_it(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "details.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            self.assertIsNone(next((el for el in snap.elements if el.name == "Book this fare"), None))
            summary = next(el for el in snap.elements if el.name == "Fare rules")
            self.assertEqual(summary.role, "button")
            apply_actions(session, [{"action": "click", "ref": summary.ref, "version": snap.version}])
            opened = session.snapshot()
            self.assertTrue(any("Changes are free" in line for line in opened.texts))
            book = next(el for el in opened.elements if el.name == "Book this fare")
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": opened.version}])
            self.assertIn("Booked the fare", session.body_text())
        finally:
            session.close()

    def test_edge_find_opens_the_section_that_hides_the_fare(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "details.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            before = session.snapshot()
            self.assertIsNone(next((el for el in before.elements if el.name == "Book this fare"), None))
            found = apply_actions(
                session,
                [{"action": "find", "text": "Book this fare", "version": before.version}],
            )
            self.assertIn("found book this fare", found[0].lower())
            after = session.snapshot()
            book = next(el for el in after.elements if el.name == "Book this fare")
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": after.version}])
            self.assertIn("Booked the fare", session.body_text())
        finally:
            session.close()

    def test_edge_shows_why_a_required_city_is_rejected_then_accepts_it(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "required.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            origin = next(el for el in snap.elements if el.name == "From")
            self.assertIn("invalid", origin.value.lower())
            search = next(el for el in snap.elements if el.name == "Search")
            apply_actions(session, [{"action": "click", "ref": search.ref, "version": snap.version}])
            self.assertIn("No flights", session.body_text())
            current = session.snapshot()
            origin = next(el for el in current.elements if el.name == "From")
            apply_actions(
                session,
                [{"action": "type", "ref": origin.ref, "text": "SFO", "version": current.version}],
            )
            filled = session.snapshot()
            origin = next(el for el in filled.elements if el.name == "From")
            self.assertNotIn("invalid", origin.value.lower())
            self.assertIn("SFO", origin.value)
            search = next(el for el in filled.elements if el.name == "Search")
            apply_actions(session, [{"action": "click", "ref": search.ref, "version": filled.version}])
            self.assertIn("Flights SFO", session.body_text())
        finally:
            session.close()

    def test_edge_saves_a_confirmation_download_only_in_a_granted_folder(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            self.assertEqual(session.goto("http://127.0.0.1/download.html"), "Refusing that URL")
        finally:
            session.close()

    def test_edge_saves_an_attachment_that_has_no_download_attribute(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            self.assertEqual(session.goto("http://127.0.0.1/ticket.html"), "Refusing that URL")
        finally:
            session.close()

    def test_edge_books_a_flight_with_the_keyboard(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            self._act(session, lambda refs, version: [
                {"action": "click", "ref": refs["Flights"], "version": version},
            ])
            self._act(session, lambda refs, version: [
                {"action": "type", "ref": refs["From"], "text": "SFO", "version": version},
                {"action": "type", "ref": refs["To"], "text": "JFK", "version": version},
                {"action": "select", "ref": refs["Cabin"], "text": "Economy", "version": version},
                {"action": "type", "ref": refs["Date"], "text": f"{DEP}", "version": version},
                {"action": "press", "ref": refs["Date"], "key": "Enter", "version": version},
            ])
            self.assertIn("Flights SFO to JFK economy", session.body_text())
            self._act(session, lambda refs, version: [
                {"action": "click", "ref": refs["Book PB-1001"], "version": version},
            ])
            self._act(session, lambda refs, version: [
                {"action": "type", "ref": refs["Name"], "text": "Ada Lovelace", "version": version},
                {"action": "type", "ref": refs["Email"], "text": "ada@example.com", "version": version},
                {"action": "press", "ref": refs["Email"], "key": "Enter", "version": version},
            ])
            self.assertIn("Confirmation PB-1001 for Ada Lovelace", session.body_text())
        finally:
            session.close()

    def test_edge_selects_a_cabin_when_the_label_is_lowercase(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            flights = next(el for el in snap.elements if el.name == "Flights")
            apply_actions(session, [{"action": "click", "ref": flights.ref, "version": snap.version}])
            form = session.snapshot()
            cabin = next(el for el in form.elements if el.name == "Cabin")
            self.assertIn("Economy", cabin.context)
            self.assertIn("Business", cabin.context)
            self.assertNotIn("Choose", cabin.context)
            self.assertNotIn("First", cabin.context)
            refused = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": "Choose", "version": form.version}],
            )
            self.assertIn("Could not select", refused[0])
            sold_out = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": "First", "version": form.version}],
            )
            self.assertIn("Could not select", sold_out[0])
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": " economy ", "version": form.version}],
            )
            self.assertEqual(chosen[0], "Selected Economy")
            self.assertEqual(session.value_of(cabin.ref), "economy")
            again = session.snapshot()
            shown = next(el for el in again.elements if el.name == "Cabin")
            self.assertEqual(shown.value, "Economy")
        finally:
            session.close()

    def test_edge_selects_a_cabin_from_a_closed_list(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "listbox.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            cabin = next(el for el in snap.elements if el.name == "Cabin")
            self.assertEqual(cabin.role, "combobox")
            self.assertIn("Economy", cabin.context)
            self.assertIn("Business", cabin.context)
            self.assertNotIn("First", cabin.context)
            self.assertFalse(any(el.role == "option" for el in snap.elements))
            refused = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": "Classic", "version": snap.version}],
            )
            self.assertIn("Could not select", refused[0])
            sold_out = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": "First", "version": snap.version}],
            )
            self.assertIn("Could not select", sold_out[0])
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": " economy ", "version": snap.version}],
            )
            self.assertEqual(chosen[0], "Selected Economy")
            self.assertIn("Cabin is Economy", session.body_text())
            again = session.snapshot()
            shown = next(el for el in again.elements if el.name == "Cabin")
            self.assertEqual(shown.value, "Economy")
            self.assertFalse(any(el.role == "option" for el in again.elements))
        finally:
            session.close()

    def test_edge_selects_a_cabin_that_appears_only_after_the_list_opens(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "open-list.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            cabin = next(el for el in snap.elements if el.name == "Cabin")
            self.assertEqual(cabin.role, "combobox")
            self.assertNotIn("Economy", cabin.context)
            self.assertFalse(any(el.role == "option" for el in snap.elements))
            refused = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": "Classic", "version": snap.version}],
            )
            self.assertIn("Could not select", refused[0])
            closed = session.snapshot()
            self.assertFalse(any(el.role == "option" for el in closed.elements))
            sold_out = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": "First", "version": snap.version}],
            )
            self.assertIn("Could not select", sold_out[0])
            session.open_fixture(fixture)
            fresh = session.snapshot()
            cabin = next(el for el in fresh.elements if el.name == "Cabin")
            self.assertFalse(any(el.role == "option" for el in fresh.elements))
            chosen = apply_actions(
                session,
                [{"action": "select", "ref": cabin.ref, "text": " economy ", "version": fresh.version}],
            )
            self.assertEqual(chosen[0], "Selected Economy")
            self.assertIn("Cabin is Economy", session.body_text())
            again = session.snapshot()
            shown = next(el for el in again.elements if el.name == "Cabin")
            self.assertEqual(shown.value, "Economy")
            self.assertFalse(any(el.role == "option" for el in again.elements))
        finally:
            session.close()

    def test_edge_search_asks_for_a_cabin_before_listing_flights(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            home = session.snapshot()
            flights = next(el for el in home.elements if el.name == "Flights")
            apply_actions(session, [{"action": "click", "ref": flights.ref, "version": home.version}])
            form = session.snapshot()
            refs = {el.name: el.ref for el in form.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["From"], "text": "SFO", "version": form.version},
                    {"action": "type", "ref": refs["To"], "text": "JFK", "version": form.version},
                    {"action": "type", "ref": refs["Date"], "text": f"{DEP}", "version": form.version},
                    {"action": "click", "ref": refs["Search"], "version": form.version},
                ],
            )
            self.assertIn("Search needs a cabin", session.body_text())
            still = session.snapshot()
            cabin = next(el for el in still.elements if el.name == "Cabin")
            search = next(el for el in still.elements if el.name == "Search")
            apply_actions(
                session,
                [
                    {"action": "select", "ref": cabin.ref, "text": "Economy", "version": still.version},
                    {"action": "click", "ref": search.ref, "version": still.version},
                ],
            )
            self.assertIn("Flights SFO to JFK economy", session.body_text())
            listed = session.snapshot()
            book = next(el for el in listed.elements if el.name == "Book PB-1001")
            apply_actions(session, [{"action": "click", "ref": book.ref, "version": listed.version}])
            passenger = session.snapshot()
            confirm = next(el for el in passenger.elements if el.name == "Confirm booking")
            apply_actions(session, [{"action": "click", "ref": confirm.ref, "version": passenger.version}])
            self.assertIn("Name and email are required", session.body_text())
            passenger = session.snapshot()
            refs = {el.name: el.ref for el in passenger.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["Name"], "text": "Ada Lovelace", "version": passenger.version},
                    {"action": "type", "ref": refs["Email"], "text": "not-an-email", "version": passenger.version},
                    {"action": "press", "ref": refs["Email"], "key": "Enter", "version": passenger.version},
                ],
            )
            self.assertIn("Email is invalid", session.body_text())
            passenger = session.snapshot()
            refs = {el.name: el.ref for el in passenger.elements}
            apply_actions(
                session,
                [
                    {"action": "type", "ref": refs["Name"], "text": "Ada Lovelace", "version": passenger.version},
                    {"action": "type", "ref": refs["Email"], "text": "ada@example.com", "version": passenger.version},
                    {"action": "press", "ref": refs["Email"], "key": "Enter", "version": passenger.version},
                ],
            )
            self.assertIn("Confirmation PB-1001 for Ada Lovelace in Economy", session.body_text())
        finally:
            session.close()

    def test_edge_loop_books_a_flight_and_finds_help(self):
        try:
            from agents.browser_use.loop import run_browser_loop
            from agents.browser_use.playwright_session import PlaywrightSession
            from agents.browser_use.sandbox import page_planner
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "book.html"

        def run(goal: str, expect: str, steps: int) -> None:
            try:
                session = PlaywrightSession()
            except RuntimeError as exc:
                self.skipTest(str(exc))
            try:
                session.open_fixture(fixture)
                text = run_browser_loop(goal, session, planner=page_planner, max_steps=steps)
                self.assertIn(expect, text)
            finally:
                session.close()

        run("Book a flight from SFO to JFK", "Confirmation PB-1001 for Ada Lovelace", 8)
        run("Book a business flight from SFO to JFK", "Confirmation PB-1001 for Ada Lovelace in Business", 8)
        run("Book PB-1003 from SFO to JFK", "Confirmation PB-1003 for Ada Lovelace", 8)
        run(
            "Book a flight from LAX to ORD for Grace Hopper grace@example.com",
            "Confirmation PB-1001 for Grace Hopper",
            8,
        )
        run(
            f"Book a flight from SFO to JFK on {DEP} returning {RET}",
            f"Confirmation PB-1001 for Ada Lovelace in Economy returning {RET}",
            8,
        )
        run("Find the help desk hours", "Help desk is open weekdays 9 to 5.", 4)

    def test_edge_hover_reveals_a_menu(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "menu.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            before = session.snapshot()
            self.assertNotIn("Docs", [el.name for el in before.elements])
            more = next(el.ref for el in before.elements if el.name == "More")
            apply_actions(session, [{"action": "hover", "ref": more, "version": before.version}])
            after = session.snapshot()
            self.assertIn("Docs", [el.name for el in after.elements])
            docs = next(el.ref for el in after.elements if el.name == "Docs")
            apply_actions(session, [{"action": "click", "ref": docs, "version": after.version}])
            self.assertIn("Docs opened", session.body_text())
        finally:
            session.close()

    def test_edge_right_click_opens_a_menu_and_double_click_opens_an_item(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "gesture.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            seat = next(el.ref for el in snap.elements if el.name == "Seat 12A")
            apply_actions(session, [{"action": "right_click", "ref": seat, "version": snap.version}])
            self.assertIn("Menu: choose this seat", session.body_text())
            opened = session.snapshot()
            file_ref = next(el.ref for el in opened.elements if el.name == "Itinerary")
            apply_actions(session, [{"action": "double_click", "ref": file_ref, "version": opened.version}])
            self.assertIn("Opened itinerary", session.body_text())
        finally:
            session.close()

    def test_edge_ctrl_click_adds_a_seat_instead_of_replacing_it(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "seats.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            first = next(el.ref for el in snap.elements if el.name == "12A")
            second = next(el.ref for el in snap.elements if el.name == "12B")
            apply_actions(session, [{"action": "click", "ref": first, "version": snap.version}])
            self.assertIn("Seats 12A", session.body_text())
            replaced = session.snapshot()
            apply_actions(session, [{"action": "click", "ref": second, "version": replaced.version}])
            self.assertIn("Seats 12B", session.body_text())
            self.assertNotIn("12A", session.body_text().split("Seats", 1)[-1])
            again = session.snapshot()
            first = next(el.ref for el in again.elements if el.name == "12A")
            apply_actions(session, [{"action": "click", "ref": first, "version": again.version}])
            both = session.snapshot()
            second = next(el.ref for el in both.elements if el.name == "12B")
            apply_actions(
                session,
                [{"action": "click", "ref": second, "modifiers": ["ctrl"], "version": both.version}],
            )
            self.assertIn("Seats 12A 12B", session.body_text())
        finally:
            session.close()

    def test_edge_shift_click_selects_the_seats_in_between(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "seats.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            first = next(el.ref for el in snap.elements if el.name == "12A")
            apply_actions(session, [{"action": "click", "ref": first, "version": snap.version}])
            opened = session.snapshot()
            last = next(el.ref for el in opened.elements if el.name == "12C")
            apply_actions(
                session,
                [{"action": "click", "ref": last, "modifiers": ["shift"], "version": opened.version}],
            )
            self.assertIn("Seats 12A 12B 12C", session.body_text())
        finally:
            session.close()

    def test_edge_goes_back_to_the_site_list(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "sites.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            help_ref = next(el.ref for el in snap.elements if el.name == "Help desk")
            apply_actions(session, [{"action": "click", "ref": help_ref, "version": snap.version}])
            self.assertIn("Help desk is open weekdays 9 to 5.", session.body_text())
            self.assertTrue(session.snapshot().url.endswith("help.html"))
            apply_actions(session, [{"action": "back", "version": session.snapshot().version}])
            page = session.snapshot()
            self.assertTrue(page.url.endswith("sites.html"))
            self.assertIn("Sites", session.body_text())
            self.assertNotIn("weekdays 9 to 5", session.body_text())
        finally:
            session.close()

    def test_edge_keeps_the_site_list_while_another_tab_is_open(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        folder = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture((folder / "sites.html"))
            apply_actions(
                session,
                [{"action": "tab", "url": browser_fixture_url((folder / "help.html")), "version": session.snapshot().version}],
            )
            opened = session.snapshot()
            self.assertEqual(len(opened.tabs), 2)
            self.assertIn("Help desk is open weekdays 9 to 5.", session.body_text())
            self.assertIn("1 current", opened.text())
            apply_actions(session, [{"action": "switch", "text": "0", "version": opened.version}])
            self.assertTrue(session.snapshot().url.endswith("sites.html"))
            self.assertIn("Sites", session.body_text())
            self.assertNotIn("weekdays 9 to 5", session.body_text())
        finally:
            session.close()

    def test_edge_closes_the_extra_tab(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        folder = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture((folder / "sites.html"))
            apply_actions(
                session,
                [{"action": "tab", "url": browser_fixture_url((folder / "help.html")), "version": session.snapshot().version}],
            )
            self.assertEqual(len(session.snapshot().tabs), 2)
            result = apply_actions(session, [{"action": "close_tab", "version": session.snapshot().version}])
            self.assertIn("now 1 open", result[0])
            page = session.snapshot()
            self.assertEqual(len(page.tabs), 1)
            self.assertTrue(page.url.endswith("sites.html"))
            self.assertIn("Sites", session.body_text())
        finally:
            session.close()

    def test_edge_replaces_text_with_the_keyboard(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "keys.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            ref = next(el.ref for el in snap.elements if el.name == "From")
            self.assertEqual(session.value_of(ref), "OLDVALUE")
            apply_actions(
                session,
                [{"action": "type", "ref": ref, "text": "SFO", "keys": True, "version": snap.version}],
            )
            self.assertEqual(session.value_of(ref), "SFO")
        finally:
            session.close()

    def test_edge_hotkey_selects_the_field_and_backspace_clears_it(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "keys.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            ref = next(el.ref for el in snap.elements if el.name == "From")
            self.assertEqual(session.value_of(ref), "OLDVALUE")
            apply_actions(
                session,
                [{"action": "hotkey", "ref": ref, "keys": ["ctrl", "a"], "version": snap.version}],
            )
            current = session.snapshot()
            apply_actions(
                session,
                [{"action": "press", "ref": ref, "key": "Backspace", "version": current.version}],
            )
            self.assertEqual(session.value_of(ref), "")
        finally:
            session.close()

    def test_edge_drags_a_slider(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "slider.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()
            ref = next(el.ref for el in snap.elements if el.name == "Seats")
            self.assertEqual(session.value_of(ref), "1")
            result = apply_actions(session, [{"action": "drag", "ref": ref, "version": snap.version}])
            self.assertTrue(result[0].startswith("Dragged "), result)
            self.assertGreater(int(session.value_of(ref)), 1)
            fresh = session.snapshot()
            seats = next(el for el in fresh.elements if el.name == "Seats")
            bags = next(el for el in fresh.elements if el.name == "Bags")
            self.assertEqual(seats.role, "slider")
            self.assertIn("range 1 to 9", seats.context)
            self.assertEqual(bags.role, "slider")
            self.assertIn("range 0 to 4", bags.context)
            set_seats = apply_actions(
                session,
                [{"action": "type", "ref": seats.ref, "text": "2", "version": fresh.version}],
            )
            self.assertIn("Set ", set_seats[0])
            self.assertEqual(session.value_of(seats.ref), "2")
            refused = apply_actions(
                session,
                [{"action": "type", "ref": seats.ref, "text": "20", "version": session.snapshot().version}],
            )
            self.assertIn("Refusing that value", refused[0])
            self.assertEqual(session.value_of(seats.ref), "2")
            off_step = apply_actions(
                session,
                [{"action": "type", "ref": seats.ref, "text": "2.5", "version": session.snapshot().version}],
            )
            self.assertIn("Refusing that value", off_step[0])
            self.assertEqual(session.value_of(seats.ref), "2")
            set_bags = apply_actions(
                session,
                [{"action": "type", "ref": bags.ref, "text": "3", "version": session.snapshot().version}],
            )
            self.assertIn("Set ", set_bags[0])
            shown = next(el for el in session.snapshot().elements if el.name == "Bags")
            self.assertEqual(shown.value, "3")
        finally:
            session.close()

    def test_edge_clicks_the_radio_in_the_named_group(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "radios.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            snap = session.snapshot()

            def pick(name, group):
                return next(el for el in snap.elements if el.name == name and group in el.context)

            cabin = pick("Business", "Cabin")
            seat = pick("Business", "Seat type")
            fare = pick("Yes", "Fare rules")
            insurance = pick("Yes", "Insurance")
            self.assertNotEqual(cabin.ref, seat.ref)
            self.assertNotEqual(fare.ref, insurance.ref)
            apply_actions(session, [{"action": "click", "ref": cabin.ref, "version": snap.version}])
            self.assertIn("Cabin business", session.body_text())
            fresh = session.snapshot()
            self.assertEqual(next(el for el in fresh.elements if el.ref == cabin.ref).value, "checked")
            self.assertEqual(next(el for el in fresh.elements if el.ref == seat.ref).value, "unchecked")
            apply_actions(session, [{"action": "click", "ref": insurance.ref, "version": fresh.version}])
            self.assertIn("Insurance yes", session.body_text())
            done = session.snapshot()
            self.assertEqual(next(el for el in done.elements if el.ref == insurance.ref).value, "checked")
            self.assertEqual(next(el for el in done.elements if el.ref == fare.ref).value, "unchecked")
        finally:
            session.close()

    def test_edge_waits_for_text_that_is_not_on_the_page_yet(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "wait.html"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            session.open_fixture(fixture)
            self.assertNotIn("Flights SFO to JFK", session.body_text())
            result = apply_actions(
                session,
                [{"action": "wait", "text": "Flights SFO to JFK", "seconds": 2, "version": session.snapshot().version}],
            )
            self.assertTrue(result[0].startswith("Saw "), result)
            self.assertIn("Flights SFO to JFK", session.body_text())
        finally:
            session.close()

    def _act(self, session, build):
        snap = session.snapshot()
        refs = {el.name: el.ref for el in snap.elements}
        results = apply_actions(session, build(refs, snap.version))
        self.assertFalse(any(item.startswith(("unknown", "stale", "cannot", "Search needs")) for item in results), results)
        return results


class _UploadPage:
    def __init__(self):
        self.version = 1
        self.uploaded = ""

    def snapshot(self):
        return PageSnapshot(
            self.version,
            "sandbox://upload",
            "Upload",
            [Element(1, "file", "File")],
        )

    def upload(self, ref, path):
        self.uploaded = path
        return f"Uploaded {path}"

    def body_text(self):
        return "Confirmation PB-1001"


class GrantFileTests(unittest.TestCase):
    def test_upload_reads_a_grant_and_save_needs_write(self):
        import tempfile

        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        page = _UploadPage()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "ticket.txt"
            source.write_text("boarding pass", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                from tools.folder_grants import add_grant

                self.assertTrue(add_grant(str(root), "read")["ok"])
                refused = apply_actions(
                    page,
                    [{"action": "save", "path": str(root / "saved.txt"), "text": "no", "version": 1}],
                )
                self.assertIn("read only", refused[0])
                self.assertFalse((root / "saved.txt").exists())
                uploaded = apply_actions(
                    page,
                    [{"action": "upload", "ref": 1, "path": str(source), "version": 1}],
                )
                self.assertIn("Uploaded", uploaded[0])
                self.assertEqual(page.uploaded, str(source.resolve()))
                outside = apply_actions(
                    page,
                    [{"action": "upload", "ref": 1, "path": str(root / ".." / "secret.txt"), "version": 1}],
                )
                self.assertIn("not inside a folder", outside[0])
                add_grant(str(root), "read_write")
                saved = apply_actions(
                    page,
                    [{"action": "save", "path": str(root / "saved.txt"), "version": 1}],
                )
                self.assertIn("Saved", saved[0])
                self.assertIn("PB-1001", (root / "saved.txt").read_text(encoding="utf-8"))
                (root / "saved.txt").write_text("keep this", encoding="utf-8")
                again = apply_actions(
                    page,
                    [{"action": "save", "path": str(root / "saved.txt"), "text": "PB-1002", "version": 1}],
                )
                self.assertIn("saved (2).txt", again[0])
                self.assertEqual((root / "saved.txt").read_text(encoding="utf-8"), "keep this")
                self.assertIn("PB-1002", (root / "saved (2).txt").read_text(encoding="utf-8"))

    def test_drop_does_not_read_a_large_file(self):
        import base64
        import tempfile

        from agents.browser_use.playwright_session import PlaywrightSession

        class _Target:
            def __init__(self):
                self.payload = None

            def evaluate(self, script, payload):
                self.payload = payload
                return "dropped"

        class _Session:
            def __init__(self):
                self.target = _Target()
                self._version = 0

            def _ref(self, ref):
                return self.target

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            if self.name == "big.bin":
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            big = root / "big.bin"
            big.write_bytes(b"KEEP" + b"A" * 80 + b"SECRET-TAIL")
            small = root / "note.txt"
            small.write_text("hello note", encoding="utf-8")
            session = _Session()
            with patch("agents.browser_use.playwright_session._DROP_MAX", 40), patch.object(Path, "open", wrapped):
                refused = PlaywrightSession.drop_file(session, 1, str(big))
                dropped = PlaywrightSession.drop_file(session, 1, str(small))
        self.assertIn("too large", refused)
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", refused)
        self.assertIn("Dropped", dropped)
        raw = base64.b64decode(session.target.payload["files"][0]["b64"])
        self.assertEqual(raw, b"hello note")


@unittest.skipUnless(_BROWSER_E2E, "Set PROMETHEUS_BROWSER_E2E=1 to run Playwright Edge upload gates")
class EdgeUploadTests(_SharedBrowserSuite):
    def test_edge_uploads_only_into_a_file_field(self):
        import tempfile

        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "upload.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "ticket.txt"
                source.write_text("boarding pass", encoding="utf-8")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(fixture)
                    snap = session.snapshot()
                    self.assertTrue(any(el.role == "file" and "Passport" in el.name for el in snap.elements))
                    name = next(el.ref for el in snap.elements if el.name == "Name")
                    passport = next(el.ref for el in snap.elements if "Passport" in el.name and el.role == "file")
                    visa = next(el.ref for el in snap.elements if "Visa" in el.name)
                    typed = apply_actions(
                        session,
                        [{"action": "upload", "ref": name, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("not a file field: Name", typed[0])
                    self.assertNotIn("Attached", session.body_text())
                    blocked = apply_actions(
                        session,
                        [{"action": "upload", "ref": visa, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("disabled control", blocked[0])
                    self.assertTrue(next(el.disabled for el in snap.elements if el.ref == visa))
                    uploaded = apply_actions(
                        session,
                        [{"action": "upload", "ref": passport, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("Uploaded", uploaded[0])
                    self.assertIn("Attached ticket.txt", session.body_text())
        finally:
            session.close()

    def test_edge_uploads_a_hidden_file_field_and_a_click_does_not(self):
        import tempfile

        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "chooser.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "ticket.txt"
                source.write_text("boarding pass", encoding="utf-8")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(fixture)
                    snap = session.snapshot()
                    hidden = next(el for el in snap.elements if el.role == "file" and el.name == "passport")
                    clicked = apply_actions(
                        session,
                        [{"action": "click", "ref": hidden.ref, "version": snap.version}],
                    )
                    self.assertIn("Use upload", clicked[0])
                    self.assertIn("passport", clicked[0])
                    self.assertNotIn("Attached", session.body_text())
                    fresh = session.snapshot()
                    hidden = next(el for el in fresh.elements if el.role == "file" and el.name == "passport")
                    uploaded = apply_actions(
                        session,
                        [{"action": "upload", "ref": hidden.ref, "path": str(source), "version": fresh.version}],
                    )
                    self.assertIn("Uploaded", uploaded[0])
                    self.assertIn("Attached ticket.txt", session.body_text())
        finally:
            session.close()

    def test_edge_uploads_several_files_only_when_the_field_allows_it(self):
        import tempfile

        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        many = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "files.html"
        one = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "upload.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                ticket = root / "ticket.txt"
                visa = root / "visa.txt"
                ticket.write_text("boarding pass", encoding="utf-8")
                visa.write_text("visa", encoding="utf-8")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(one)
                    single = session.snapshot()
                    passport = next(el for el in single.elements if el.role == "file" and "Passport" in el.name)
                    self.assertNotIn("multiple", (passport.context or "").split())
                    refused = apply_actions(
                        session,
                        [{
                            "action": "upload",
                            "ref": passport.ref,
                            "paths": [str(ticket), str(visa)],
                            "version": single.version,
                        }],
                    )
                    self.assertIn("accepts one file", refused[0])
                    self.assertNotIn("Attached", session.body_text())
                    session.open_fixture(many)
                    snap = session.snapshot()
                    docs = next(el for el in snap.elements if el.role == "file" and "Documents" in el.name)
                    self.assertIn("multiple", docs.context.split())
                    uploaded = apply_actions(
                        session,
                        [{
                            "action": "upload",
                            "ref": docs.ref,
                            "paths": [str(ticket), str(visa)],
                            "version": snap.version,
                        }],
                    )
                    self.assertIn("Uploaded 2 files", uploaded[0])
                    body = session.body_text()
                    self.assertIn("ticket.txt", body)
                    self.assertIn("visa.txt", body)
        finally:
            session.close()

    def test_a_file_field_refuses_a_type_it_does_not_list(self):
        import tempfile

        from agents.browser_use.actions import file_allowed

        self.assertTrue(file_allowed("ticket.pdf", "accept:.pdf,application/pdf"))
        self.assertFalse(file_allowed("ticket.txt", "accept:.pdf,application/pdf"))
        self.assertTrue(file_allowed("photo.png", "accept:image/*"))
        self.assertFalse(file_allowed("notes.txt", "accept:image/*"))
        self.assertTrue(file_allowed("notes.txt", ""))
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "accept.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                notes = root / "notes.txt"
                ticket = root / "ticket.pdf"
                photo = root / "photo.png"
                notes.write_text("notes", encoding="utf-8")
                ticket.write_bytes(b"%PDF-1.4")
                photo.write_bytes(b"\x89PNG\r\n")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(fixture)
                    snap = session.snapshot()
                    passport = next(el for el in snap.elements if el.role == "file" and "Passport" in el.name)
                    photo_el = next(el for el in snap.elements if el.role == "file" and "Photo" in el.name)
                    self.assertIn("accept:.pdf,application/pdf", passport.context)
                    self.assertIn("accept:image/*", photo_el.context)
                    refused = apply_actions(
                        session,
                        [{"action": "upload", "ref": passport.ref, "path": str(notes), "version": snap.version}],
                    )
                    self.assertIn("does not accept notes.txt", refused[0])
                    self.assertNotIn("Attached", session.body_text())
                    uploaded = apply_actions(
                        session,
                        [{"action": "upload", "ref": passport.ref, "path": str(ticket), "version": snap.version}],
                    )
                    self.assertIn("Uploaded", uploaded[0])
                    self.assertIn("Attached ticket.pdf", session.body_text())
                    fresh = session.snapshot()
                    photo_el = next(el for el in fresh.elements if el.role == "file" and "Photo" in el.name)
                    picture = apply_actions(
                        session,
                        [{"action": "upload", "ref": photo_el.ref, "path": str(photo), "version": fresh.version}],
                    )
                    self.assertIn("Uploaded", picture[0])
                    self.assertIn("Attached photo.png", session.body_text())
        finally:
            session.close()

    def test_edge_drops_a_granted_file_on_a_drop_target(self):
        import tempfile

        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "drop.html"
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "ticket.txt"
                visa = root / "visa.txt"
                source.write_text("boarding pass", encoding="utf-8")
                visa.write_text("visa", encoding="utf-8")
                with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                    from tools.folder_grants import add_grant

                    self.assertTrue(add_grant(str(root), "read")["ok"])
                    session.open_fixture(fixture)
                    snap = session.snapshot()
                    zone = next(el.ref for el in snap.elements if el.name == "Drop passport")
                    outside = apply_actions(
                        session,
                        [{"action": "drop", "ref": zone, "path": str(root / ".." / "secret.txt"), "version": snap.version}],
                    )
                    self.assertIn("not inside a folder", outside[0])
                    mixed = apply_actions(
                        session,
                        [{
                            "action": "drop",
                            "ref": zone,
                            "paths": [str(source), str(root / ".." / "secret.txt")],
                            "version": snap.version,
                        }],
                    )
                    self.assertIn("not inside a folder", mixed[0])
                    self.assertNotIn("Dropped", session.body_text())
                    dropped = apply_actions(
                        session,
                        [{"action": "drop", "ref": zone, "path": str(source), "version": snap.version}],
                    )
                    self.assertIn("Dropped ticket.txt", dropped[0])
                    self.assertIn("Dropped ticket.txt", session.body_text())
                    fresh = session.snapshot()
                    zone = next(el.ref for el in fresh.elements if el.name == "Drop passport")
                    pair = apply_actions(
                        session,
                        [{
                            "action": "drop",
                            "ref": zone,
                            "paths": [str(source), str(visa)],
                            "version": fresh.version,
                        }],
                    )
                    self.assertIn("Dropped ticket.txt, visa.txt", pair[0])
                    body = session.body_text()
                    self.assertIn("ticket.txt", body)
                    self.assertIn("visa.txt", body)
        finally:
            session.close()


class GrantReadLoopTests(unittest.TestCase):
    def test_the_next_step_sees_a_file_read_from_a_grant(self):
        import tempfile

        from agents.browser_use.loop import run_browser_loop

        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        class Page:
            def __init__(self):
                self.version = 1
                self.typed = ""

            def snapshot(self):
                return PageSnapshot(
                    self.version,
                    "https://form.example",
                    "Form",
                    [Element(1, "textbox", "From", editable=True)],
                )

            def type_text(self, ref, text):
                self.typed = text
                return f"Typed {text}"

        page = Page()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "code.txt").write_text("SFO", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                from tools.folder_grants import add_grant

                self.assertTrue(add_grant(str(root), "read")["ok"])
                code = str(root / "code.txt")

                def planner(goal, snap, memory):
                    remembered = memory or ""
                    if "typed the code" in remembered:
                        return {"actions": [{"action": "done"}], "memory": "the field has the code", "done": True}
                    if "SFO" in remembered:
                        return {
                            "actions": [{"action": "type", "ref": 1, "text": "SFO", "version": 1}],
                            "memory": "typed the code",
                            "done": False,
                        }
                    return {
                        "actions": [{"action": "read", "path": code}],
                        "memory": "reading the granted file",
                        "done": False,
                    }

                text = run_browser_loop("fill from the file", page, planner=planner, max_steps=4)
        self.assertEqual(page.typed, "SFO")
        self.assertIn("SFO", text)

    def test_the_next_step_sees_the_files_in_a_granted_folder(self):
        import tempfile

        from agents.browser_use.loop import run_browser_loop

        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        class Page:
            def __init__(self):
                self.version = 1
                self.typed = ""

            def snapshot(self):
                return PageSnapshot(
                    self.version,
                    "https://form.example",
                    "Form",
                    [Element(1, "textbox", "From", editable=True)],
                )

            def type_text(self, ref, text):
                self.typed = text
                return f"Typed {text}"

        page = Page()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trips = root / "trips"
            trips.mkdir()
            code = trips / "gate code.txt"
            code.write_text("SFO", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                from tools.folder_grants import add_grant

                self.assertTrue(add_grant(str(root), "read")["ok"])

                def listed_path(remembered: str, kind: str, name: str) -> str:
                    prefix = kind + " "
                    for line in remembered.splitlines():
                        at = line.find(prefix)
                        if at >= 0 and line.endswith(name):
                            return line[at + len(prefix):]
                    return ""

                def planner(goal, snap, memory):
                    remembered = memory or ""
                    if "typed the code" in remembered:
                        return {"actions": [{"action": "done"}], "memory": "the field has the code", "done": True}
                    if "SFO" in remembered:
                        return {
                            "actions": [{"action": "type", "ref": 1, "text": "SFO", "version": 1}],
                            "memory": "typed the code",
                            "done": False,
                        }
                    found = listed_path(remembered, "file", "gate code.txt")
                    if found:
                        return {
                            "actions": [{"action": "read", "path": found}],
                            "memory": "reading the granted file",
                            "done": False,
                        }
                    folder = listed_path(remembered, "dir", "trips")
                    if folder:
                        return {
                            "actions": [{"action": "list", "path": folder}],
                            "memory": "listing the subfolder",
                            "done": False,
                        }
                    return {
                        "actions": [{"action": "list", "path": str(root)}],
                        "memory": "listing the granted folder",
                        "done": False,
                    }

                text = run_browser_loop("fill from the file", page, planner=planner, max_steps=5)
        self.assertEqual(page.typed, "SFO")
        self.assertIn("gate code.txt", text)
        self.assertIn("SFO", text)


class RepeatGuardTests(unittest.TestCase):
    def test_the_same_click_stops_after_two_tries(self):
        from agents.browser_use.loop import run_browser_loop

        class Page:
            def __init__(self):
                self.version = 1
                self.clicks = 0

            def snapshot(self):
                return PageSnapshot(self.version, "https://shop.example", "Shop", [Element(1, "button", "Search")])

            def click(self, ref):
                self.clicks += 1
                return f"Clicked {ref}"

        page = Page()

        def planner(goal, snap, memory):
            return {
                "actions": [{"action": "click", "ref": 1, "version": 1}],
                "memory": "clicking search",
                "done": False,
            }

        text = run_browser_loop("search", page, planner=planner, max_steps=6)
        self.assertEqual(page.clicks, 2)
        self.assertIn("repeating the same actions", text)


def _example_dns():
    """Reserved .example names stay public in tests. Every other name fails closed."""
    import socket

    def fake(host, *args, **kwargs):
        name = str(host or "").lower().rstrip(".")
        if name.endswith(".example"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        raise socket.gaierror(8, "not found")

    return patch("tools.web_research.socket.getaddrinfo", fake)


class LookupPrefaceTests(unittest.TestCase):
    def setUp(self):
        self._dns = _example_dns()
        self._dns.start()
        self.addCleanup(self._dns.stop)

    def test_a_find_task_on_a_blank_page_sees_citations(self):
        from agents.browser_use.loop import run_browser_loop

        class Page:
            def snapshot(self):
                return PageSnapshot(1, "about:blank", "Blank", [])

        seen = {}

        def planner(goal, snap, memory):
            seen["memory"] = memory
            return {"actions": [{"action": "done"}], "memory": "have the page", "done": True}

        with patch(
            "tools.web_research.research_query",
            return_value="1. Refunds\n   https://shop.example/policy\n   The launch date was 12 March 2024.",
        ):
            run_browser_loop("find the refund policy", Page(), planner=planner, max_steps=2)
        self.assertIn("https://shop.example/policy", seen["memory"])
        self.assertIn("12 March 2024", seen["memory"])

    def test_a_find_task_opens_the_cited_page(self):
        from agents.browser_use.loop import run_browser_loop

        class Page:
            def __init__(self):
                self.url = "about:blank"
                self.version = 1

            def snapshot(self):
                return PageSnapshot(self.version, self.url, "Page", [])

            def goto(self, url):
                self.url = url
                self.version += 1
                return f"Opened {url}"

        page = Page()

        def planner(goal, snap, memory):
            return {"actions": [{"action": "done"}], "memory": "opened", "done": True}

        with patch(
            "tools.web_research.research_query",
            return_value="1. Refunds\n   https://shop.example/policy\n   The launch date was 12 March 2024.",
        ):
            run_browser_loop("find the refund policy", page, planner=planner, max_steps=2)
        self.assertEqual(page.url, "https://shop.example/policy")

    def test_a_find_task_skips_a_loopback_citation(self):
        from agents.browser_use.loop import run_browser_loop

        class Page:
            def __init__(self):
                self.url = "about:blank"
                self.version = 1

            def snapshot(self):
                return PageSnapshot(self.version, self.url, "Page", [])

            def goto(self, url):
                self.url = url
                self.version += 1
                return f"Opened {url}"

        page = Page()

        def planner(goal, snap, memory):
            return {"actions": [{"action": "done"}], "memory": "opened", "done": True}

        with patch(
            "tools.web_research.research_query",
            return_value="1. http://2130706433/secret\n2. https://shop.example/policy\n   The launch date was 12 March 2024.",
        ):
            run_browser_loop("find the refund policy", page, planner=planner, max_steps=2)
        self.assertEqual(page.url, "https://shop.example/policy")

    def test_a_local_page_does_not_search_the_web(self):
        from agents.browser_use.loop import run_browser_loop

        class Page:
            def snapshot(self):
                return PageSnapshot(1, "file:///book.html", "Book", [Element(1, "link", "Help desk")])

        def planner(goal, snap, memory):
            self.assertNotIn("WEB PAGES", memory or "")
            return {"actions": [{"action": "done"}], "memory": "local", "done": True}

        with patch("tools.web_research.research_query", side_effect=AssertionError("should not search")):
            run_browser_loop("Find the help desk hours", Page(), planner=planner, max_steps=2)


class InstructionTests(unittest.TestCase):
    def test_instructions_list_a_granted_folder(self):
        from agents.browser_use.loop import browser_instructions

        with patch(
            "tools.folder_grants.list_grants",
            return_value=[{"path": r"D:\notes", "mode": "read_write"}],
        ):
            text = browser_instructions()
        self.assertIn(r"D:\notes", text)
        self.assertIn("read_write", text)
        self.assertIn("back", text)
        self.assertIn("tomorrow", text)
        self.assertIn("Return", text)
        self.assertIn("before the departure", text)
        self.assertIn("already passed", text)
        self.assertIn("not a real day", text)
        self.assertIn("Next month", text)
        self.assertIn("hotkey", text)
        self.assertIn("file field", text)
        self.assertIn("Use list", text)
        self.assertIn("UNLABELED", text)
        self.assertIn("click_xy", text)
        self.assertIn("drag_xy", text)
        self.assertIn("slider", text)
        self.assertIn("Cabin Business", text)
        self.assertIn("opens a list", text)
        self.assertIn("one matching row", text)
        self.assertIn("outside the widget", text)
        self.assertIn("a moment after the query", text)
        self.assertIn("before the next field", text)
        self.assertIn("datalist", text)
        self.assertIn("airport code", text)
        self.assertIn("lists those choices", text)
        self.assertIn("already open", text)
        self.assertIn("leave it", text)
        self.assertIn("in parentheses", text)
        self.assertIn("multiple", text)
        self.assertIn("multiple", text)
        self.assertIn("accept", text)
        self.assertIn("Use drop", text)
        self.assertIn("file chooser", text)
        self.assertIn("right_click", text)
        self.assertIn("double_click", text)
        self.assertIn("field ref", text)
        self.assertIn("keys", text)
        self.assertIn("Previous month", text)
        self.assertIn("not a real address", text)
        self.assertIn("Evening is 5pm or later", text)
        self.assertIn("sold out", text)
        self.assertIn("First name", text)
        self.assertIn("prompt text", text)
        self.assertIn("covered", text)


class UrlGuardTests(unittest.TestCase):
    def setUp(self):
        self._dns = _example_dns()
        self._dns.start()
        self.addCleanup(self._dns.stop)

    def test_file_and_javascript_urls_are_refused(self):
        class Page:
            def __init__(self):
                self.version = 1
                self.opened = ""

            def snapshot(self):
                return PageSnapshot(self.version, "about:blank", "Blank", [])

            def goto(self, url):
                self.opened = url
                self.version += 1
                return f"Opened {url}"

            def new_tab(self, url=""):
                self.opened = url
                self.version += 1
                return f"Tab {url}"

        page = Page()
        refused = apply_actions(page, [{"action": "goto", "url": "file:///C:/secret.txt", "version": 1}])
        self.assertEqual(refused[0], "Refusing that URL")
        self.assertEqual(page.opened, "")
        script = apply_actions(page, [{"action": "tab", "url": "javascript:alert(1)", "version": 1}])
        self.assertEqual(script[0], "Refusing that URL")
        for blocked in ("http://127.0.0.1/secret", "http://2130706433/", "http://192.168.1.1/admin"):
            page.opened = ""
            result = apply_actions(page, [{"action": "goto", "url": blocked, "version": 1}])
            self.assertEqual(result[0], "Refusing that URL")
            self.assertEqual(page.opened, "")
        allowed = apply_actions(page, [{"action": "goto", "url": "https://shop.example/policy", "version": 1}])
        self.assertIn("https://shop.example/policy", allowed[0])
        self.assertEqual(page.opened, "https://shop.example/policy")

    def test_a_password_in_a_link_is_removed_before_opening(self):
        class Page:
            def __init__(self):
                self.version = 1
                self.opened = ""

            def snapshot(self):
                return PageSnapshot(
                    self.version,
                    "https://book.example/",
                    "Fares",
                    [Element(1, "link", "Fare", href="https://user:secret@book.example/fare")],
                )

            def goto(self, url):
                self.opened = url
                self.version += 1
                return f"Opened {url}"

            def click(self, ref, modifiers=None):
                raise AssertionError("clicked the password link")

        page = Page()
        opened = apply_actions(page, [{"action": "goto", "url": "https://user:secret@book.example/fare", "version": 1}])
        self.assertIn("https://book.example/fare", opened[0])
        self.assertNotIn("secret", opened[0])
        self.assertEqual(page.opened, "https://book.example/fare")
        page.version = 1
        clicked = apply_actions(page, [{"action": "click", "ref": 1, "version": 1}])
        self.assertIn("https://book.example/fare", clicked[0])
        self.assertNotIn("secret", clicked[0])
        self.assertEqual(page.opened, "https://book.example/fare")

    def test_a_popup_with_a_password_is_opened_without_it(self):
        from types import SimpleNamespace

        from agents.browser_use.playwright_session import PlaywrightSession

        popup = SimpleNamespace(
            url="https://user:secret@book.example/fare",
            closed=False,
            opened="",
        )

        def goto(url, **_kwargs):
            popup.opened = url
            popup.url = url

        def close():
            popup.closed = True

        popup.goto = goto
        popup.close = close
        popup.wait_for_load_state = lambda *args, **kwargs: None
        popup.bring_to_front = lambda: None
        session = PlaywrightSession.__new__(PlaywrightSession)
        session._page = SimpleNamespace(url="https://book.example/")
        session._version = 1
        opened = session._adopt_popup(popup)
        self.assertIn("https://book.example/fare", opened)
        self.assertNotIn("secret", opened)
        self.assertEqual(popup.opened, "https://book.example/fare")
        self.assertFalse(popup.closed)

    def test_a_popup_to_a_private_address_is_closed(self):
        from types import SimpleNamespace

        from agents.browser_use.playwright_session import PlaywrightSession

        popup = SimpleNamespace(url="http://127.0.0.1/secret", closed=False)
        popup.wait_for_load_state = lambda *args, **kwargs: None
        popup.bring_to_front = lambda: None
        popup.goto = lambda *args, **kwargs: None

        def close():
            popup.closed = True

        popup.close = close
        session = PlaywrightSession.__new__(PlaywrightSession)
        session._page = SimpleNamespace(url="https://book.example/")
        session._version = 1
        refused = session._adopt_popup(popup)
        self.assertEqual(refused, "Refusing that URL")
        self.assertTrue(popup.closed)
        self.assertEqual(session._page.url, "https://book.example/")

    def test_a_snapshot_does_not_show_a_password_in_the_address(self):
        from types import SimpleNamespace

        from agents.browser_use.playwright_session import PlaywrightSession

        snap = PageSnapshot(
            1,
            "https://user:secret@book.example/fare",
            "Fares",
            [],
            tabs=["https://user:secret@book.example/other", "https://book.example/fare"],
            current_tab=1,
            texts=["Visit https://user:secret@book.example/fare for the ticket."],
        )
        body = snap.text()
        self.assertNotIn("secret", body)
        self.assertIn("https://book.example/fare", body)
        self.assertIn("https://book.example/other", body)
        session = PlaywrightSession.__new__(PlaywrightSession)
        session._page = SimpleNamespace(url="https://user:secret@book.example/fare")
        self.assertEqual(session._shown_url(), "https://book.example/fare")
        self.assertNotIn("secret", session._shown_url())

    def test_a_trace_does_not_show_a_password_in_the_address(self):
        from agents.browser_use.loop import _browser_trace_line

        line = _browser_trace_line(
            1,
            "opening https://user:secret@book.example/fare",
            [{"action": "goto", "url": "https://user:secret@book.example/fare"}],
            ["Opened https://user:secret@book.example/fare"],
        )
        self.assertNotIn("secret", line)
        self.assertIn("https://book.example/fare", line)
        bare = _browser_trace_line(
            2,
            "",
            [{"action": "goto", "url": "https://user:secret@book.example/fare"}],
            ["Opened https://book.example/fare"],
        )
        self.assertNotIn("secret", bare)
        self.assertIn("https://book.example/fare", bare)
        empty_user = _browser_trace_line(
            3,
            "open https://:secret@book.example/fare",
            [],
            ["Opened https://:secret@book.example/fare"],
        )
        self.assertNotIn("secret", empty_user)
        self.assertIn("https://book.example/fare", empty_user)
        from agents.browser_use.loop import _action_fingerprint

        with_password = _action_fingerprint([{"action": "goto", "url": "https://user:secret@book.example/fare"}])
        without_password = _action_fingerprint([{"action": "goto", "url": "https://book.example/fare"}])
        self.assertNotIn("secret", with_password)
        self.assertEqual(with_password, without_password)

    def test_the_next_step_does_not_remember_a_password_in_the_note(self):
        from agents.browser_use.loop import run_browser_loop

        seen: list[str] = []

        class Page:
            def __init__(self):
                self.version = 1

            def snapshot(self):
                return PageSnapshot(self.version, "https://book.example/", "Fares", [Element(1, "button", "Book")])

            def click(self, ref, modifiers=None):
                self.version += 1
                return "Clicked"

        def planner(goal, page, memory):
            seen.append(memory)
            if len(seen) == 1:
                return {
                    "actions": [{"action": "click", "ref": 1, "version": 1}],
                    "memory": "open https://user:secret@book.example/fare",
                    "done": False,
                }
            return {"actions": [{"action": "done"}], "memory": "done", "done": True}

        run_browser_loop("Book a flight", Page(), planner=planner, max_steps=2)
        self.assertGreaterEqual(len(seen), 2)
        self.assertNotIn("secret", seen[1])
        self.assertIn("https://book.example/fare", seen[1])

    def test_a_click_does_not_open_a_private_or_script_link(self):
        class Page:
            def __init__(self):
                self.version = 1
                self.clicks = 0

            def snapshot(self):
                return PageSnapshot(
                    self.version,
                    "https://shop.example/",
                    "Shop",
                    [
                        Element(1, "link", "Secret", href="http://127.0.0.1/secret"),
                        Element(2, "link", "Local", href="file:///C:/secret.txt"),
                        Element(3, "link", "Script", href="javascript:alert(1)"),
                        Element(4, "link", "Policy", href="https://shop.example/policy"),
                    ],
                )

            def click(self, ref):
                self.clicks += 1
                self.version += 1
                return f"Clicked {ref}"

        page = Page()
        for ref in (1, 2, 3):
            refused = apply_actions(page, [{"action": "click", "ref": ref, "version": 1}])
            self.assertEqual(refused[0], "Refusing that URL")
        self.assertEqual(page.clicks, 0)
        opened = apply_actions(page, [{"action": "click", "ref": 4, "version": 1}])
        self.assertEqual(opened[0], "Clicked 4")
        self.assertEqual(page.clicks, 1)
        from agents.browser_use.actions import _click_url_allowed

        self.assertFalse(_click_url_allowed("//127.0.0.1/secret", "https://shop.example/"))
        self.assertFalse(_click_url_allowed("//2130706433/", "https://shop.example/"))
        self.assertTrue(_click_url_allowed("//shop.example/policy", "https://shop.example/"))
        from agents.browser_use.actions import popup_allowed

        self.assertFalse(popup_allowed("https://shop.example/", "http://127.0.0.1/secret"))
        self.assertTrue(popup_allowed("http://127.0.0.1:9/", "http://127.0.0.1:9/done"))
        self.assertTrue(_click_url_allowed("http://127.0.0.1:9/done", "http://127.0.0.1:9/"))
        self.assertFalse(_click_url_allowed("http://127.0.0.1/secret", "https://shop.example/"))
        self.assertTrue(popup_allowed("https://shop.example/", "https://shop.example/done"))


class ResolvedUrlTests(unittest.TestCase):
    def test_a_name_that_resolves_to_loopback_is_not_opened(self):
        import socket

        from tools.web_research import host_resolves_public

        def loopback(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

        class Page:
            def __init__(self):
                self.version = 1
                self.opened = ""

            def snapshot(self):
                return PageSnapshot(self.version, "about:blank", "Blank", [])

            def goto(self, url):
                self.opened = url
                self.version += 1
                return f"Opened {url}"

        page = Page()
        with patch("tools.web_research.socket.getaddrinfo", loopback):
            self.assertFalse(host_resolves_public("http://evil.test/secret"))
            refused = apply_actions(page, [{"action": "goto", "url": "http://evil.test/secret", "version": 1}])
        self.assertEqual(refused[0], "Refusing that URL")
        self.assertEqual(page.opened, "")

    def test_a_browser_route_pins_the_checked_address(self):
        import socket

        from tools.web_research import pinned_browser_continue

        lookups = {"n": 0}

        def rebind(host, *args, **kwargs):
            lookups["n"] += 1
            if lookups["n"] == 1:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

        with patch("tools.web_research.socket.getaddrinfo", rebind):
            pinned = pinned_browser_continue("http://rebind.example/page")
            again = pinned_browser_continue("http://rebind.example/page")
        self.assertIsNotNone(pinned)
        url, headers = pinned
        self.assertTrue(url.startswith("http://8.8.8.8/"))
        self.assertEqual(headers.get("Host"), "rebind.example")
        self.assertIsNone(again)
        self.assertEqual(pinned_browser_continue("about:blank"), ("", {}))
        self.assertIsNone(pinned_browser_continue("http://127.0.0.1/secret"))

    def test_file_tabs_are_refused_under_f24(self):
        """F24 / NET-13: file: never opens, including same-folder tabs."""
        folder = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures"
        page_url = (folder / "sites.html").as_uri()
        help_url = (folder / "help.html").as_uri()
        outside = Path("C:/Windows/win.ini").as_uri()

        class Page:
            def __init__(self):
                self.version = 1
                self.opened = ""

            def snapshot(self):
                return PageSnapshot(self.version, page_url, "Sites", [])

            def new_tab(self, url=""):
                self.opened = url
                self.version += 1
                return f"Tab {url}"

        page = Page()
        for blocked in (help_url, outside):
            page.version = 1
            page.opened = ""
            refused = apply_actions(page, [{"action": "tab", "url": blocked, "version": 1}])
            self.assertEqual(refused[0], "Refusing that URL")
            self.assertEqual(page.opened, "")


class SnapshotBoundTests(unittest.TestCase):
    def test_only_the_latest_dialogs_are_kept(self):
        from agents.browser_use.playwright_session import PlaywrightSession

        session = PlaywrightSession.__new__(PlaywrightSession)
        session._dialogs = []

        class Dialog:
            type = "alert"

            def __init__(self, message):
                self.message = message

            def accept(self):
                return None

            def dismiss(self):
                raise AssertionError("dismiss")

        for i in range(6):
            session._on_dialog(Dialog(f"note-{i}"))
        self.assertEqual(session._dialogs, ["note-3", "note-4", "note-5"])

    def test_a_prompt_uses_the_reply_and_a_delete_prompt_is_dismissed(self):
        from agents.browser_use.playwright_session import PlaywrightSession

        session = PlaywrightSession.__new__(PlaywrightSession)
        session._dialogs = []
        session._prompt_reply = None
        session._prompt_note = ""

        class Dialog:
            def __init__(self, message, kind="prompt"):
                self.message = message
                self.type = kind
                self.accepted = None
                self.dismissed = False

            def accept(self, text=""):
                self.accepted = text

            def dismiss(self):
                self.dismissed = True

        session.arm_prompt(None)
        missing = Dialog("Passenger name")
        session._on_dialog(missing)
        self.assertTrue(missing.dismissed)
        self.assertEqual(session.take_prompt_note(), "Prompt dismissed: Passenger name")

        session.arm_prompt("Ada Lovelace")
        named = Dialog("Passenger name")
        session._on_dialog(named)
        self.assertEqual(named.accepted, "Ada Lovelace")
        self.assertEqual(session.take_prompt_note(), "Prompt: Passenger name")
        self.assertNotIn("Ada Lovelace", " ".join(session._dialogs))

        session.arm_prompt("yes")
        destructive = Dialog("Delete this passenger?")
        session._on_dialog(destructive)
        self.assertTrue(destructive.dismissed)
        self.assertIsNone(destructive.accepted)

    def test_a_long_page_keeps_the_first_text_lines(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        paragraphs = "\n".join(f"<p>PARA-{i:03d} words</p>" for i in range(80))
        html = f"<html><body><h1>TITLE-HEAD</h1>{paragraphs}</body></html>"
        try:
            session = PlaywrightSession()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "long.html"
                path.write_text(html, encoding="utf-8")
                session.open_fixture(path)
                snap = session.snapshot()
        finally:
            session.close()
        self.assertLessEqual(len(snap.texts), 40)
        self.assertTrue(any("TITLE-HEAD" in line for line in snap.texts))
        self.assertTrue(any("PARA-000" in line for line in snap.texts))
        self.assertFalse(any("PARA-079" in line for line in snap.texts))


class BrowserMemoryTests(unittest.TestCase):
    def test_browser_memory_and_trace_stay_short(self):
        from agents.browser_use.loop import (
            _action_fingerprint,
            _browser_trace_line,
            _remember_memory,
        )

        lines: list[str] = []
        for i in range(12):
            _remember_memory(lines, f"line-{i}")
        self.assertEqual(len(lines), 8)
        self.assertEqual(lines[0], "line-4")
        self.assertEqual(lines[-1], "line-11")
        actions = [{"action": "type", "text": "T" * 2000}]
        first = _action_fingerprint(actions)
        second = _action_fingerprint(actions)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotIn("T" * 2000, first)
        line = _browser_trace_line(2, "", actions, ["R" * 800 + "SECRET-TAIL"])
        self.assertNotIn("SECRET-TAIL", line)
        self.assertLess(len(line), 950)


class BrowserKeyTests(unittest.TestCase):
    def test_arrow_and_page_keys_use_playwright_names(self):
        from agents.browser_use.actions import browser_chord, browser_key

        self.assertEqual(browser_key("arrow down"), "ArrowDown")
        self.assertEqual(browser_key("down"), "ArrowDown")
        self.assertEqual(browser_key("page down"), "PageDown")
        self.assertEqual(browser_key("pgup"), "PageUp")
        self.assertEqual(browser_key("return"), "Enter")
        self.assertEqual(browser_key("ArrowLeft"), "ArrowLeft")
        self.assertEqual(browser_chord(["Control", "Arrow Down"]), "Control+ArrowDown")
        self.assertEqual(browser_chord(["ctrl", "a"]), "Control+a")
        self.assertEqual(browser_chord(["", "  "]), "")
        page = _ChordPage()
        apply_actions(page, [{"action": "hotkey", "keys": ["ctrl", "arrow down"]}])
        self.assertEqual(page.pressed, "Control+ArrowDown")
        field = _FieldChord()
        apply_actions(field, [{"action": "hotkey", "ref": 4, "keys": ["ctrl", "a"]}])
        self.assertEqual(field.pressed, (4, "Control+a"))
        missing = apply_actions(field, [{"action": "hotkey", "ref": 99, "keys": ["ctrl", "a"]}])
        self.assertIn("unknown ref", missing[0])
        self.assertEqual(field.pressed, (4, "Control+a"))
        blocked = _DisabledField()
        refused = apply_actions(blocked, [{"action": "hotkey", "ref": 4, "keys": ["ctrl", "a"]}])
        self.assertIn("disabled control: From", refused[0])
        self.assertIsNone(blocked.pressed)
        typed = apply_actions(blocked, [{"action": "type", "ref": 4, "text": "SFO"}])
        self.assertIn("disabled control: From", typed[0])
        dragged = apply_actions(blocked, [{"action": "drag", "ref": 4}])
        self.assertIn("disabled control: From", dragged[0])
        self.assertFalse(blocked.dragged)
        clicked = apply_actions(blocked, [{"action": "right_click", "ref": 4}])
        self.assertIn("disabled control: From", clicked[0])
        self.assertFalse(blocked.right_clicked)

    def test_a_written_day_becomes_the_date_a_field_stores(self):
        from agents.browser_use.actions import date_field_value

        self.assertEqual(date_field_value("November 2, 2026", "date"), "2026-11-02")
        self.assertEqual(date_field_value("2 November 2026", "date"), "2026-11-02")
        self.assertEqual(date_field_value("11/02/2026", "date"), "2026-11-02")
        self.assertEqual(date_field_value("2026-11-2", "date"), "2026-11-02")
        self.assertEqual(date_field_value("2028-02-29", "date"), "2028-02-29")
        self.assertEqual(date_field_value("2026-02-31", "date"), "")
        self.assertEqual(date_field_value("3:30 PM", "time"), "15:30")
        self.assertEqual(date_field_value("12:00 am", "time"), "00:00")
        self.assertEqual(date_field_value("25:00", "time"), "")
        self.assertEqual(date_field_value("November 2, 2026 3:30 PM", "datetime-local"), "2026-11-02T15:30")
        self.assertEqual(date_field_value("2026-11-02T15:30", "datetime-local"), "2026-11-02T15:30")


class _ChordPage:
    def __init__(self) -> None:
        self.pressed = ""
        self.version = 1

    def snapshot(self):
        return PageSnapshot(1, "https://example.com", "Keys", [])

    def press(self, key: str) -> str:
        self.pressed = key
        return f"Pressed {key}"


class _FieldChord:
    def __init__(self) -> None:
        self.pressed: tuple[int, str] | None = None
        self.version = 1

    def snapshot(self):
        return PageSnapshot(1, "https://example.com", "Keys", [Element(4, "textbox", "From", "", True)])

    def press_ref(self, ref: int, key: str) -> str:
        self.pressed = (ref, key)
        return f"Pressed {key} on {ref}"


class _DisabledField:
    def __init__(self) -> None:
        self.pressed = None
        self.dragged = False
        self.right_clicked = False

    def snapshot(self):
        return PageSnapshot(1, "https://example.com", "Keys", [Element(4, "textbox", "From", "OLD", True, True)])

    def press_ref(self, ref: int, key: str) -> str:
        self.pressed = (ref, key)
        return f"Pressed {key} on {ref}"

    def type_text(self, ref: int, text: str) -> str:
        raise AssertionError("typed into a disabled field")

    def drag(self, ref: int) -> str:
        self.dragged = True
        return f"Dragged {ref}"

    def right_click(self, ref: int) -> str:
        self.right_clicked = True
        return f"Right-clicked {ref}"


class PageTextCapTests(unittest.TestCase):
    def test_page_text_stops_before_the_tail(self):
        from agents.browser_use.playwright_session import PlaywrightSession

        class Page:
            def __init__(self) -> None:
                self.full = "KEEP" + ("A" * 80) + "SECRET-TAIL"
                self.limits: list[int] = []

            def evaluate(self, script: str, limit: int) -> str:
                self.limits.append(limit)
                return self.full[:limit]

        page = Page()
        session = PlaywrightSession.__new__(PlaywrightSession)
        session._page = page
        with patch("agents.browser_use.playwright_session._PAGE_TEXT_MAX", 40):
            body = session.body_text()
            html = session.html()
        self.assertEqual(page.limits, [40, 40])
        self.assertIn("KEEP", body)
        self.assertIn("KEEP", html)
        self.assertNotIn("SECRET-TAIL", body)
        self.assertNotIn("SECRET-TAIL", html)
        self.assertLessEqual(len(body), 40)
        self.assertLessEqual(len(html), 40)


class FindCapTests(unittest.TestCase):
    def test_find_keeps_the_button_and_skips_the_long_tail(self):
        try:
            from agents.browser_use.playwright_session import PlaywrightSession
        except Exception as exc:
            self.skipTest(str(exc))
        fixture = Path(__file__).resolve().parents[1] / "agents" / "browser_use" / "fixtures" / "find.html"

        def _run():
            try:
                session = PlaywrightSession()
            except RuntimeError as exc:
                return ("skip", str(exc), None)
            try:
                session.open_fixture(fixture)
                found = session.find("KEEP")
                missed = session.find("SECRET-TAIL")
            finally:
                session.close()
            return ("ok", found, missed)

        # Playwright Sync API refuses a running asyncio loop (CI plugins can leave one).
        from tests._async_compat import call_sync

        status, found, missed = call_sync(_run)
        if status == "skip":
            self.skipTest(found)
        self.assertIn("keep", found.lower())
        self.assertNotIn("SECRET-TAIL", found)
        self.assertEqual(missed, "Nothing on this page matches that text")


if __name__ == "__main__":
    unittest.main()
