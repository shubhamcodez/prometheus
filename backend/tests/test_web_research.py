"""Page passages should beat a snippet list, and the tool stays named web_search."""
from __future__ import annotations

import unittest
from unittest.mock import patch

_SNIPPET = (
    "Query: launch date\n\n"
    "1. Roundup\n"
    "   URL: https://example.com/a\n"
    "   A roundup of headlines."
)
_PAGE = (
    "<html><body><nav>Home</nav>"
    "<p>The launch date was 12 March 2024 from the cape.</p>"
    "<p>Unrelated sports scores from another day.</p>"
    "</body></html>"
)


def _fetch(url: str) -> str:
    if url.endswith("/robots.txt"):
        return ""
    if url.rstrip("/") == "https://example.com/a":
        return _PAGE
    raise OSError(url)


class WebResearchComparisonTests(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from pathlib import Path

        from tools.web_research import _PAGE_CACHE

        _PAGE_CACHE.clear()
        self._index_dir = tempfile.TemporaryDirectory()
        os.environ["PROMETHEUS_RESEARCH_INDEX"] = str(Path(self._index_dir.name) / "index.jsonl")

    def tearDown(self):
        import os

        os.environ.pop("PROMETHEUS_RESEARCH_INDEX", None)
        self._index_dir.cleanup()

    def test_passages_include_the_fact_the_snippet_omits(self):
        from tools.web_research import research_query

        with (
            patch("tools.web_search.search_web", return_value=_SNIPPET),
            patch("tools.web_research._http_document", side_effect=_fetch),
        ):
            researched = research_query("launch date")
        self.assertIn("12 March 2024", researched)
        self.assertIn("https://example.com/a", researched)
        self.assertNotIn("12 March 2024", _SNIPPET)

    def test_web_search_uses_the_passage_and_keeps_its_name(self):
        from tools.web_search import web_search_text, web_search_tool_block

        with (
            patch("tools.web_search.search_web", return_value=_SNIPPET),
            patch("tools.web_research._http_document", side_effect=_fetch),
        ):
            text = web_search_text("launch date")
            block, tool = web_search_tool_block("launch date")
        self.assertIn("12 March 2024", text)
        self.assertIn("12 March 2024", block)
        self.assertEqual(tool["name"], "web_search")
        self.assertEqual(tool["input"], "launch date")

    def test_unreadable_pages_fall_back_to_the_snippet_list(self):
        from tools.web_search import web_search_text, web_search_tool_block

        def refuse(url: str) -> str:
            raise OSError(url)

        with (
            patch("tools.web_search.search_web", return_value=_SNIPPET),
            patch("tools.web_research._http_document", side_effect=refuse),
        ):
            text = web_search_text("launch date")
            _block, tool = web_search_tool_block("launch date")
        self.assertIn("A roundup of headlines.", text)
        self.assertNotIn("12 March 2024", text)
        self.assertEqual(tool["name"], "web_search")

    def test_a_long_page_does_not_hide_a_short_one(self):
        from tools.web_research import research

        magnet = "<html><body>" + "".join(
            f"<p>return policy overview part {i} with extra words about exceptions and windows.</p>"
            for i in range(12)
        ) + "</body></html>"
        fact = "<html><body><p>return policy for prepaid labels is thirty days on this short page.</p></body></html>"
        pages = {
            "https://magnet.example/robots.txt": "",
            "https://fact.example/robots.txt": "",
            "https://magnet.example/a": magnet,
            "https://fact.example/b": fact,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "return policy",
            ["https://magnet.example/a", "https://fact.example/b"],
            fetch=fetch,
            top_k=4,
        )
        self.assertIn("https://fact.example/b", {row["url"] for row in rows})

    def test_one_site_does_not_crowd_out_another(self):
        from tools.web_research import research, spread_hosts

        ordered = spread_hosts(
            [
                {"url": "https://shop.example/a", "text": "a"},
                {"url": "https://www.shop.example/b", "text": "b"},
                {"url": "https://news.example/c", "text": "c"},
            ],
            2,
        )
        self.assertEqual(
            [row["url"] for row in ordered],
            ["https://shop.example/a", "https://news.example/c"],
        )

        def page(word: str) -> str:
            line = " ".join(["refund policy PB-1001"] * 8) + f" The option is {word}."
            return f"<html><body><p>{line}</p></body></html>"

        pages = {
            "https://shop.example/robots.txt": "",
            "https://www.shop.example/robots.txt": "",
            "https://news.example/robots.txt": "",
            "https://www.shop.example/a": page("change"),
            "https://shop.example/b": page("credit"),
            "https://shop.example/c": page("voucher"),
            "https://shop.example/d": page("miles"),
            "https://news.example/policy": "<html><body><p>The refund policy for PB-1001 is open for 24 hours.</p></body></html>",
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "refund policy PB-1001",
            [
                "https://www.shop.example/a",
                "https://shop.example/b",
                "https://shop.example/c",
                "https://shop.example/d",
                "https://news.example/policy",
            ],
            fetch=fetch,
            top_k=2,
        )
        self.assertIn("https://news.example/policy", {row["url"] for row in rows})
        self.assertEqual(len(rows), 2)

    def test_the_article_is_cited_instead_of_the_navigation(self):
        from tools.web_research import research

        page = """
        <html><body>
          <header><p>Shop shoes bags hats and weekly offers for every visitor today.</p></header>
          <nav><a href="/shoes">Shoes</a></nav>
          <article><p>The launch date was 12 March 2024 from the cape.</p></article>
          <aside><p>Related weather in Lisbon is sunny all week for travelers.</p></aside>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/story": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date", ["https://shop.example/story"], fetch=fetch, top_k=2)
        cited = "\n".join(row["text"] for row in rows)
        self.assertIn("12 March 2024", cited)
        self.assertNotIn("Lisbon", cited)
        self.assertNotIn("Shop shoes", cited)

    def test_a_schedule_table_is_cited_when_the_article_is_only_a_stub(self):
        from tools.web_research import research

        page = """
        <html><body>
          <article><p>See the schedule beside this note for travelers today.</p></article>
          <aside><p>Related weather in Lisbon is sunny all week for travelers.</p></aside>
          <table>
            <tr><td>PB-1001</td><td>08:15</td><td>240 dollars</td></tr>
            <tr><td>PB-1003 departs at 21:05 and the evening fare is 190 dollars for that flight.</td></tr>
          </table>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/flights": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("PB-1003 evening fare", ["https://shop.example/flights"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertNotIn("Lisbon", rows[0]["text"])

    def test_an_evening_question_cites_the_later_departure(self):
        from tools.web_research import research

        filler = " ".join(["schedule"] * 80)
        page = f"""
        <html><body>
          <p>Flight PB-1003 business departs at 08:15 from SFO.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 business departs at 21:05 from SFO.</p>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/times": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("evening business flight PB-1003", ["https://shop.example/times"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("21:05", rows[0]["text"])
        self.assertNotIn("08:15", rows[0]["text"])

    def test_an_evening_question_does_not_cite_a_red_eye(self):
        from tools.web_research import research

        filler = " ".join(["schedule"] * 80)
        page = f"""
        <html><body>
          <p>Flight PB-1003 business departs at 02:00 from SFO.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 business departs at 21:05 from SFO.</p>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/redeye": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("evening business flight PB-1003", ["https://shop.example/redeye"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("21:05", rows[0]["text"])
        self.assertNotIn("02:00", rows[0]["text"])

    def test_an_evening_question_skips_an_unrelated_late_clock(self):
        from tools.web_research import research

        filler = " ".join(["schedule"] * 80)
        page = f"""
        <html><body>
          <p>The concert starts at 18:00 in the hall.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 business departs at 21:05 from SFO.</p>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/concert": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("evening business flight PB-1003", ["https://shop.example/concert"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("21:05", rows[0]["text"])
        self.assertIn("PB-1003", rows[0]["text"])
        self.assertNotIn("18:00", rows[0]["text"])

    def test_a_cheapest_question_cites_the_lower_fare(self):
        from tools.web_research import research

        filler = " ".join(["schedule"] * 80)
        page = f"""
        <html><body>
          <p>Flight PB-1003 departs at 08:15 and the fare is 260 dollars.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 departs at 21:05 and the fare is 190 dollars.</p>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fares": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("cheapest PB-1003", ["https://shop.example/fares"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertNotIn("260", rows[0]["text"])

    def test_the_cheapest_evening_fare_is_not_the_cheap_morning_one(self):
        from tools.web_research import research

        filler = " ".join(["schedule"] * 80)
        page = f"""
        <html><body>
          <p>Flight PB-1003 departs at 08:15 and the fare is 100 dollars.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 departs at 18:40 and the fare is 260 dollars.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 departs at 21:05 and the fare is 190 dollars.</p>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/both": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("cheapest evening PB-1003", ["https://shop.example/both"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertIn("21:05", rows[0]["text"])
        self.assertNotIn("100 dollars", rows[0]["text"])
        self.assertNotIn("260", rows[0]["text"])

    def test_a_cheapest_question_ignores_the_tax(self):
        from tools.web_research import research

        filler = " ".join(["schedule"] * 80)
        page = f"""
        <html><body>
          <p>Flight PB-1003 departs at 08:15. The tax is 2 dollars and the fare is 260 dollars.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 departs at 21:05 and the fare is 190 dollars.</p>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/tax": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("cheapest PB-1003", ["https://shop.example/tax"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertNotIn("260", rows[0]["text"])
        self.assertNotIn("2 dollars", rows[0]["text"])

    def test_a_cheapest_question_ignores_a_fee_written_after_the_amount(self):
        from tools.web_research import research

        filler = " ".join(["schedule"] * 80)
        page = f"""
        <html><body>
          <p>Flight PB-1003 departs at 08:15 for 2 dollars fee and the fare is 260 dollars.</p>
          <p>{filler}</p>
          <p>Flight PB-1003 departs at 21:05 and the fare is 190 dollars.</p>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fee": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("cheapest PB-1003", ["https://shop.example/fee"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertNotIn("260", rows[0]["text"])
        self.assertNotIn("2 dollars", rows[0]["text"])

    def test_a_schedule_row_keeps_the_column_name(self):
        from tools.web_research import research

        page = """
        <html><body>
          <article><p>See the board.</p></article>
          <table>
            <tr><th>Flight</th><th>Depart</th><th>Fare</th></tr>
            <tr><td>PB-1001</td><td>08:15</td><td>240 dollars</td></tr>
            <tr><td>PB-1003</td><td>21:05</td><td>190 dollars</td></tr>
          </table>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/board": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("when does PB-1003 depart", ["https://shop.example/board"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("Flight PB-1003", rows[0]["text"])
        self.assertIn("Depart 21:05", rows[0]["text"])

    def test_a_heading_that_spans_two_columns_stays_on_both(self):
        from tools.web_research import research

        page = """
        <html><body>
          <article><p>See the board.</p></article>
          <table>
            <tr><th>Flight</th><th colspan="2">When</th></tr>
            <tr><td>PB-1003</td><td>21:05</td><td>SFO</td></tr>
          </table>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/span": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("when does PB-1003 leave SFO", ["https://shop.example/span"], fetch=fetch)
        self.assertTrue(rows)
        text = rows[0]["text"]
        self.assertIn("Flight PB-1003", text)
        self.assertIn("When 21:05", text)
        self.assertIn("When SFO", text)

    def test_a_flight_name_that_spans_two_rows_stays_on_the_later_row(self):
        from tools.web_research import research

        page = """
        <html><body>
          <article><p>See the board.</p></article>
          <table>
            <tr><th>Flight</th><th>Depart</th><th>City</th></tr>
            <tr><th rowspan="2">PB-1003</th><td>21:05</td><td>SFO</td></tr>
            <tr><td>08:15</td><td>JFK</td></tr>
          </table>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/rows": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("PB-1003 departs JFK", ["https://shop.example/rows"], fetch=fetch)
        self.assertTrue(rows)
        text = rows[0]["text"]
        self.assertIn("Flight PB-1003 Depart 21:05 City SFO", text)
        self.assertIn("Flight PB-1003 Depart 08:15 City JFK", text)

    def test_a_grid_that_is_not_a_table_keeps_the_column_names(self):
        from tools.web_research import research

        page = """
        <html><body>
          <article><p>See the board.</p></article>
          <div role="grid">
            <div role="row">
              <div role="columnheader">Flight</div>
              <div role="columnheader">Depart</div>
              <div role="columnheader">City</div>
            </div>
            <div role="row">
              <div role="rowheader" aria-rowspan="2">PB-1003</div>
              <div role="gridcell">21:05</div>
              <div role="gridcell">SFO</div>
            </div>
            <div role="row">
              <div role="gridcell">08:15</div>
              <div role="gridcell">JFK</div>
            </div>
          </div>
        </body></html>
        """
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/grid": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("PB-1003 departs JFK", ["https://shop.example/grid"], fetch=fetch)
        self.assertTrue(rows)
        text = rows[0]["text"]
        self.assertIn("Flight PB-1003 Depart 21:05 City SFO", text)
        self.assertIn("Flight PB-1003 Depart 08:15 City JFK", text)

    def test_the_title_is_cited_when_the_body_does_not_repeat_it(self):
        from tools.web_research import research

        page = (
            "<html><head><title>PB-1003 evening fare is 190 dollars</title></head>"
            "<body><nav><a href=\"/home\">Home</a></nav></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fare": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("PB-1003 evening fare", ["https://shop.example/fare"], fetch=fetch)
        self.assertTrue(rows)
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertEqual(rows[0]["title"], "PB-1003 evening fare is 190 dollars")

    def test_an_open_graph_title_is_used_when_the_window_title_is_the_site_name(self):
        from tools.web_research import research

        notice = " ".join(["This notice repeats a general clause about tickets and seats."] * 30)
        page = (
            "<html><head><title>Home | Example Air</title>"
            '<meta property="og:title" content="Refund policy for PB-1001">'
            "</head><body><article><p>"
            + notice
            + "</p><p>Changes are allowed within 24 hours of departure.</p></article></body></html>"
        )
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("refund policy", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["title"], "Refund policy for PB-1001")
        self.assertIn("24 hours", rows[0]["text"])
        self.assertNotIn("Example Air", rows[0]["text"])

    def test_a_generic_share_title_does_not_replace_the_article_title(self):
        from tools.web_research import research

        page = (
            "<html><head><title>Refund policy for PB-1001</title>"
            '<meta property="og:title" content="Home">'
            "</head><body><article><p>Changes are allowed within 24 hours of departure.</p>"
            "</article></body></html>"
        )
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 refund", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["title"], "Refund policy for PB-1001")
        self.assertIn("24 hours", rows[0]["text"])
        self.assertNotIn("Home", rows[0]["title"])

    def test_a_generic_share_title_does_not_hide_the_main_heading(self):
        from tools.web_research import research

        notice = " ".join(["This notice repeats a general clause about tickets and seats."] * 30)
        page = (
            "<html><head><title>Home | Example Air</title>"
            '<meta property="og:title" content="Home">'
            "</head><body><article><h1>Refund policy for PB-1001</h1><p>"
            + notice
            + "</p><p>Changes are allowed within 24 hours of departure.</p></article></body></html>"
        )
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("refund policy", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["title"], "Refund policy for PB-1001")
        self.assertIn("24 hours", rows[0]["text"])
        self.assertNotIn("Example Air", rows[0]["text"])

    def test_a_main_heading_is_used_when_the_window_title_is_the_site_name(self):
        from tools.web_research import research

        notice = " ".join(["This notice repeats a general clause about tickets and seats."] * 30)
        page = (
            "<html><head><title>Home | Example Air</title></head><body><article>"
            "<h1>Refund policy for PB-1001</h1><p>"
            + notice
            + "</p><p>Changes are allowed within 24 hours of departure.</p></article></body></html>"
        )
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("refund policy", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["title"], "Refund policy for PB-1001")
        self.assertIn("24 hours", rows[0]["text"])
        self.assertNotIn("Example Air", rows[0]["text"])

    def test_a_data_headline_is_used_when_the_window_title_is_the_site_name(self):
        from tools.web_research import research

        page = """
        <html><head><title>Home | Example Air</title></head><body>
          <script type="application/ld+json">
            {"@type":"NewsArticle","headline":"Refund policy for PB-1001","articleBody":"Changes are allowed within 24 hours of departure."}
          </script>
        </body></html>
        """
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("refund policy", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["title"], "Refund policy for PB-1001")
        self.assertIn("24 hours", rows[0]["text"])
        self.assertNotIn("Example Air", rows[0]["title"])

    def test_an_english_alternate_is_read_when_the_page_is_in_another_language(self):
        from tools.web_research import research

        nav = "".join(f'<a href="/nav{i}">n</a>' for i in range(8))
        page = (
            "<html><head><title>Tarifas</title>"
            '<link rel="alternate" hreflang="es" href="/es">'
            '<link rel="alternate nofollow" hreflang="en" href="/secret">'
            '<link rel="alternate" hreflang="en-US" href="/en/fare">'
            "</head><body><p>Solo vuelos de la manana.</p>"
            f"{nav}</body></html>"
        )
        english = (
            "<html><head><title>Fares</title></head><body>"
            "<p>The evening fare for PB-1003 is 190 dollars.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/tarifas": page,
            "https://shop.example/en/fare": english,
            "https://shop.example/secret": "<html><title>Secret</title><body><p>The vault code is 9912.</p></body></html>",
            "https://shop.example/es": "<html><title>ES</title><body><p>Nada.</p></body></html>",
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1003 evening fare", ["https://shop.example/tarifas"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/en/fare")
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertNotIn("https://shop.example/secret", fetched)
        self.assertNotIn("https://shop.example/es", fetched)

    def test_a_meta_refresh_page_is_read_and_a_script_refresh_is_not(self):
        from tools.web_research import research

        nav = "".join(f'<a href="/nav{i}">n</a>' for i in range(8))
        door = (
            "<html><head><title>Door</title>"
            '<meta http-equiv="refresh" content="0;url=/policy">'
            '<meta http-equiv="refresh" content="0;url=javascript:alert(1)">'
            '<meta http-equiv="refresh" content="0;url=http://127.0.0.1/secret">'
            f"</head><body><p>One moment.</p>{nav}</body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/door": door,
            "https://shop.example/policy": policy,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/door"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertNotIn("http://127.0.0.1/secret", fetched)
        self.assertFalse(any(url.startswith("javascript:") for url in fetched))

        blocked = dict(pages)
        blocked["https://shop.example/robots.txt"] = "User-agent: *\nDisallow: /policy\n"
        fetched.clear()

        def fetch_blocked(url: str) -> str:
            fetched.append(url)
            if url not in blocked:
                raise OSError(url)
            return blocked[url]

        research("launch date 12 March 2024", ["https://shop.example/door"], fetch=fetch_blocked)
        self.assertNotIn("https://shop.example/policy", fetched)

    def test_a_meta_refresh_keeps_a_query_that_was_escaped(self):
        from tools.web_research import research

        door = (
            "<html><head><title>Door</title>"
            '<meta http-equiv="refresh" content="0;url=/policy?flight=PB-1003&amp;cabin=economy">'
            "</head><body><p>One moment.</p></body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The evening fare for PB-1003 is 190 dollars.</p></body></html>"
        )
        target = "https://shop.example/policy?flight=PB-1003&cabin=economy"
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/door": door,
            target: policy,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1003 evening fare", ["https://shop.example/door"], fetch=fetch)
        self.assertIn(target, fetched)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], target)
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertNotIn("&amp;", " ".join(fetched))

    def test_a_delayed_meta_refresh_is_not_followed(self):
        from tools.web_research import research

        door = (
            "<html><head><title>Door</title>"
            '<meta http-equiv="refresh" content="5;url=/ad">'
            "</head><body><p>One moment.</p>"
            '<a href="/policy">policy</a></body></html>'
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/door": door,
            "https://shop.example/ad": "<html><title>Ad</title><body><p>Buy tickets now.</p></body></html>",
            "https://shop.example/policy": (
                "<html><head><title>Refunds</title></head><body>"
                "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
            ),
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/door"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertNotIn("https://shop.example/ad", fetched)

    def test_a_cookie_banner_is_not_part_of_the_citation(self):
        from tools.web_research import research

        page = """
        <html><body>
          <article>
            <p>We use cookies to improve your visit. Accept all cookies.</p>
            <p>The launch date was 12 March 2024 from the cape.</p>
          </article>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/launch": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date", ["https://news.example/launch"], fetch=fetch, top_k=2)
        self.assertTrue(rows)
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertNotIn("cookies", rows[0]["text"].lower())

    def test_a_description_tag_is_cited_when_the_body_is_only_a_cookie_notice(self):
        from tools.web_research import research

        page = """
        <html><head>
          <meta property="og:description" content="The launch date was 12 March 2024 from the cape.">
        </head><body>
          <p>We use cookies to improve your visit. Accept all cookies.</p>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/launch": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date", ["https://news.example/launch"], fetch=fetch, top_k=2)
        self.assertTrue(rows)
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertNotIn("cookies", rows[0]["text"].lower())

    def test_a_price_in_structured_data_is_cited_when_the_body_is_a_cookie_notice(self):
        from tools.web_research import research

        page = """
        <html><body>
          <p>We use cookies to improve your visit. Accept all cookies.</p>
          <script type="application/ld+json">
            {"@type":"Offer","name":"Economy","price":"240","priceCurrency":"USD"}
          </script>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/fare": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("Economy", ["https://news.example/fare"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("240", rows[0]["text"])
        self.assertIn("Economy", rows[0]["text"])
        self.assertNotIn("cookies", rows[0]["text"].lower())

    def test_the_business_fare_is_cited_when_it_is_not_the_first_price(self):
        from tools.web_research import research

        page = """
        <html><body>
          <p>We use cookies to improve your visit. Accept all cookies.</p>
          <script type="application/ld+json">
            {"@graph":[
              {"@type":"Offer","name":"Economy","price":"240","priceCurrency":"USD"},
              {"@type":"Offer","name":"Business","price":"480","priceCurrency":"USD"}
            ]}
          </script>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/fare": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("Business", ["https://news.example/fare"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("480", rows[0]["text"])
        self.assertIn("Business", rows[0]["text"])

    def test_a_flight_name_is_kept_on_a_nested_price(self):
        from tools.web_research import research

        page = """
        <html><body>
          <p>We use cookies to improve your visit. Accept all cookies.</p>
          <script type="application/ld+json">
            {"@type":"Flight","name":"PB-1001","offers":{"@type":"Offer","price":"240","priceCurrency":"USD"}}
          </script>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/fare": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001", ["https://news.example/fare"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("PB-1001", rows[0]["text"])
        self.assertIn("240", rows[0]["text"])

    def test_a_price_specification_is_cited(self):
        from tools.web_research import research

        page = """
        <html><body>
          <p>We use cookies to improve your visit. Accept all cookies.</p>
          <script type="application/ld+json">
            {"@type":"Offer","name":"Economy","priceSpecification":{"@type":"PriceSpecification","price":"240","priceCurrency":"USD"}}
          </script>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/fare": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("Economy", ["https://news.example/fare"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("240", rows[0]["text"])
        self.assertIn("Economy", rows[0]["text"])
        self.assertNotIn("cookies", rows[0]["text"].lower())

    def test_a_fare_is_cited_from_a_page_that_also_has_an_article(self):
        from tools.web_research import research

        page = """
        <html><body>
          <article><p>The weather is mild and the park is open today for a long visit with extra words so this article is clearly the main text of the page.</p></article>
          <script type="application/ld+json">
            {"@type":"Offer","name":"Economy","price":"240","priceCurrency":"USD"}
          </script>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/fare": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        fare = research("Economy", ["https://news.example/fare"], fetch=fetch, top_k=1)
        self.assertIn("240", fare[0]["text"])
        weather = research("weather", ["https://news.example/fare"], fetch=fetch, top_k=1)
        self.assertIn("park", weather[0]["text"])

    def test_an_offer_link_is_followed_when_the_page_has_no_links(self):
        from tools.web_research import research

        home = """
        <html><body>
          <script type="application/ld+json">
            {"@type":"Offer","name":"Economy","url":"https://news.example/fare"}
          </script>
        </body></html>
        """
        fare = "<html><body><article><p>Economy is 240 USD for the morning flight.</p></article></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/": home,
            "https://news.example/fare": fare,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("Economy", ["https://news.example/"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://news.example/fare")
        self.assertIn("240", rows[0]["text"])

    def test_a_copied_sentence_is_cited_once(self):
        from tools.web_research import research

        same = "<html><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        other = "<html><body><article><p>The backup launch date was 2 April 2024 from the cape.</p></article></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/a": same,
            "https://news.example/b": same,
            "https://news.example/c": other,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "launch date",
            ["https://news.example/a", "https://news.example/b", "https://news.example/c"],
            fetch=fetch,
            top_k=2,
        )
        cited = "\n".join(row["text"] for row in rows)
        self.assertEqual(cited.count("12 March 2024"), 1)
        self.assertIn("2 April 2024", cited)
        self.assertEqual(len(rows), 2)

    def test_a_near_copy_does_not_crowd_out_a_different_fact(self):
        from tools.web_research import research

        same = "<html><body><p>The refund policy for PB-1001 allows a full change before the departure day.</p></body></html>"
        copy = "<html><body><p>The refund policy for PB-1001 allows a full change before the departure date.</p></body></html>"
        other = "<html><body><p>Bags for PB-1001 cost 40 dollars each way.</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/a": same,
            "https://news.example/b": copy,
            "https://news.example/c": other,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "PB-1001",
            ["https://news.example/a", "https://news.example/b", "https://news.example/c"],
            fetch=fetch,
            top_k=2,
        )
        cited = "\n".join(row["text"] for row in rows)
        self.assertEqual(sum("full change" in row["text"] for row in rows), 1)
        self.assertIn("40 dollars", cited)
        self.assertEqual(len(rows), 2)

    def test_a_named_code_is_cited_when_another_page_repeats_the_other_words(self):
        from tools.web_research import research

        generic = "<html><body><p>" + " ".join(["The refund policy allows a change."] * 12) + "</p></body></html>"
        specific = "<html><body><p>The refund policy for PB-1001 allows a change within 24 hours.</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/generic": generic,
            "https://news.example/specific": specific,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "PB-1001 refund policy",
            ["https://news.example/generic", "https://news.example/specific"],
            fetch=fetch,
            top_k=1,
        )
        self.assertTrue(rows)
        self.assertIn("PB-1001", rows[0]["text"])
        self.assertIn("24 hours", rows[0]["text"])

    def test_two_named_codes_are_both_cited(self):
        from tools.web_research import research

        filler = " ".join(["The refund policy allows a change."] * 12)
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/early": "<html><body><p>PB-1001 leaves at 08:15.</p></body></html>",
            "https://news.example/late": "<html><body><p>PB-1003 leaves at 21:05.</p></body></html>",
            "https://news.example/generic": f"<html><body><p>{filler}</p></body></html>",
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "PB-1001 and PB-1003",
            [
                "https://news.example/generic",
                "https://news.example/early",
                "https://news.example/late",
            ],
            fetch=fetch,
            top_k=2,
        )
        cited = "\n".join(row["text"] for row in rows)
        self.assertIn("PB-1001", cited)
        self.assertIn("PB-1003", cited)
        self.assertEqual(len(rows), 2)

    def test_a_later_link_that_names_the_code_is_followed(self):
        from tools.web_research import research

        fillers = "".join(f'<a href="/n{i}">Note {i}</a>' for i in range(8))
        home = (
            "<html><body><p>The refund policy overview is on this page.</p>"
            f"{fillers}<a href=\"/PB-1001\">details</a></body></html>"
        )
        policy = "<html><body><p>PB-1001 allows a change within 24 hours.</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/": home,
            "https://news.example/PB-1001": policy,
        }
        for index in range(8):
            pages[f"https://news.example/n{index}"] = "<html><body><p>A note.</p></body></html>"

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 refund policy", ["https://news.example/"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("PB-1001", rows[0]["text"])
        self.assertIn("24 hours", rows[0]["text"])

    def test_a_later_link_whose_label_names_the_code_is_followed(self):
        from tools.web_research import research

        fillers = "".join(f'<a href="/n{i}">Note {i}</a>' for i in range(8))
        home = (
            "<html><body><p>The refund policy overview is on this page.</p>"
            f'{fillers}<a href="/policy" aria-label="PB-1001">details</a></body></html>'
        )
        policy = "<html><body><p>PB-1001 allows a change within 24 hours.</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/": home,
            "https://news.example/policy": policy,
        }
        for index in range(8):
            pages[f"https://news.example/n{index}"] = "<html><body><p>A note.</p></body></html>"

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 refund policy", ["https://news.example/"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("24 hours", rows[0]["text"])
        self.assertEqual(rows[0]["url"], "https://news.example/policy")

    def test_a_later_image_link_whose_text_names_the_code_is_followed(self):
        from tools.web_research import research

        fillers = "".join(f'<a href="/n{i}">Note {i}</a>' for i in range(8))
        home = (
            "<html><body><p>The refund policy overview is on this page.</p>"
            f'{fillers}<a href="/policy"><img alt="PB-1001"></a></body></html>'
        )
        policy = "<html><body><p>PB-1001 allows a change within 24 hours.</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/": home,
            "https://news.example/policy": policy,
        }
        for index in range(8):
            pages[f"https://news.example/n{index}"] = "<html><body><p>A note.</p></body></html>"

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 refund policy", ["https://news.example/"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://news.example/policy")
        self.assertIn("24 hours", rows[0]["text"])

    def test_a_later_link_whose_caption_names_the_code_is_followed(self):
        from tools.web_research import research

        fillers = "".join(f'<a href="/n{i}">Note {i}</a>' for i in range(8))
        home = (
            "<html><body><p>The refund policy overview is on this page.</p>"
            f'{fillers}<div class="card"><a href="/policy"><img alt="details"></a></div>'
            "<p>PB-1001</p></body></html>"
        )
        policy = "<html><body><p>PB-1001 allows a change within 24 hours.</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/": home,
            "https://news.example/policy": policy,
        }
        for index in range(8):
            pages[f"https://news.example/n{index}"] = "<html><body><p>A note.</p></body></html>"

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 refund policy", ["https://news.example/"], fetch=fetch, top_k=2)
        cited = "\n".join(row["text"] for row in rows)
        self.assertIn("https://news.example/policy", {row["url"] for row in rows})
        self.assertIn("24 hours", cited)

    def test_a_long_caption_beside_a_link_still_names_the_code(self):
        from tools.web_research import research

        fillers = "".join(f'<a href="/n{i}">Note {i}</a>' for i in range(8))
        caption = " ".join(["schedule"] * 30) + " PB-1001 leaves at 21:05."
        home = (
            "<html><body><p>Overview of changes.</p>"
            f'{fillers}<div class="card"><a href="/policy"><img alt="details"></a></div>'
            f"<p>{caption}</p></body></html>"
        )
        policy = "<html><body><p>PB-1001 allows a change within 24 hours.</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/": home,
            "https://news.example/policy": policy,
        }
        for index in range(8):
            pages[f"https://news.example/n{index}"] = "<html><body><p>A note.</p></body></html>"

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 refund", ["https://news.example/"], fetch=fetch, top_k=2)
        self.assertIn("https://news.example/policy", {row["url"] for row in rows})
        self.assertIn("24 hours", "\n".join(row["text"] for row in rows))

    def test_a_search_result_whose_address_names_the_code_is_first(self):
        from unittest.mock import patch

        from tools.web_research import discover_urls

        block = "\n".join(f"Title {i}\nURL: https://news.example/n{i}" for i in range(5))
        block += "\nPolicy\nURL: https://news.example/PB-1001"
        with patch("tools.web_search.search_web", return_value=block) as search:
            urls = discover_urls("PB-1001 refund", limit=2)
        self.assertEqual(urls[0], "https://news.example/PB-1001")
        self.assertEqual(len(urls), 2)
        self.assertEqual(search.call_args.kwargs["max_results"], 6)
        plain = "\n".join(
            [
                "One\nURL: https://news.example/a",
                "Two\nURL: https://news.example/b",
            ]
        )
        with patch("tools.web_search.search_web", return_value=plain) as search:
            urls = discover_urls("refund policy", limit=2)
        self.assertEqual(urls, ["https://news.example/a", "https://news.example/b"])
        self.assertEqual(search.call_args.kwargs["max_results"], 2)
        titled = "\n".join(
            [
                "1. Generic note\n   URL: https://news.example/n0\n   A refund overview.",
                "2. Fare rules\n   URL: https://news.example/policy\n   PB-1001 allows a change within 24 hours.",
            ]
        )
        with patch("tools.web_search.search_web", return_value=titled):
            urls = discover_urls("PB-1001 refund", limit=1)
        self.assertEqual(urls, ["https://news.example/policy"])

    def test_one_page_cites_both_codes_when_they_fit(self):
        from tools.web_research import research

        intro = " ".join(["intro"] * 30)
        gap = " ".join(["note"] * 40)
        page = (
            "<html><body><p>"
            f"{intro} PB-1001 leaves at 08:15. {gap} PB-1003 leaves at 21:05."
            "</p></body></html>"
        )
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/both": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 and PB-1003", ["https://news.example/both"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("PB-1001", rows[0]["text"])
        self.assertIn("PB-1003", rows[0]["text"])
        self.assertIn("08:15", rows[0]["text"])
        self.assertIn("21:05", rows[0]["text"])

    def test_codes_far_apart_are_both_cited(self):
        from tools.web_research import research

        gap = " ".join(["schedule"] * 80)
        page = (
            "<html><body><p>"
            f"PB-1001 leaves at 08:15. {gap} PB-1003 leaves at 21:05."
            "</p></body></html>"
        )
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/far": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("PB-1001 and PB-1003", ["https://news.example/far"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("PB-1001", rows[0]["text"])
        self.assertIn("08:15", rows[0]["text"])
        self.assertIn("PB-1003", rows[0]["text"])
        self.assertIn("21:05", rows[0]["text"])

    def test_a_long_page_still_cites_the_named_code(self):
        from tools.web_research import research

        filler = " ".join(["The refund policy allows a change before departure."] * 30)
        specific = (
            "<html><body><p>"
            + filler
            + " The refund policy for PB-1001 allows a change within 24 hours."
            + "</p></body></html>"
        )
        generic = "<html><body><p>" + filler + "</p></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/generic": generic,
            "https://news.example/specific": specific,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "PB-1001 refund policy",
            ["https://news.example/generic", "https://news.example/specific"],
            fetch=fetch,
            top_k=1,
        )
        self.assertTrue(rows)
        self.assertIn("PB-1001", rows[0]["text"])
        self.assertIn("24 hours", rows[0]["text"])

    def test_a_section_heading_stays_with_the_later_answer(self):
        from tools.web_research import chunk_text, research

        notice = " ".join(["This notice repeats a general clause about tickets and seats."] * 30)
        page = (
            "<html><body><article>"
            "<h2>Baggage rules</h2><p>Carry on bags must fit in the overhead bin.</p>"
            "<h2>Refund policy</h2><p>" + notice + "</p>"
            "<p>Changes are allowed within 24 hours of departure.</p>"
            "</article></body></html>"
        )
        from tools.web_research import extract_text

        chunks = chunk_text(extract_text(page))
        answer = next(chunk for chunk in chunks if "24 hours" in chunk)
        self.assertIn("Refund policy", answer)
        self.assertNotIn(notice[:40], answer)
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("refund policy", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("24 hours", rows[0]["text"])
        self.assertIn("Refund policy", rows[0]["text"])

    def test_a_question_heading_stays_with_the_later_answer(self):
        from tools.web_research import chunk_text, extract_text, research

        notice = " ".join(["This notice repeats a general clause about tickets and seats."] * 30)
        page = (
            "<html><body><article>"
            "<h2>Baggage rules</h2><p>Carry on bags must fit in the overhead bin.</p>"
            "<h2>What is the refund policy?</h2><p>" + notice + "</p>"
            "<p>Changes are allowed within 24 hours of departure.</p>"
            "</article></body></html>"
        )
        chunks = chunk_text(extract_text(page))
        answer = next(chunk for chunk in chunks if "24 hours" in chunk)
        self.assertIn("What is the refund policy?", answer)
        self.assertNotIn(notice[:40], answer)
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("refund policy", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("24 hours", rows[0]["text"])
        self.assertIn("What is the refund policy?", rows[0]["text"])

    def test_a_sentence_title_stays_with_the_later_answer(self):
        from tools.web_research import research

        notice = " ".join(["This notice repeats a general clause about tickets and seats."] * 30)
        page = (
            "<html><head><title>The refund policy is described below.</title></head><body><article>"
            "<p>" + notice + "</p>"
            "<p>Changes are allowed within 24 hours of departure.</p>"
            "</article></body></html>"
        )
        pages = {"https://news.example/robots.txt": "", "https://news.example/policy": page}

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("refund policy", ["https://news.example/policy"], fetch=fetch, top_k=1)
        self.assertTrue(rows)
        self.assertIn("24 hours", rows[0]["text"])
        self.assertIn("refund policy", rows[0]["text"].lower())

    def test_a_crawl_delay_is_honored_and_capped(self):
        from tools.web_research import crawl_delay_seconds, research

        self.assertEqual(crawl_delay_seconds("User-agent: *\nCrawl-delay: 0.5\n"), 0.5)
        robots = "User-agent: Googlebot\nCrawl-delay: 20\n\nUser-agent: *\nCrawl-delay: 30\n"
        self.assertEqual(crawl_delay_seconds(robots), 2.0)
        self.assertEqual(crawl_delay_seconds("User-agent: *\nDisallow: /private\n"), 0.0)
        page = "<html><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        pages = {
            "https://news.example/robots.txt": robots,
            "https://news.example/a": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        slept: list[float] = []
        with patch("time.sleep", side_effect=lambda seconds: slept.append(seconds)):
            rows = research("launch date", ["https://news.example/a"], fetch=fetch, top_k=1)
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertEqual(slept, [2.0])

    def test_a_crawl_delay_does_not_hold_up_another_site(self):
        from tools.web_research import research
        import threading

        slow_robots = "User-agent: *\nCrawl-delay: 2\n"
        slow_story = "<html><body><article><p>The slow site launch date was 12 March 2024 from the cape.</p></article></body></html>"
        fast_story = "<html><body><article><p>The fast site records a launch date of 4 July 2024 at the pad.</p></article></body></html>"
        pages = {
            "https://slow.example/robots.txt": slow_robots,
            "https://fast.example/robots.txt": "",
            "https://slow.example/a": slow_story,
            "https://fast.example/b": fast_story,
        }
        started_fast = threading.Event()
        slept: list[float] = []

        def fetch(url: str) -> str:
            if url == "https://fast.example/b":
                started_fast.set()
            if url not in pages:
                raise OSError(url)
            return pages[url]

        def sleep(seconds: float) -> None:
            slept.append(seconds)
            if not started_fast.wait(2):
                raise AssertionError("the other site waited for this crawl delay")

        with patch("time.sleep", side_effect=sleep):
            rows = research(
                "launch date",
                ["https://slow.example/a", "https://fast.example/b"],
                fetch=fetch,
                top_k=2,
            )
        self.assertEqual(slept, [2.0])
        cited = {row["url"] for row in rows}
        self.assertIn("https://fast.example/b", cited)
        self.assertIn("https://slow.example/a", cited)

    def test_a_more_specific_allow_is_read_when_the_site_is_disallowed(self):
        from tools.web_research import research

        robots = "User-agent: *\nDisallow: /\nAllow: /launch\n"
        story = "<html><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        secret = "<html><body><article><p>The private code is hidden from the crawl.</p></article></body></html>"
        fetched: list[str] = []
        pages = {
            "https://news.example/robots.txt": robots,
            "https://news.example/launch": story,
            "https://news.example/private": secret,
        }

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "launch date",
            ["https://news.example/launch", "https://news.example/private"],
            fetch=fetch,
            top_k=2,
        )
        self.assertIn("12 March 2024", "\n".join(row["text"] for row in rows))
        self.assertNotIn("https://news.example/private", fetched)
        self.assertTrue(any(url.endswith("/launch") for url in fetched))

    def test_a_shared_robot_group_still_blocks_a_private_path(self):
        from tools.web_research import crawl_delay_seconds, research, robots_allows

        robots = "User-agent: *\nUser-agent: Other\nDisallow: /private\nAllow: /private/launch\nCrawl-delay: 1\n"
        self.assertFalse(robots_allows("https://news.example/private", robots))
        self.assertTrue(robots_allows("https://news.example/private/launch", robots))
        self.assertEqual(crawl_delay_seconds(robots), 1.0)
        story = "<html><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        fetched: list[str] = []
        pages = {
            "https://news.example/robots.txt": robots,
            "https://news.example/private/launch": story,
            "https://news.example/private": story,
        }

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        with patch("time.sleep"):
            rows = research(
                "launch date",
                ["https://news.example/private/launch", "https://news.example/private"],
                fetch=fetch,
                top_k=1,
            )
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertNotIn("https://news.example/private", fetched)

    def test_an_end_anchored_rule_does_not_block_a_longer_path(self):
        from tools.web_research import research, robots_allows

        robots = "User-agent: *\nDisallow: /private$\n"
        self.assertFalse(robots_allows("https://news.example/private", robots))
        self.assertTrue(robots_allows("https://news.example/private/launch", robots))
        story = "<html><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        fetched: list[str] = []
        pages = {
            "https://news.example/robots.txt": robots,
            "https://news.example/private": story,
            "https://news.example/private/launch": story,
        }

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "launch date",
            ["https://news.example/private", "https://news.example/private/launch"],
            fetch=fetch,
            top_k=1,
        )
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertNotIn("https://news.example/private", fetched)
        self.assertTrue(any(url.endswith("/private/launch") for url in fetched))

    def test_a_query_rule_blocks_only_the_search_url(self):
        from tools.web_research import research, robots_allows

        robots = "User-agent: *\nDisallow: /search?\n"
        self.assertFalse(robots_allows("https://news.example/search?q=secret", robots))
        self.assertTrue(robots_allows("https://news.example/search", robots))
        story = "<html><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        secret = "<html><body><article><p>The private query code is hidden from the crawl.</p></article></body></html>"
        fetched: list[str] = []
        pages = {
            "https://news.example/robots.txt": robots,
            "https://news.example/search": story,
            "https://news.example/search?q=secret": secret,
        }

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "launch date",
            ["https://news.example/search", "https://news.example/search?q=secret"],
            fetch=fetch,
            top_k=2,
        )
        cited = "\n".join(row["text"] for row in rows)
        self.assertIn("12 March 2024", cited)
        self.assertNotIn("private query", cited)
        self.assertFalse(any("q=secret" in url for url in fetched))

    def test_a_wildcard_rule_blocks_the_hidden_path_only(self):
        from tools.web_research import _robots_matches, research, robots_allows

        robots = "User-agent: *\nDisallow: /private/*/hidden\n"
        self.assertFalse(robots_allows("https://news.example/private/a/hidden", robots))
        self.assertTrue(robots_allows("https://news.example/private/hidden", robots))
        self.assertTrue(_robots_matches("/files/a.pdf", "/*.pdf$"))
        self.assertFalse(_robots_matches("/files/a.pdf.txt", "/*.pdf$"))
        story = "<html><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        secret = "<html><body><article><p>The hidden path code is not for the crawl.</p></article></body></html>"
        fetched: list[str] = []
        pages = {
            "https://news.example/robots.txt": robots,
            "https://news.example/private/hidden": story,
            "https://news.example/private/a/hidden": secret,
        }

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(
            "launch date",
            ["https://news.example/private/hidden", "https://news.example/private/a/hidden"],
            fetch=fetch,
            top_k=2,
        )
        cited = "\n".join(row["text"] for row in rows)
        self.assertIn("12 March 2024", cited)
        self.assertNotIn("hidden path code", cited)
        self.assertFalse(any(url.endswith("/private/a/hidden") for url in fetched))

    def test_structured_article_text_is_cited_when_the_page_hides_it(self):
        from tools.web_research import research

        page = """
        <html><body>
          <nav><p>Shop shoes bags hats and weekly offers for every visitor today.</p></nav>
          <script type="application/ld+json">{not json</script>
          <script type="application/ld+json">
            {"@type":"Product","description":"Buy these shoes today with a weekly offer for travelers."}
          </script>
          <script type="application/ld+json">
            {"@type":"NewsArticle","headline":"Launch","datePublished":"2026-03-12","articleBody":"The launch date was 12 March 2024 from the cape."}
          </script>
        </body></html>
        """
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/launch": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date", ["https://news.example/launch"], fetch=fetch, top_k=2)
        self.assertTrue(rows)
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertNotIn("shoes", rows[0]["text"].lower())
        self.assertEqual(rows[0]["published"], "2026-03-12")
        self.assertEqual(rows[0]["title"], "Launch")

    def test_a_faq_answer_is_cited_when_the_page_is_only_a_notice(self):
        from tools.web_research import research

        page = """
        <html><body>
          <p>We use cookies to improve your visit. Accept all cookies.</p>
          <script type="application/ld+json">
            {"@type":"FAQPage","mainEntity":[
              {"@type":"Question","name":"Can I change my flight?",
               "acceptedAnswer":{"@type":"Answer","text":"<p>Changes are free more than 24 hours before departure.</p>"}}
            ]}
          </script>
          <script type="application/ld+json">
            {"@type":"HowTo","name":"Change a booking","step":[
              {"@type":"HowToStep","name":"Open the trip","text":"Open the trip and choose Change flight."}
            ]}
          </script>
        </body></html>
        """
        pages = {
            "https://help.example/robots.txt": "",
            "https://help.example/change": page,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("change my flight", ["https://help.example/change"], fetch=fetch, top_k=2)
        cited = "\n".join(row["text"] for row in rows)
        self.assertIn("Changes are free more than 24 hours before departure", cited)
        self.assertIn("Open the trip and choose Change flight", cited)
        self.assertNotIn("cookies", cited.lower())
        self.assertNotIn("<p>", cited)

    def test_a_structured_url_is_followed_when_the_page_has_no_links(self):
        from tools.web_research import research

        home = """
        <html><head><title></title></head><body>
          <script type="application/ld+json">
            {"@type":"NewsArticle","headline":"Launch","url":"https://news.example/launch","description":"A short pointer to the story."}
          </script>
        </body></html>
        """
        story = "<html><head><title>Launch</title></head><body><article><p>The launch date was 12 March 2024 from the cape.</p></article></body></html>"
        pages = {
            "https://news.example/robots.txt": "",
            "https://news.example/": home,
            "https://news.example/launch": story,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date", ["https://news.example/"], fetch=fetch, top_k=2)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://news.example/launch")
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertEqual(rows[0]["title"], "Launch")

    def test_the_newer_page_is_cited_when_the_question_asks_for_the_latest(self):
        from tools.web_research import prefer_newer, published_date, research

        self.assertEqual(published_date('<time datetime="2026-13-40"></time>'), "")
        old = """
        <html><head><meta property="article:published_time" content="2020-01-15T08:00:00Z"></head>
        <body><article><p>The winter fare is 400 dollars on the published schedule.</p></article></body></html>
        """
        new = """
        <html><head><meta property="article:published_time" content="2026-10-01T08:00:00Z"></head>
        <body><article><p>The winter fare is 250 dollars on the published schedule.</p></article></body></html>
        """
        pages = {
            "https://old.example/robots.txt": "",
            "https://new.example/robots.txt": "",
            "https://old.example/fare": old,
            "https://new.example/fare": new,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        with patch("tools.web_research.cross_encoder_rerank", return_value=None):
            rows = research(
                "latest winter fare",
                ["https://old.example/fare", "https://new.example/fare"],
                fetch=fetch,
                top_k=2,
            )
        self.assertEqual(rows[0]["url"], "https://new.example/fare")
        self.assertEqual(rows[0]["published"], "2026-10-01")
        self.assertIn("250", rows[0]["text"])
        kept = prefer_newer(
            "latest fare",
            [
                {"url": "old", "published": "2020-01-01", "score": "3.000"},
                {"url": "new", "published": "2026-10-01", "score": "0.100"},
            ],
        )
        self.assertEqual(kept[0]["url"], "old")

    def test_a_named_year_cites_the_page_published_that_year(self):
        from tools.web_research import prefer_newer, research

        old = """
        <html><head><meta property="article:published_time" content="2020-01-15T08:00:00Z"></head>
        <body><article><p>The winter fare is 400 dollars on the published schedule.</p></article></body></html>
        """
        new = """
        <html><head><meta property="article:published_time" content="2026-10-01T08:00:00Z"></head>
        <body><article><p>The winter fare is 250 dollars on the published schedule.</p></article></body></html>
        """
        pages = {
            "https://old.example/robots.txt": "",
            "https://new.example/robots.txt": "",
            "https://old.example/fare": old,
            "https://new.example/fare": new,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        with patch("tools.web_research.cross_encoder_rerank", return_value=None):
            rows = research(
                "winter fare 2020",
                ["https://new.example/fare", "https://old.example/fare"],
                fetch=fetch,
                top_k=2,
            )
        self.assertEqual(rows[0]["url"], "https://old.example/fare")
        self.assertEqual(rows[0]["published"], "2020-01-15")
        self.assertIn("400", rows[0]["text"])
        kept = prefer_newer(
            "winter fare 2020",
            [
                {"url": "new", "published": "2026-10-01", "score": "3.000"},
                {"url": "old", "published": "2020-01-15", "score": "0.100"},
            ],
        )
        self.assertEqual(kept[0]["url"], "new")

    def test_a_paraphrase_finds_the_refund_page_that_keywords_miss(self):
        from tools.web_research import bm25_rank, research

        refund = "<html><body><p>Our refund policy lets you return damaged goods within 30 days.</p></body></html>"
        noise = "<html><body><p>The weather is mild and the park is open today.</p></body></html>"
        pages = {
            "https://shop.example/robots.txt": "",
            "https://news.example/robots.txt": "",
            "https://shop.example/refund": refund,
            "https://news.example/weather": noise,
        }
        query = "how do I send back a broken purchase"
        chunks = [
            "Our refund policy lets you return damaged goods within 30 days.",
            "The weather is mild and the park is open today.",
        ]
        self.assertEqual(bm25_rank(query, chunks), [])

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research(query, ["https://shop.example/refund", "https://news.example/weather"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/refund")
        self.assertIn("30 days", rows[0]["text"])

    def test_minilm_scores_the_refund_passage_above_the_weather(self):
        from tools.web_research import cross_encoder_rerank

        order = cross_encoder_rerank(
            "how do I send back a broken purchase",
            [
                "Our refund policy lets you return damaged goods within 30 days.",
                "The weather is mild and the park is open today.",
            ],
        )
        if order is None:
            self.skipTest("MiniLM cross-encoder is not loadable on this runner")
        self.assertEqual(order[0][0], 0)
        self.assertGreater(order[0][1], order[1][1])

    def test_a_linked_page_is_read_and_a_disallowed_link_is_not(self):
        from tools.web_research import research

        index = (
            "<html><head><title>Roundup</title></head><body>"
            "<p>Headlines from today.</p>"
            '<a href="/policy">policy</a>'
            '<a href="/private/note">secret</a>'
            "</body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "User-agent: *\nDisallow: /private\n",
            "https://shop.example/roundup": index,
            "https://shop.example/policy": policy,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/roundup"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertEqual(rows[0]["title"], "Refunds")
        self.assertIn("12 March 2024", rows[0]["text"])
        self.assertNotIn("https://shop.example/private/note", fetched)

    def test_a_fact_two_links_away_is_read(self):
        from tools.web_research import research

        index = (
            "<html><head><title>Roundup</title></head><body>"
            "<p>Headlines from today.</p>"
            '<a href="/section">section</a>'
            "</body></html>"
        )
        section = (
            "<html><head><title>Section</title></head><body>"
            "<p>More headlines.</p>"
            '<a href="/policy">policy</a>'
            "</body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/roundup": index,
            "https://shop.example/section": section,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/roundup"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertEqual(rows[0]["title"], "Refunds")
        self.assertIn("12 March 2024", rows[0]["text"])

    def test_the_next_page_is_read_when_the_header_fills_the_link_list(self):
        from tools.web_research import research

        nav = "".join(f'<a href="/nav{i}">n</a>' for i in range(8))
        index = (
            "<html><head><title>Flights</title>"
            '<link rel="next" href="/later"></head><body>'
            "<p>Morning flights only.</p>"
            f"{nav}"
            '<a href="/later" rel="next">Next</a>'
            "</body></html>"
        )
        later = (
            "<html><head><title>Later flights</title></head><body>"
            "<p>The evening fare for PB-1003 is 190 dollars.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/flights": index,
            "https://shop.example/later": later,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("evening fare PB-1003", ["https://shop.example/flights"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/later")
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertEqual(fetched.count("https://shop.example/later"), 1)

        blocked = {
            "https://shop.example/robots.txt": "User-agent: *\nDisallow: /later\n",
            "https://shop.example/flights": index,
            "https://shop.example/later": later,
        }
        fetched.clear()

        def fetch_blocked(url: str) -> str:
            fetched.append(url)
            if url not in blocked:
                raise OSError(url)
            return blocked[url]

        research("evening fare PB-1003", ["https://shop.example/flights"], fetch=fetch_blocked)
        self.assertNotIn("https://shop.example/later", fetched)

    def test_a_link_named_next_is_read_when_it_has_no_rel(self):
        from tools.web_research import research

        nav = "".join(f'<a href="/nav{i}">n</a>' for i in range(7))
        index = (
            "<html><head><title>Flights</title></head><body>"
            "<p>Morning flights only.</p>"
            f"{nav}"
            '<a href="/wrong">Next week</a>'
            '<a href="/later">Next</a>'
            "</body></html>"
        )
        later = (
            "<html><head><title>Later flights</title></head><body>"
            "<p>The evening fare for PB-1003 is 190 dollars.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/flights": index,
            "https://shop.example/later": later,
            "https://shop.example/wrong": "<html><title>Soon</title><body><p>Next week is full.</p></body></html>",
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("evening fare PB-1003", ["https://shop.example/flights"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/later")
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertIn("https://shop.example/later", fetched)

    def test_a_nofollow_link_is_not_fetched(self):
        from tools.web_research import research

        index = (
            "<html><head><title>Roundup</title></head><body>"
            "<p>Headlines from today.</p>"
            '<a href="/secret" rel="nofollow">sponsored note</a>'
            '<a href="/policy">policy</a>'
            '<a href="/later" rel="next nofollow">Next</a>'
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/roundup": index,
            "https://shop.example/policy": (
                "<html><head><title>Refunds</title></head><body>"
                "<p>The launch date was 12 March 2024 from the cape.</p>"
                "</body></html>"
            ),
            "https://shop.example/secret": (
                "<html><head><title>Secret</title></head><body>"
                "<p>The vault code is 9912.</p></body></html>"
            ),
            "https://shop.example/later": (
                "<html><head><title>Later</title></head><body>"
                "<p>The evening fare for PB-1003 is 190 dollars.</p></body></html>"
            ),
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/roundup"], fetch=fetch)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertNotIn("https://shop.example/secret", fetched)
        self.assertNotIn("https://shop.example/later", fetched)

    def test_tracking_parameters_and_a_trailing_slash_are_one_page(self):
        from tools.web_research import research

        index = (
            "<html><head><title>Roundup</title></head><body>"
            '<a href="/policy?utm_source=newsletter">a</a>'
            '<a href="/policy/">b</a>'
            "</body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/roundup": index,
            "https://shop.example/policy": policy,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/roundup?utm_medium=email"], fetch=fetch)
        self.assertEqual(fetched.count("https://shop.example/policy"), 1)
        self.assertFalse(any("utm_" in url for url in fetched))
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertEqual(rows[0]["title"], "Refunds")

    def test_a_soft_404_is_not_the_citation(self):
        import tempfile
        from pathlib import Path

        from tools.web_research import _load_index, research

        missing = (
            "<html><head><title>Page not found</title></head><body>"
            "<p>12 March 2024 was not found on this site.</p>"
            "</body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/missing": missing,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            rows = research(
                "launch date 12 March 2024",
                ["https://shop.example/missing", "https://shop.example/policy"],
                fetch=fetch,
                index_path=index,
                now=1_000,
                max_age_sec=100,
            )
            self.assertEqual(rows[0]["url"], "https://shop.example/policy")
            self.assertNotIn("https://shop.example/missing", _load_index(index))

    def test_a_sign_in_page_is_not_the_citation(self):
        import tempfile
        from pathlib import Path

        from tools.web_research import _load_index, research

        gate = (
            "<html><head><title>Sign in to continue</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        guide = (
            "<html><head><title>How to sign in to the refund portal</title></head><body>"
            "<p>The refund desk opens at 9.</p></body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/gate": gate,
            "https://shop.example/guide": guide,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            rows = research(
                "launch date 12 March 2024",
                ["https://shop.example/gate", "https://shop.example/policy"],
                fetch=fetch,
                index_path=index,
                now=1_000,
                max_age_sec=100,
            )
            self.assertEqual(rows[0]["url"], "https://shop.example/policy")
            self.assertNotIn("https://shop.example/gate", _load_index(index))
            guide_rows = research(
                "refund desk opens",
                ["https://shop.example/guide"],
                fetch=fetch,
            )
            self.assertTrue(guide_rows)
            self.assertEqual(guide_rows[0]["url"], "https://shop.example/guide")
            self.assertIn("refund desk", guide_rows[0]["text"].lower())

    def test_a_forbidden_city_article_is_cited_and_a_403_page_is_not(self):
        from tools.web_research import research

        city = (
            "<html><head><title>Forbidden City evening fare is 190 dollars</title></head>"
            "<body><p>PB-1003 departs at 21:05.</p></body></html>"
        )
        blocked = (
            "<html><head><title>403 Forbidden</title></head><body>"
            "<p>The evening fare for PB-1003 is 190 dollars.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/city": city,
            "https://shop.example/blocked": blocked,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research(
            "PB-1003 evening fare",
            ["https://shop.example/city", "https://shop.example/blocked"],
            fetch=fetch,
        )
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/city")
        self.assertIn("190 dollars", rows[0]["text"])
        self.assertNotIn("https://shop.example/blocked", [row["url"] for row in rows])

    def test_a_script_filled_page_is_read_from_the_rendered_html(self):
        from tools.web_research import research

        shell = "<html><head><title>Fares</title></head><body><div id='app'></div></body></html>"
        filled = (
            "<html><head><title>Fares</title></head><body>"
            "<p>The evening fare for PB-1003 is 190 dollars.</p></body></html>"
        )
        article = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fare": shell,
            "https://shop.example/policy": article,
        }
        rendered: list[str] = []

        def fetch(url: str) -> str:
            return pages[url]

        def render(url: str) -> str:
            rendered.append(url)
            return filled if url.endswith("/fare") else ""

        rows = research(
            "PB-1003 evening fare",
            ["https://shop.example/fare", "https://shop.example/policy"],
            fetch=fetch,
            render=render,
        )
        self.assertEqual(rendered, ["https://shop.example/fare"])
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/fare")
        self.assertIn("190 dollars", rows[0]["text"])

    def test_a_link_that_appears_after_scripts_is_followed(self):
        from tools.web_research import research

        shell = "<html><head><title>Fares</title></head><body><div id='app'></div></body></html>"
        shown = (
            "<html><head><title>Fares</title></head><body>"
            '<a href="/later">Next</a><p>Schedule</p></body></html>'
        )
        later = (
            "<html><head><title>Later flights</title></head><body>"
            "<p>The evening fare for PB-1003 is 190 dollars.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fare": shell,
            "https://shop.example/later": later,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        def render(url: str) -> str:
            return shown if url.endswith("/fare") else ""

        rows = research(
            "PB-1003 evening fare",
            ["https://shop.example/fare"],
            fetch=fetch,
            render=render,
        )
        self.assertIn("https://shop.example/later", fetched)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/later")
        self.assertIn("190 dollars", rows[0]["text"])

    def test_a_rendered_sign_in_wall_is_not_the_citation(self):
        from tools.web_research import research

        shell = "<html><head><title>Fares</title></head><body><div id='app'></div></body></html>"
        wall = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Sign in to continue. The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape. "
            + ("The refund desk stays open. " * 20)
            + "Sign in to continue is explained in the guide.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fare": shell,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        def render(url: str) -> str:
            return wall if url.endswith("/fare") else ""

        rows = research(
            "launch date 12 March 2024",
            ["https://shop.example/fare", "https://shop.example/policy"],
            fetch=fetch,
            render=render,
        )
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertNotIn("https://shop.example/fare", [row["url"] for row in rows])

    def test_a_sign_in_wall_does_not_lead_the_crawl_to_its_links(self):
        from tools.web_research import research

        shell = "<html><head><title>Fares</title></head><body><div id='app'></div></body></html>"
        wall = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Sign in to continue.</p>"
            '<a href="/secret">account</a>'
            "</body></html>"
        )
        secret = (
            "<html><head><title>Account</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fare": shell,
            "https://shop.example/secret": secret,
            "https://shop.example/policy": policy,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        def render(url: str) -> str:
            return wall if url.endswith("/fare") else ""

        rows = research(
            "launch date 12 March 2024",
            ["https://shop.example/fare", "https://shop.example/policy"],
            fetch=fetch,
            render=render,
        )
        self.assertNotIn("https://shop.example/secret", fetched)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")

    def test_a_long_title_does_not_save_a_sign_in_page(self):
        from tools.web_research import research

        title = "Evening fares and seasonal schedules for winter travel " * 8
        wall = (
            f"<html><head><title>{title}</title></head><body>"
            "<p>Sign in to continue.</p></body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/wall": wall,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research(
            "launch date 12 March 2024",
            ["https://shop.example/wall", "https://shop.example/policy"],
            fetch=fetch,
        )
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertNotIn("https://shop.example/wall", [row["url"] for row in rows])

    def test_a_short_paywall_or_script_prompt_is_not_the_citation(self):
        from tools.web_research import research

        paywall = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Subscribers only. The launch date was 12 March 2024 from the cape.</p>"
            '<a href="/secret">account</a></body></html>'
        )
        script = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Enable JavaScript to view the evening fare.</p></body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/paywall": paywall,
            "https://shop.example/script": script,
            "https://shop.example/secret": (
                "<html><title>Secret</title><body><p>The vault code is 9912.</p></body></html>"
            ),
            "https://shop.example/policy": policy,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            return pages[url]

        rows = research(
            "launch date 12 March 2024",
            ["https://shop.example/paywall", "https://shop.example/script", "https://shop.example/policy"],
            fetch=fetch,
        )
        self.assertNotIn("https://shop.example/secret", fetched)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertNotIn("https://shop.example/paywall", [row["url"] for row in rows])
        self.assertNotIn("https://shop.example/script", [row["url"] for row in rows])

    def test_an_impossible_published_date_is_ignored(self):
        from tools.web_research import published_date, research

        self.assertEqual(
            published_date('<html><head><meta property="article:published_time" content="2026-02-31"></head></html>'),
            "",
        )
        self.assertEqual(published_date('<html><body><time datetime="2026-02-29"></time></body></html>'), "")
        self.assertEqual(published_date('<html><body><time datetime="2024-02-29"></time></body></html>'), "2024-02-29")
        self.assertEqual(published_date('<html><body><time datetime="2028-02-29"></time></body></html>'), "")
        self.assertEqual(published_date('<html><body><time datetime="2099-01-01"></time></body></html>'), "")
        fake = (
            "<html><head><title>Old</title>"
            '<meta property="article:published_time" content="2026-02-31">'
            "</head><body><p>The launch date was 1 January 2020 from the cape.</p></body></html>"
        )
        real = (
            "<html><head><title>Refunds</title>"
            '<meta property="article:published_time" content="2024-03-12">'
            "</head><body><p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fake": fake,
            "https://shop.example/policy": real,
        }

        def fetch(url: str) -> str:
            return pages[url]

        with patch("tools.web_research.cross_encoder_rerank", return_value=None):
            rows = research(
                "latest launch date",
                ["https://shop.example/fake", "https://shop.example/policy"],
                fetch=fetch,
            )
        self.assertTrue(rows)
        by_url = {row["url"]: row for row in rows}
        self.assertEqual(by_url["https://shop.example/fake"].get("published") or "", "")
        self.assertEqual(by_url["https://shop.example/policy"]["published"], "2024-03-12")
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")

    def test_a_1969_page_is_used_when_the_question_names_that_year(self):
        from tools.web_research import published_date, research

        self.assertEqual(published_date('<html><body><time datetime="1969-07-20"></time></body></html>'), "1969-07-20")
        self.assertEqual(published_date('<html><body><time datetime="1899-01-01"></time></body></html>'), "")
        landing = (
            "<html><head><title>Landing</title>"
            '<meta property="article:published_time" content="1969-07-20">'
            "</head><body><p>The winter fare is 400 dollars on the published schedule.</p></body></html>"
        )
        recap = (
            "<html><head><title>Recap</title>"
            '<meta property="article:published_time" content="2020-01-15">'
            "</head><body><p>The winter fare is 250 dollars on the published schedule.</p></body></html>"
        )
        pages = {
            "https://old.example/robots.txt": "",
            "https://new.example/robots.txt": "",
            "https://old.example/landing": landing,
            "https://new.example/recap": recap,
        }

        def fetch(url: str) -> str:
            return pages[url]

        with patch("tools.web_research.cross_encoder_rerank", return_value=None):
            rows = research(
                "winter fare 1969",
                ["https://new.example/recap", "https://old.example/landing"],
                fetch=fetch,
                top_k=2,
            )
        self.assertEqual(rows[0]["url"], "https://old.example/landing")
        self.assertEqual(rows[0]["published"], "1969-07-20")

    def test_a_render_that_lands_on_a_private_address_is_discarded(self):
        from unittest.mock import patch

        from tools.web_research import _render_thin_page

        class Private:
            def goto(self, url: str) -> str:
                return ""

            def page_url(self) -> str:
                return "http://127.0.0.1/secret"

            def html(self) -> str:
                return "<p>The vault code is 9912.</p>"

            def close(self) -> None:
                return None

        class Public:
            def goto(self, url: str) -> str:
                return ""

            def page_url(self) -> str:
                return "https://shop.example/fare"

            def html(self) -> str:
                return "<p>The evening fare for PB-1003 is 190 dollars.</p>"

            def close(self) -> None:
                return None

        with patch("agents.browser_use.playwright_session.PlaywrightSession", Private):
            self.assertEqual(_render_thin_page("https://shop.example/fare"), "")
        with patch("agents.browser_use.playwright_session.PlaywrightSession", Public):
            text = _render_thin_page("https://shop.example/fare")
        self.assertIn("190 dollars", text)

    def test_a_research_render_does_not_request_a_private_or_local_address(self):
        import socket

        from tools.web_research import render_request_allowed

        def public(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

        def loopback(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

        with patch("tools.web_research.socket.getaddrinfo", public):
            self.assertTrue(render_request_allowed("https://shop.example/fare"))
        with patch("tools.web_research.socket.getaddrinfo", loopback):
            self.assertFalse(render_request_allowed("http://evil.test/secret"))
        self.assertTrue(render_request_allowed("about:blank"))
        self.assertFalse(render_request_allowed("http://127.0.0.1/secret"))
        self.assertFalse(render_request_allowed("http://2130706433/secret"))
        self.assertFalse(render_request_allowed("file:///C:/secret.txt"))

    def test_link_following_stops_at_six_pages(self):
        from tools.web_research import research

        links = "".join(f'<a href="/n{i}">note {i}</a>' for i in range(6))
        first = (
            "<html><head><title>Roundup</title></head><body>"
            f"<p>Headlines from today.</p>{links}</body></html>"
        )
        second = (
            "<html><head><title>More</title></head><body>"
            "<p>More headlines from today.</p>"
            '<a href="/hidden">hidden</a></body></html>'
        )
        hidden = (
            "<html><head><title>Hidden</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/first": first,
            "https://shop.example/second": second,
            "https://shop.example/hidden": hidden,
        }
        for i in range(6):
            pages[f"https://shop.example/n{i}"] = (
                "<html><head><title>Note</title></head><body><p>Nothing about a launch.</p></body></html>"
            )
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if url not in pages:
                raise OSError(url)
            return pages[url]

        research(
            "launch date 12 March 2024",
            ["https://shop.example/first", "https://shop.example/second"],
            fetch=fetch,
        )
        self.assertNotIn("https://shop.example/hidden", fetched)
        self.assertLessEqual(sum(1 for url in fetched if "/n" in url), 6)

    def test_a_noindex_page_is_not_the_citation(self):
        import tempfile
        from pathlib import Path

        from tools.web_research import _load_index, research

        hidden = (
            "<html><head><title>Hidden</title>"
            '<meta name="robots" content="noindex">'
            "</head><body><p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/hidden": hidden,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            rows = research(
                "launch date 12 March 2024",
                ["https://shop.example/hidden", "https://shop.example/policy"],
                fetch=fetch,
                index_path=index,
                now=1_000,
                max_age_sec=100,
            )
            self.assertEqual(rows[0]["url"], "https://shop.example/policy")
            self.assertNotIn("https://shop.example/hidden", _load_index(index))

    def test_an_x_robots_tag_noindex_is_not_cited_and_nofollow_is_not_followed(self):
        import tempfile
        from pathlib import Path

        from tools.web_research import _load_index, research

        roundup = (
            "<html><head><title>Roundup</title></head><body>"
            "<p>Headlines from today.</p>"
            '<a href="/policy">policy</a>'
            "</body></html>"
        )
        hidden = (
            "<html><head><title>Hidden</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The public note is the refund desk.</p></body></html>"
        )
        headers = {
            "https://shop.example/roundup": {"X-Robots-Tag": "noindex, nofollow"},
            "https://shop.example/hidden": {"X-Robots-Tag": "noindex"},
            "https://shop.example/other": {"X-Robots-Tag": "googlebot: noindex"},
        }
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/roundup": roundup,
            "https://shop.example/policy": policy,
            "https://shop.example/hidden": hidden,
            "https://shop.example/other": hidden,
        }
        fetched: list[str] = []

        def fetch(url: str):
            fetched.append(url)
            body = pages[url]
            if url in headers:
                return body, headers[url]
            return body

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            rows = research(
                "launch date 12 March 2024",
                ["https://shop.example/roundup", "https://shop.example/hidden"],
                fetch=fetch,
                index_path=index,
                now=1_000,
                max_age_sec=100,
            )
            self.assertFalse(rows)
            self.assertNotIn("https://shop.example/policy", fetched)
            self.assertNotIn("https://shop.example/hidden", _load_index(index))

        fetched.clear()
        rows = research(
            "launch date 12 March 2024",
            ["https://shop.example/other"],
            fetch=fetch,
        )
        self.assertTrue(rows)
        self.assertEqual(rows[0]["url"], "https://shop.example/other")
        self.assertIn("12 March 2024", rows[0]["text"])

    def test_a_canonical_link_is_the_cited_url(self):
        import tempfile
        from pathlib import Path

        from tools.web_research import _load_index, research

        copy = (
            "<html><head><title>Refunds</title>"
            '<link rel="canonical" href="https://shop.example/policy">'
            "</head><body><p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/policy?id=1": copy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            rows = research(
                "launch date 12 March 2024",
                ["https://shop.example/policy?id=1"],
                fetch=fetch,
                index_path=index,
                now=1_000,
                max_age_sec=100,
            )
            self.assertEqual(rows[0]["url"], "https://shop.example/policy")
            self.assertEqual([row["url"] for row in rows].count("https://shop.example/policy"), 1)
            saved = _load_index(index)
            self.assertIn("https://shop.example/policy", saved)
            self.assertNotIn("https://shop.example/policy?id=1", saved)

    def test_the_citation_is_the_sentence_not_the_long_introduction(self):
        from tools.web_research import research

        filler = "alpha " * 90
        policy = (
            "<html><head><title>Refunds</title></head><body><p>"
            + filler
            + "The launch date was 12 March 2024 from the cape.</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/policy"], fetch=fetch)
        text = rows[0]["text"]
        self.assertIn("12 March 2024", text)
        self.assertLess(text.count("alpha"), 15)
        self.assertLess(len(text), 400)

    def test_the_citation_skips_an_earlier_mention_of_one_word(self):
        from tools.web_research import research

        filler = "alpha " * 80
        policy = (
            "<html><head><title>Fares</title></head><body><p>"
            "The fare policy applies to every ticket. "
            + filler
            + "PB-1003 evening fare is 190 dollars."
            "</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/fares": policy,
        }

        def fetch(url: str) -> str:
            return pages[url]

        rows = research("PB-1003 evening fare", ["https://shop.example/fares"], fetch=fetch)
        text = rows[0]["text"]
        self.assertIn("190 dollars", text)
        self.assertIn("1003", text)
        self.assertLess(text.count("alpha"), 15)

    def test_a_sitemap_names_the_page_when_the_home_page_has_no_links(self):
        from tools.web_research import research

        home = "<html><head><title>Roundup</title></head><body><p>Headlines from today.</p></body></html>"
        sitemap = (
            "<?xml version='1.0'?><urlset>"
            "<url><loc>https://shop.example/policy</loc></url>"
            "</urlset>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example": home,
            "https://shop.example/sitemap.xml": sitemap,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/"], fetch=fetch)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertEqual(rows[0]["title"], "Refunds")
        self.assertIn("12 March 2024", rows[0]["text"])

    def test_a_sitemap_index_leads_to_the_article(self):
        from tools.web_research import research

        home = "<html><head><title>Roundup</title></head><body><p>Headlines from today.</p></body></html>"
        index = (
            "<?xml version='1.0'?><sitemapindex>"
            "<sitemap><loc>https://shop.example/sitemap-pages.xml</loc></sitemap>"
            "</sitemapindex>"
        )
        child = (
            "<?xml version='1.0'?><urlset>"
            "<url><loc>https://shop.example/policy</loc></url>"
            "</urlset>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example": home,
            "https://shop.example/sitemap.xml": index,
            "https://shop.example/sitemap-pages.xml": child,
            "https://shop.example/policy": policy,
        }

        def fetch(url: str) -> str:
            if url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/"], fetch=fetch)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertEqual(rows[0]["title"], "Refunds")
        self.assertIn("12 March 2024", rows[0]["text"])

    def test_a_private_address_is_not_fetched(self):
        from tools.web_research import research

        home = (
            "<html><head><title>Roundup</title></head><body>"
            '<a href="http://127.0.0.1/secret">local</a>'
            '<a href="https://shop.example/policy">policy</a>'
            "</body></html>"
        )
        policy = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/": home,
            "https://shop.example/policy": policy,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            if "127.0.0.1" in url or url not in pages:
                raise OSError(url)
            return pages[url]

        rows = research("launch date 12 March 2024", ["https://shop.example/"], fetch=fetch)
        self.assertEqual(rows[0]["url"], "https://shop.example/policy")
        self.assertFalse(any("127.0.0.1" in url for url in fetched))
        self.assertEqual(research("secret", ["http://127.0.0.1/secret"], fetch=fetch), [])
        from tools.web_research import public_web_url

        self.assertFalse(public_web_url("http://[::ffff:127.0.0.1]/secret"))
        self.assertFalse(public_web_url("http://2130706433/"))
        self.assertFalse(public_web_url("http://0x7f000001/"))
        self.assertFalse(public_web_url("http://127.1/"))
        self.assertFalse(public_web_url("http://192.168.1.1/"))
        self.assertFalse(public_web_url("http://100.64.0.1/"))
        self.assertTrue(public_web_url("http://8.8.8.8/"))
        import ipaddress

        real_global = ipaddress.IPv4Address.is_global.fget

        def global_for_shared(self):
            if self in ipaddress.ip_network("100.64.0.0/10"):
                return True
            return real_global(self)

        with patch.object(ipaddress.IPv4Address, "is_global", property(global_for_shared)):
            self.assertFalse(public_web_url("http://100.64.0.1/"))
            self.assertFalse(public_web_url("http://192.168.1.1/"))
        self.assertTrue(public_web_url("https://shop.example/policy"))

    def test_a_redirect_to_loopback_is_not_followed(self):
        from tools.web_research import follow_public

        asked: list[str] = []

        def get(url: str):
            asked.append(url)
            if url == "https://shop.example/go":
                return 302, {"Location": "http://127.0.0.1/secret"}, ""
            raise AssertionError(url)

        with self.assertRaises(OSError):
            follow_public("https://shop.example/go", get)
        self.assertEqual(asked, ["https://shop.example/go"])

        def ok(url: str):
            if url == "https://shop.example/go":
                return 302, {"Location": "https://shop.example/policy"}, ""
            if url == "https://shop.example/policy":
                return 200, {}, "<p>The launch date was 12 March 2024 from the cape.</p>"
            raise AssertionError(url)

        body = follow_public("https://shop.example/go", ok)
        self.assertIn("12 March 2024", body)

    def test_a_hostname_that_resolves_to_loopback_is_not_fetched(self):
        import socket

        from tools.web_research import _http_document, host_resolves_public

        def loopback(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

        class Client:
            def __init__(self, *args, **kwargs):
                pass

            def stream(self, method, url, **kwargs):
                raise AssertionError(url)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("tools.web_research.socket.getaddrinfo", loopback), patch("httpx.Client", Client):
            self.assertFalse(host_resolves_public("http://evil.test/secret"))
            with self.assertRaises(OSError):
                _http_document("http://evil.test/secret")

    def test_a_later_dns_answer_cannot_move_the_connection(self):
        import socket

        from tools.web_research import _http_document

        def lookup(host, *_args, **_kwargs):
            if host == "shop.example":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]
            if host == "evil.test":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
            raise AssertionError(host)

        class Response:
            def __init__(self, status, location=""):
                self.status_code = status
                self.headers = {"content-type": "text/html; charset=utf-8"}
                if location:
                    self.headers["location"] = location
                self.encoding = "utf-8"

            def iter_bytes(self):
                if self.status_code == 200:
                    yield b"<p>The launch date was 12 March 2024 from the cape.</p>"

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        seen = []

        class Client:
            def __init__(self, *_args, **_kwargs):
                pass

            def stream(self, method, url, headers=None, extensions=None, **_kwargs):
                seen.append((url, dict(headers or {}), dict(extensions or {})))
                if "evil.test" in url or "127.0.0.1" in url:
                    return Response(200)
                return Response(302, "http://evil.test/secret")

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        with patch("tools.web_research.socket.getaddrinfo", lookup), patch("httpx.Client", Client):
            with self.assertRaises(OSError):
                _http_document("http://shop.example/policy")
        self.assertEqual(seen, [("http://8.8.8.8/policy", {"Host": "shop.example"}, {})])

    def test_https_keeps_the_name_for_the_certificate(self):
        import socket

        from tools.web_research import _pinned_fetch

        def lookup(host, *_args, **_kwargs):
            self.assertEqual(host, "shop.example")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

        with patch("tools.web_research.socket.getaddrinfo", lookup):
            pinned, headers, extensions = _pinned_fetch("https://shop.example/policy")
        self.assertEqual(pinned, "https://8.8.8.8/policy")
        self.assertEqual(headers["Host"], "shop.example")
        self.assertEqual(extensions["sni_hostname"], "shop.example")

    def test_a_second_lookup_cannot_move_the_fetch_to_loopback(self):
        import socket

        from tools.web_research import _http_document

        seen: dict[str, str] = {}

        def rebound(host, *args, **kwargs):
            if host == "rebind.example":
                seen["name"] = str(int(seen.get("name") or 0) + 1)
                if seen["name"] == "1":
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 9))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, 0))]

        class Response:
            status_code = 200
            headers: dict[str, str] = {}
            encoding = "utf-8"

            def iter_bytes(self):
                yield b"ok"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Client:
            def __init__(self, *args, **kwargs):
                pass

            def stream(self, method, url, **kwargs):
                seen["url"] = url
                seen["host"] = (kwargs.get("headers") or {}).get("Host", "")
                return Response()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("tools.web_research.socket.getaddrinfo", rebound), patch("httpx.Client", Client):
            body, _headers = _http_document("http://rebind.example/secret")
        self.assertEqual(body, "ok")
        self.assertEqual(seen["name"], "1")
        self.assertTrue(seen["url"].startswith("http://8.8.8.8/"))
        self.assertEqual(seen["host"], "rebind.example")
        self.assertNotIn("127.0.0.1", seen["url"])

    def test_a_fresh_page_is_kept_and_a_stale_page_is_fetched_again(self):
        from tools.web_research import research

        page = "<html><head><title>Refunds</title></head><body><p>The launch date was 12 March 2024 from the cape.</p></body></html>"
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/policy": page,
        }
        fetched: list[str] = []

        def fetch(url: str) -> str:
            fetched.append(url)
            return pages[url]

        store: dict = {}
        query = "launch date 12 March 2024"
        seeds = ["https://shop.example/policy"]
        first = research(query, seeds, fetch=fetch, cache=store, max_age_sec=100, now=1_000)
        self.assertIn("12 March 2024", first[0]["text"])
        after_first = fetched.count("https://shop.example/policy")
        research(query, seeds, fetch=fetch, cache=store, max_age_sec=100, now=1_050)
        self.assertEqual(fetched.count("https://shop.example/policy"), after_first)
        research(query, seeds, fetch=fetch, cache=store, max_age_sec=100, now=1_200)
        self.assertEqual(fetched.count("https://shop.example/policy"), after_first + 1)

    def test_a_saved_page_answers_without_fetching_until_it_is_stale(self):
        import tempfile
        from pathlib import Path

        from tools.web_research import research

        page = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/policy": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        def unavailable(url: str) -> str:
            raise OSError(url)

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            seeds = ["https://shop.example/policy"]
            saved = research(
                "launch date",
                seeds,
                fetch=fetch,
                index_path=index,
                max_age_sec=100,
                now=1_000,
            )
            self.assertIn("12 March 2024", saved[0]["text"])
            later = research(
                "12 March 2024",
                seeds,
                fetch=unavailable,
                index_path=index,
                max_age_sec=100,
                now=1_050,
            )
            self.assertEqual(later[0]["url"], "https://shop.example/policy")
            self.assertEqual(later[0]["title"], "Refunds")
            stale = research(
                "12 March 2024",
                seeds,
                fetch=unavailable,
                index_path=index,
                max_age_sec=100,
                now=1_200,
            )
            self.assertEqual(stale, [])

    def test_a_saved_page_answers_when_live_search_finds_nothing(self):
        import time
        from unittest.mock import patch

        from tools.web_research import index_file, research, research_query

        page = (
            "<html><head><title>Refunds</title></head><body>"
            "<p>The launch date was 12 March 2024 from the cape.</p>"
            "</body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/policy": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        research(
            "launch date",
            ["https://shop.example/policy"],
            fetch=fetch,
            index_path=index_file(),
            max_age_sec=3600,
            now=time.time(),
        )
        with patch("tools.web_research.discover_urls", return_value=[]):
            text = research_query("12 March 2024")
        self.assertIn("Refunds", text)
        self.assertIn("12 March 2024", text)
        self.assertIn("https://shop.example/policy", text)


    def test_a_saved_page_keeps_a_bounded_excerpt(self):
        import tempfile
        from pathlib import Path

        from tools.web_research import _load_index, research

        page = (
            "<html><head><title>Refunds</title></head><body><p>"
            + ("word " * 4000)
            + "TAIL-MARKER</p></body></html>"
        )
        pages = {
            "https://shop.example/robots.txt": "",
            "https://shop.example/policy": page,
        }

        def fetch(url: str) -> str:
            return pages[url]

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            rows = research(
                "word",
                ["https://shop.example/policy"],
                fetch=fetch,
                index_path=index,
                now=1_000,
                max_age_sec=100,
            )
            saved = _load_index(index)
            text = saved["https://shop.example/policy"]["text"]
            self.assertTrue(rows)
            self.assertLessEqual(len(text), 12_000)
            self.assertNotIn("TAIL-MARKER", text)
            self.assertNotIn("TAIL-MARKER", index.read_text(encoding="utf-8"))

    def test_a_failed_index_save_leaves_the_previous_file(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from tools.web_research import _load_index, _save_index

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            index = folder / "index.jsonl"
            index.write_text(
                '{"url":"https://old.example","text":"OLD-KEEP","fetched_at":1}\n',
                encoding="utf-8",
            )
            rows = {
                "https://new.example": {
                    "url": "https://new.example",
                    "text": "SECRET-TAIL",
                    "fetched_at": 2,
                }
            }
            real_replace = Path.replace
            raised = {"n": 0}

            def boom(self, target):
                if self.suffix == ".tmp" and raised["n"] == 0:
                    raised["n"] += 1
                    raise OSError("disk")
                return real_replace(self, target)

            with patch.object(Path, "replace", boom):
                with self.assertRaises(OSError):
                    _save_index(index, rows)
                self.assertIn("OLD-KEEP", index.read_text(encoding="utf-8"))
                self.assertNotIn("SECRET-TAIL", index.read_text(encoding="utf-8"))
                self.assertEqual(list(folder.glob("*.tmp")), [])
                _save_index(index, rows)
            loaded = _load_index(index)
        self.assertEqual(loaded["https://new.example"]["text"], "SECRET-TAIL")
        self.assertNotIn("https://old.example", loaded)

    def test_index_load_stops_after_the_kept_rows(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from tools.web_research import _load_index

        seen = {"n": 0}
        real_open = Path.open

        class _Stop:
            def __init__(self, raw):
                self.raw = raw

            def readline(self, limit=-1):
                data = self.raw.readline(limit)
                seen["n"] = max(seen["n"], self.raw.tell())
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name == "index.jsonl":
                return _Stop(raw)
            return raw

        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.jsonl"
            index.write_text(
                '{"url":"https://keep.example","text":"KEEP","fetched_at":2}\n'
                + '{"url":"https://tail.example","text":"SECRET-TAIL","fetched_at":1}\n',
                encoding="utf-8",
            )
            with patch("tools.web_research._INDEX_LIMIT", 1), patch.object(Path, "open", wrapped):
                loaded = _load_index(index)
        self.assertEqual(loaded["https://keep.example"]["text"], "KEEP")
        self.assertNotIn("https://tail.example", loaded)
        self.assertNotIn("SECRET-TAIL", str(loaded))
        self.assertLess(seen["n"], 120)

    def test_the_page_cache_drops_the_oldest_body(self):
        from tools.web_research import _PAGE_CACHE_MAX, research

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            number = url.rsplit("/", 1)[-1]
            return (
                "<html><head><title>Refunds</title></head><body>"
                f"<p>The launch date was {number}.</p></body></html>"
            )

        cache: dict = {}
        last = _PAGE_CACHE_MAX + 3
        for i in range(last + 1):
            research(
                "launch date",
                [f"https://shop.example/p{i}"],
                fetch=fetch,
                cache=cache,
                max_age_sec=1_000,
                now=1_000 + i,
            )
        self.assertLessEqual(len(cache), _PAGE_CACHE_MAX)
        self.assertNotIn("https://shop.example/p0", cache)
        self.assertIn(f"https://shop.example/p{last}", cache)

    def test_an_error_document_is_not_cached_and_a_titled_page_is(self):
        from tools.web_research import research

        pages = {
            "https://shop.example/err": '{"error": {"message": "missing"}}',
            "https://shop.example/note": '{"message": "missing"}',
            "https://shop.example/fares": '{"error": "stale", "title": "Fares", "results": [{"name": "PB-1003"}]}',
        }

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            return pages.get(url, "")

        cache: dict = {}
        rows = research(
            "PB-1003",
            list(pages),
            fetch=fetch,
            cache=cache,
            max_age_sec=100,
            now=50,
        )
        self.assertNotIn("https://shop.example/err", cache)
        self.assertNotIn("https://shop.example/note", cache)
        self.assertIn("https://shop.example/fares", cache)
        self.assertTrue(any("PB-1003" in str(row) or "Fares" in str(row) for row in rows))

    def test_a_linked_pdf_is_cited_as_text(self):
        try:
            import pymupdf
        except Exception:
            self.skipTest("PyMuPDF is not installed")
        document = pymupdf.open()
        try:
            document.new_page().insert_text(
                (72, 72),
                "The fare for flight PB-1003 is 240 dollars on the published tariff.",
            )
            data = document.tobytes()
        finally:
            document.close()
        from tools.web_research import html_from_download, research

        pdf_url = "https://example.com/tariff.pdf"
        article = html_from_download(data, "application/pdf", pdf_url)
        self.assertIn("PB-1003", article)
        self.assertNotIn("%PDF", article)

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url == pdf_url:
                return article
            if url.rstrip("/") == "https://example.com":
                return (
                    "<html><head><title>Fares</title></head><body>"
                    '<p>The schedule is listed in the tariff.</p>'
                    f'<a href="{pdf_url}">tariff</a></body></html>'
                )
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://example.com/"], fetch=fetch)
        cited = [hit for hit in hits if hit.get("url") == pdf_url and "PB-1003" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_linked_word_file_is_cited_and_a_zip_is_not(self):
        import io
        import zipfile

        from tools.web_research import html_from_download, research

        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>The cabin on flight PB-1003 is Business.</w:t></w:r></w:p>"
            "</w:body></w:document>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("word/document.xml", xml)
        docx_url = "https://example.com/cabin.docx"
        article = html_from_download(buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", docx_url)
        self.assertIn("Business", article)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("readme.txt", "The cabin on flight PB-1003 is Business.")
        self.assertEqual(
            html_from_download(packed.getvalue(), "application/zip", "https://example.com/notes.zip"),
            "",
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url == docx_url:
                return article
            if url.rstrip("/") == "https://example.com":
                return (
                    "<html><head><title>Cabins</title></head><body>"
                    "<p>The cabin list is attached.</p>"
                    f'<a href="{docx_url}">cabin</a></body></html>'
                )
            raise OSError(url)

        hits = research("PB-1003 cabin", ["https://example.com/"], fetch=fetch)
        cited = [hit for hit in hits if hit.get("url") == docx_url and "Business" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_linked_spreadsheet_is_cited(self):
        import io

        import openpyxl

        from tools.web_research import html_from_download, research

        book = openpyxl.Workbook()
        try:
            sheet = book.active
            sheet.title = "Fares"
            sheet["A1"] = "Flight"
            sheet["B1"] = "Fare"
            sheet["A2"] = "PB-1003"
            sheet["B2"] = 240
            buf = io.BytesIO()
            book.save(buf)
        finally:
            book.close()
        sheet_url = "https://example.com/fares.xlsx"
        article = html_from_download(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            sheet_url,
        )
        self.assertIn("PB-1003", article)
        self.assertIn("240", article)

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url == sheet_url:
                return article
            if url.rstrip("/") == "https://example.com":
                return (
                    "<html><head><title>Fares</title></head><body>"
                    "<p>The fare table is attached.</p>"
                    f'<a href="{sheet_url}">fares</a></body></html>'
                )
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://example.com/"], fetch=fetch)
        cited = [hit for hit in hits if hit.get("url") == sheet_url and "PB-1003" in hit.get("text", "") and "240" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_linked_slide_deck_is_cited_in_slide_order(self):
        import io
        import zipfile

        from tools.web_research import html_from_download, research

        def slide(text: str) -> str:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>"
                + text
                + "</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("ppt/slides/slide2.xml", slide("The fare for flight PB-1003 is 240 dollars."))
            archive.writestr("ppt/slides/slide1.xml", slide("Morning schedule from SFO."))
        deck_url = "https://example.com/fares.pptx"
        article = html_from_download(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            deck_url,
        )
        self.assertLess(article.find("Morning schedule"), article.find("PB-1003"))

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url == deck_url:
                return article
            if url.rstrip("/") == "https://example.com":
                return (
                    "<html><head><title>Fares</title></head><body>"
                    "<p>The fare deck is attached.</p>"
                    f'<a href="{deck_url}">deck</a></body></html>'
                )
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://example.com/"], fetch=fetch)
        cited = [hit for hit in hits if hit.get("url") == deck_url and "PB-1003" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_download_stops_at_the_byte_cap(self):
        import socket

        from tools import web_research

        seen = {"chunks": 0}

        class Response:
            status_code = 200
            headers = {"content-type": "text/html; charset=utf-8"}
            encoding = "utf-8"

            def iter_bytes(self):
                seen["chunks"] += 1
                yield b"A" * 80
                seen["chunks"] += 1
                yield b"SECRET-TAIL"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Client:
            def __init__(self, *args, **kwargs):
                pass

            def stream(self, method, url, **kwargs):
                return Response()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def public_dns(host, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

        with (
            patch.object(web_research, "_MAX_BYTES", 40),
            patch("tools.web_research.socket.getaddrinfo", public_dns),
            patch("httpx.Client", Client),
        ):
            body, _headers = web_research._http_document("https://example.com/page")
        self.assertEqual(seen["chunks"], 1)
        self.assertNotIn("SECRET-TAIL", body)
        self.assertIn("A", body)

    def test_a_code_block_outside_the_article_is_cited(self):
        from tools.web_research import extract_text, research

        page = (
            "<html><body><article><p>The install guide explains the client and the "
            "default configuration for new users.</p></article>"
            "<pre>pip install fare-client --flight PB-1003</pre></body></html>"
        )
        text = extract_text(page)
        self.assertIn("install guide", text)
        self.assertIn("PB-1003", text)

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://docs.example":
                return page
            raise OSError(url)

        hits = research("PB-1003 install", ["https://docs.example/"], fetch=fetch)
        cited = [hit for hit in hits if "PB-1003" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_confirmation_inside_a_form_is_cited_without_the_button(self):
        from tools.web_research import extract_text, research

        page = (
            "<html><body><form>"
            "<p>Confirmation PB-1001 for Ada Lovelace in Economy.</p>"
            "<label>Email <input value='ada@example.com'></label>"
            "<button>Search flights</button>"
            "</form></body></html>"
        )
        text = extract_text(page)
        self.assertIn("PB-1001", text)
        self.assertIn("Ada Lovelace", text)
        self.assertNotIn("Search flights", text)

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://book.example":
                return page
            raise OSError(url)

        hits = research("PB-1001 confirmation", ["https://book.example/"], fetch=fetch)
        cited = [hit for hit in hits if "PB-1001" in hit.get("text", "") and "Search flights" not in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_pull_quote_outside_the_article_is_cited(self):
        from tools.web_research import extract_text, research

        page = (
            "<html><body><article><p>The trip report describes the cabin and the meal "
            "service on a long flight.</p></article>"
            "<blockquote>The fare for flight PB-1003 was 240 dollars.</blockquote>"
            "</body></html>"
        )
        text = extract_text(page)
        self.assertIn("trip report", text)
        self.assertIn("PB-1003", text)

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://notes.example":
                return page
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://notes.example/"], fetch=fetch)
        cited = [hit for hit in hits if "PB-1003" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_figure_caption_and_a_long_image_description_are_cited(self):
        from tools.web_research import extract_text, research

        page = (
            "<html><body><article><p>The trip report describes the cabin and the meal "
            "service on a long flight.</p></article>"
            "<figure><img alt='logo'>"
            "<figcaption>The fare for flight PB-1003 was 240 dollars.</figcaption></figure>"
            "<img alt='The return fare on flight PB-1004 is 260 dollars from JFK.'>"
            "</body></html>"
        )
        text = extract_text(page)
        self.assertIn("trip report", text)
        self.assertIn("PB-1003", text)
        self.assertIn("PB-1004", text)
        self.assertNotIn("logo", text.lower())

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://notes.example":
                return page
            raise OSError(url)

        hits = research("PB-1004 return fare", ["https://notes.example/"], fetch=fetch)
        cited = [hit for hit in hits if "PB-1004" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_chart_text_outside_the_article_is_cited(self):
        from tools.web_research import extract_text, research

        page = (
            "<html><body><article><p>The trip report describes the cabin and the meal "
            "service on a long flight.</p></article>"
            "<svg><title>Chart</title><text>PB-1003 fare 240 dollars</text></svg>"
            "</body></html>"
        )
        text = extract_text(page)
        self.assertIn("trip report", text)
        self.assertIn("PB-1003", text)

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://notes.example":
                return page
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://notes.example/"], fetch=fetch)
        cited = [hit for hit in hits if "PB-1003" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_sidebar_does_not_replace_the_passage(self):
        from tools.web_research import extract_text, research

        page = (
            "<html><body>"
            "<aside><p>The PB-1003 fare is listed in the archive index of old newsletters.</p></aside>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        text = extract_text(page)
        self.assertIn("240 dollars", text)
        self.assertNotIn("newsletters", text)
        marked = extract_text(
            "<html><body>"
            "<div role='complementary'><p>The PB-1003 fare is listed in the archive index of old newsletters.</p></div>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        self.assertIn("240 dollars", marked)
        self.assertNotIn("newsletters", marked)
        menu = extract_text(
            "<html><body>"
            "<div role='navigation'><a href='/archive'>PB-1003 archive newsletters</a></div>"
            "<div role='contentinfo'><p>Weekly archive newsletters</p></div>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        self.assertIn("240 dollars", menu)
        self.assertNotIn("newsletters", menu)
        region = extract_text(
            "<html><body>"
            "<div role='main'><p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p></div>"
            "<p>Related archives mention PB-1003 in old newsletters and weekly posts about other routes.</p>"
            "</body></html>"
        )
        self.assertIn("240 dollars", region)
        self.assertNotIn("newsletters", region)
        tagged = extract_text(
            "<html><body><main><p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p></main>"
            "<p>Related archives mention PB-1003 in old newsletters and weekly posts about other routes.</p></body></html>"
        )
        self.assertIn("240 dollars", tagged)
        self.assertNotIn("newsletters", tagged)
        story = extract_text(
            "<html><body><div role='article'><p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p></div>"
            "<p>Related archives mention PB-1003 in old newsletters and weekly posts about other routes.</p></body></html>"
        )
        self.assertIn("240 dollars", story)
        self.assertNotIn("newsletters", story)
        visible = extract_text(
            "<html><body>"
            "<p hidden>The PB-1003 fare is listed in the archive index of old newsletters.</p>"
            "<div aria-hidden='true'><p>Weekly archive newsletters</p></div>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        self.assertIn("240 dollars", visible)
        self.assertNotIn("newsletters", visible)
        self.assertNotIn("PB-1003", extract_text("<html><body><p hidden>The fare for flight PB-1003 is 240 dollars.</p></body></html>"))
        collapsed = extract_text(
            "<html><body>"
            "<p hidden='until-found'>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "<p hidden>The PB-1003 fare is listed in the archive index of old newsletters.</p>"
            "</body></html>"
        )
        self.assertIn("240 dollars", collapsed)
        self.assertNotIn("newsletters", collapsed)
        unused = extract_text(
            "<html><body>"
            "<template><p>The PB-1003 fare is listed in the archive index of old newsletters.</p></template>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        self.assertIn("240 dollars", unused)
        self.assertNotIn("newsletters", unused)
        self.assertNotIn(
            "PB-1003",
            extract_text("<html><body><template><p>The fare for flight PB-1003 is 240 dollars.</p></template></body></html>"),
        )
        framed = extract_text(
            "<html><body>"
            "<p>See the booking frame for the departure details on this trip.</p>"
            "<iframe srcdoc=\"&lt;p&gt;Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.&lt;/p&gt;\"></iframe>"
            "<iframe hidden srcdoc=\"&lt;p&gt;The PB-1003 fare is listed in the archive index of old newsletters.&lt;/p&gt;\"></iframe>"
            "<template><iframe srcdoc=\"&lt;p&gt;The PB-1003 fare is listed in the archive index of old newsletters.&lt;/p&gt;\"></iframe></template>"
            "</body></html>"
        )
        self.assertIn("240 dollars", framed)
        self.assertNotIn("newsletters", framed)
        self.assertNotIn(
            "PB-1003",
            extract_text(
                "<html><body><iframe srcdoc=\"&lt;script&gt;The fare for flight PB-1003 is 240 dollars.&lt;/script&gt;\"></iframe></body></html>"
            ),
        )
        only = extract_text(
            "<html><body><aside><p>The fare for flight PB-1003 is 240 dollars in the weekly note.</p></aside></body></html>"
        )
        self.assertIn("PB-1003", only)

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://notes.example":
                return page
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://notes.example/"], fetch=fetch)
        cited = [hit for hit in hits if "240" in hit.get("text", "") and "newsletters" not in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_same_site_frame_is_read_and_another_site_is_not(self):
        from tools.web_research import research

        fare = (
            "<html><head><title>Fare</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        seed = (
            "<html><head><title>Flights</title></head><body>"
            "<p>The schedule is listed in the frame.</p>"
            '<iframe src="/fare"></iframe>'
            '<iframe src="https://ads.example/banner"></iframe>'
            '<iframe hidden src="/archive"></iframe>'
            + "".join(f'<a href="/link-{i}">Link {i}</a>' for i in range(8))
            + "</body></html>"
        )
        seen: list[str] = []

        def fetch(url: str) -> str:
            seen.append(url)
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/").endswith("/fare"):
                return fare
            if url.rstrip("/") == "https://book.example":
                return seed
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://book.example/"], fetch=fetch)
        cited = [hit for hit in hits if "240 dollars" in hit.get("text", "")]
        self.assertTrue(cited)
        self.assertTrue(any(url.rstrip("/").endswith("/fare") for url in seen))
        self.assertFalse(any("ads.example" in url for url in seen))
        self.assertFalse(any(url.rstrip("/").endswith("/archive") for url in seen))

    def test_a_same_site_embed_is_read(self):
        from tools.web_research import research

        fare = (
            "<html><head><title>Fare</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        seed = (
            "<html><head><title>Flights</title></head><body>"
            "<p>The schedule is listed in the embed.</p>"
            '<embed src="/fare.pdf">'
            '<object data="https://ads.example/ad.pdf"></object>'
            '<embed hidden src="/archive.pdf">'
            "</body></html>"
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/").endswith("/fare.pdf"):
                return fare
            if "ads.example" in url or url.rstrip("/").endswith("/archive.pdf"):
                raise AssertionError(url)
            if url.rstrip("/") == "https://book.example":
                return seed
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://book.example/"], fetch=fetch)
        cited = [hit for hit in hits if hit.get("url", "").endswith("/fare.pdf") and "240 dollars" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_nofollow_meta_tag_does_not_follow_an_embed(self):
        from tools.web_research import research

        seed = (
            "<html><head><meta name='robots' content='nofollow'><title>Flights</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            '<embed src="/secret"></body></html>'
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/").endswith("/secret"):
                raise AssertionError(url)
            if url.rstrip("/") == "https://book.example":
                return seed
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://book.example/"], fetch=fetch)
        cited = [hit for hit in hits if "240 dollars" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_robots_none_is_not_cited_and_another_bot_is_ignored(self):
        from tools.web_research import meta_robots, research

        self.assertEqual(meta_robots("<meta name='robots' content='none'>"), (True, True))
        self.assertEqual(meta_robots("<meta name='googlebot' content='none'>"), (False, False))
        blocked = (
            "<html><head><meta name='robots' content='none'><title>Flights</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            '<embed src="/secret"></body></html>'
        )

        def fetch_blocked(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/").endswith("/secret"):
                raise AssertionError(url)
            if url.rstrip("/") == "https://book.example":
                return blocked
            raise OSError(url)

        hidden = research("PB-1003 fare", ["https://book.example/"], fetch=fetch_blocked)
        self.assertFalse(any("240 dollars" in hit.get("text", "") for hit in hidden))
        visible = (
            "<html><head><meta name='googlebot' content='none'><title>Flights</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )

        def fetch_visible(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://flights.example":
                return visible
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://flights.example/"], fetch=fetch_visible)
        self.assertTrue(any("240 dollars" in hit.get("text", "") for hit in hits))

    def test_a_page_unavailable_after_a_past_date_is_not_cited(self):
        from tools.web_research import research

        def page(when: str) -> str:
            return (
                "<html><head><meta name='robots' content='unavailable_after: "
                + when
                + "'><title>Flights</title></head><body>"
                "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
                "</body></html>"
            )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://old.example":
                return page("2020-01-01")
            if url.rstrip("/") == "https://later.example":
                return page("2027-06-01")
            raise OSError(url)

        expired = research("PB-1003 fare", ["https://old.example/"], fetch=fetch)
        self.assertFalse(any("240 dollars" in hit.get("text", "") for hit in expired))
        current = research("PB-1003 fare", ["https://later.example/"], fetch=fetch)
        self.assertTrue(any("240 dollars" in hit.get("text", "") for hit in current))

    def test_an_expired_page_is_forgotten_after_it_is_saved(self):
        from pathlib import Path

        from tools.web_research import research

        index = Path(self._index_dir.name) / "expire.jsonl"
        live = (
            "<html><head><title>Flights</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        expired = live.replace(
            "<head>",
            "<head><meta name='robots' content='unavailable_after: 2020-01-01'>",
            1,
        )
        state = {"body": live}

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://old.example":
                return state["body"]
            raise OSError(url)

        first = research(
            "PB-1003 fare",
            ["https://old.example/"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=1_000,
        )
        self.assertTrue(any("240 dollars" in hit.get("text", "") for hit in first))
        state["body"] = expired
        second = research(
            "PB-1003 fare",
            ["https://old.example/"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=2_000,
        )
        self.assertFalse(any("240 dollars" in hit.get("text", "") for hit in second))

    def test_an_expired_canonical_copy_is_forgotten(self):
        from pathlib import Path

        from tools.web_research import research

        index = Path(self._index_dir.name) / "canonical-expire.jsonl"
        live = (
            "<html><head><link rel='canonical' href='https://old.example/fares'><title>Flights</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        expired = live.replace(
            "<head>",
            "<head><meta name='robots' content='unavailable_after: 2020-01-01'>",
            1,
        )
        state = {"body": live}

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://old.example":
                return state["body"]
            raise OSError(url)

        first = research(
            "PB-1003 fare",
            ["https://old.example/"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=1_000,
        )
        self.assertTrue(any(hit.get("url") == "https://old.example/fares" and "240 dollars" in hit.get("text", "") for hit in first))
        state["body"] = expired
        second = research(
            "PB-1003 fare",
            ["https://old.example/"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=2_000,
        )
        self.assertFalse(any("240 dollars" in hit.get("text", "") for hit in second))

    def test_a_noindex_page_does_not_forget_another_sites_saved_page(self):
        from pathlib import Path

        from tools.web_research import research

        index = Path(self._index_dir.name) / "other-site.jsonl"
        good = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        spam = (
            "<html><head><meta name='robots' content='noindex'>"
            "<link rel='canonical' href='https://good.example/fares'>"
            "<title>Flights</title></head><body><p>Nothing here.</p></body></html>"
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://good.example/fares":
                return good
            if url.rstrip("/") == "https://evil.example":
                return spam
            raise OSError(url)

        first = research(
            "PB-1003 fare",
            ["https://good.example/fares"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=1_000,
        )
        self.assertTrue(any(hit.get("url") == "https://good.example/fares" for hit in first))
        second = research(
            "PB-1003 fare",
            ["https://evil.example/"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=2_000,
        )
        self.assertTrue(any(hit.get("url") == "https://good.example/fares" and "240 dollars" in hit.get("text", "") for hit in second))

    def test_an_expired_www_page_forgets_the_saved_canonical_copy(self):
        from pathlib import Path

        from tools.web_research import research

        index = Path(self._index_dir.name) / "www-expire.jsonl"
        good = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        expired = (
            "<html><head><meta name='robots' content='unavailable_after: 2020-01-01'>"
            "<link rel='canonical' href='https://old.example/fares'>"
            "<title>Flights</title></head><body><p>Nothing here.</p></body></html>"
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://old.example/fares":
                return good
            if url.rstrip("/") == "https://www.old.example":
                return expired
            raise OSError(url)

        first = research(
            "PB-1003 fare",
            ["https://old.example/fares"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=1_000,
        )
        self.assertTrue(any(hit.get("url") == "https://old.example/fares" for hit in first))
        second = research(
            "PB-1003 fare",
            ["https://www.old.example/"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=2_000,
        )
        self.assertFalse(any("240 dollars" in hit.get("text", "") for hit in second))

    def test_a_www_frame_on_the_same_site_is_read(self):
        from tools.web_research import research

        fare = (
            "<html><head><title>Fare</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        seed = (
            "<html><head><title>Flights</title></head><body>"
            "<p>The schedule is listed in the frame.</p>"
            '<iframe src="https://www.book.example/fare"></iframe>'
            '<iframe src="https://www.ads.example/banner"></iframe>'
            "</body></html>"
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/").endswith("/fare"):
                return fare
            if "ads.example" in url:
                raise AssertionError(url)
            if url.rstrip("/") == "https://book.example":
                return seed
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://book.example/"], fetch=fetch)
        cited = [hit for hit in hits if "www.book.example" in hit.get("url", "") and "240 dollars" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_frame_on_the_default_port_is_the_same_site(self):
        from tools.web_research import research

        fare = (
            "<html><head><title>Fare</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        seed = (
            "<html><head><title>Flights</title></head><body>"
            "<p>The schedule is listed in the frame.</p>"
            '<iframe src="https://www.book.example:443/fare"></iframe>'
            '<iframe src="https://book.example:8443/secret"></iframe>'
            "</body></html>"
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/").endswith("/fare"):
                return fare
            if ":8443" in url:
                raise AssertionError(url)
            if url.rstrip("/") == "https://book.example":
                return seed
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://book.example/"], fetch=fetch)
        cited = [hit for hit in hits if hit.get("url", "").rstrip("/").endswith("/fare") and "240 dollars" in hit.get("text", "")]
        self.assertTrue(cited)

    def test_a_frame_with_a_password_in_the_address_is_fetched_without_it(self):
        from tools.web_research import research

        fare = (
            "<html><head><title>Fare</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )
        seed = (
            "<html><head><title>Flights</title></head><body>"
            "<p>The schedule is listed in the frame.</p>"
            '<iframe src="https://user:secret@book.example/fare"></iframe>'
            "</body></html>"
        )
        seen: list[str] = []

        def fetch(url: str) -> str:
            seen.append(url)
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://book.example/fare":
                return fare
            if url.rstrip("/") == "https://book.example":
                return seed
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://book.example/"], fetch=fetch)
        cited = [hit for hit in hits if hit.get("url") == "https://book.example/fare" and "240 dollars" in hit.get("text", "")]
        self.assertTrue(cited)
        self.assertFalse(any("secret" in url for url in seen))

    def test_a_redirect_drops_a_password_in_the_address(self):
        from tools.web_research import _follow_public

        seen: list[str] = []

        def get(url: str):
            seen.append(url)
            if url == "https://book.example/start":
                return 302, {"Location": "https://user:secret@book.example/fare"}, ""
            if url == "https://book.example/fare":
                return 200, {}, "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            raise OSError(url)

        body, _headers = _follow_public("https://book.example/start", get)
        self.assertIn("240 dollars", body)
        self.assertFalse(any("secret" in url for url in seen))

    def test_a_cited_passage_hides_a_password_in_an_address(self):
        from tools.web_research import research

        page = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars. See https://user:secret@book.example/fare.</p>"
            "</body></html>"
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://book.example":
                return page
            raise OSError(url)

        hits = research("PB-1003 fare", ["https://book.example/"], fetch=fetch)
        self.assertTrue(hits)
        blob = " ".join(hit.get("text", "") + hit.get("title", "") + hit.get("url", "") for hit in hits)
        self.assertNotIn("secret", blob)
        self.assertIn("https://book.example/fare", blob)
        self.assertIn("240 dollars", blob)

    def test_a_saved_passage_forgets_a_password_in_an_address(self):
        from pathlib import Path

        from tools.web_research import _load_index, _save_index, research

        index = Path(self._index_dir.name) / "saved-secret.jsonl"
        _save_index(
            index,
            {
                "https://user:secret@book.example/page": {
                    "url": "https://user:secret@book.example/page",
                    "title": "Fares",
                    "text": "Book the PB-1003 fare of 240 dollars. See https://user:secret@book.example/fare.",
                    "published": "",
                    "fetched_at": 1_000,
                }
            },
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            raise OSError(url)

        hits = research(
            "PB-1003 fare",
            ["https://book.example/page"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=2_000,
        )
        blob = " ".join(hit.get("text", "") + hit.get("url", "") for hit in hits)
        self.assertNotIn("secret", blob)
        self.assertIn("240 dollars", blob)
        self.assertIn("https://book.example/fare", blob)
        stored = _load_index(index)
        self.assertNotIn("https://user:secret@book.example/page", stored)
        saved = stored["https://book.example/page"]["text"]
        self.assertNotIn("secret", saved)
        self.assertIn("240 dollars", saved)

    def test_a_fresh_page_replaces_a_saved_address_with_a_password(self):
        from pathlib import Path

        from tools.web_research import _load_index, _save_index, research

        index = Path(self._index_dir.name) / "fresh-secret.jsonl"
        _save_index(
            index,
            {
                "https://user:secret@book.example/page": {
                    "url": "https://user:secret@book.example/page",
                    "title": "Fares",
                    "text": "The old PB-1003 fare was 100 dollars. See https://user:secret@book.example/fare.",
                    "published": "",
                    "fetched_at": 1_000,
                }
            },
        )
        page = (
            "<html><head><title>Fares</title></head><body>"
            "<p>Book the PB-1003 fare of 240 dollars on the afternoon departure from SFO.</p>"
            "</body></html>"
        )

        def fetch(url: str) -> str:
            if url.endswith("/robots.txt"):
                return ""
            if url.rstrip("/") == "https://book.example/page":
                return page
            raise OSError(url)

        hits = research(
            "PB-1003 fare",
            ["https://book.example/page"],
            fetch=fetch,
            index_path=index,
            max_age_sec=10_000,
            now=2_000,
        )
        blob = " ".join(hit.get("text", "") for hit in hits)
        self.assertIn("240 dollars", blob)
        self.assertNotIn("100 dollars", blob)
        self.assertNotIn("secret", blob)
        stored = _load_index(index)
        self.assertNotIn("https://user:secret@book.example/page", stored)
        self.assertIn("240 dollars", stored["https://book.example/page"]["text"])
        self.assertNotIn("secret", stored["https://book.example/page"]["text"])


class OfficeDownloadTests(unittest.TestCase):
    def test_a_large_office_part_is_not_parsed(self):
        import io
        import zipfile

        from tools.web_research import _docx_text

        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        xml = (
            '<?xml version="1.0"?>'
            f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>KEEP</w:t></w:r></w:p>'
            f"<w:p><w:r><w:t>{'A' * 80}SECRET-TAIL</w:t></w:r></w:p></w:body></w:document>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("word/document.xml", xml)
        data = buf.getvalue()
        reads = {"n": 0}
        real_read = zipfile.ZipFile.read

        def wrapped(self, name, pwd=None):
            reads["n"] += 1
            return real_read(self, name, pwd)

        self.assertIn("KEEP", _docx_text(data))
        with patch("tools.web_research._OFFICE_PART_MAX", 40), patch.object(zipfile.ZipFile, "read", wrapped):
            text = _docx_text(data)
        self.assertEqual(text, "")
        self.assertEqual(reads["n"], 0)
        self.assertNotIn("SECRET-TAIL", text)

    def test_a_large_spreadsheet_part_is_not_opened(self):
        import io

        import openpyxl

        from tools.web_research import _xlsx_text

        book = openpyxl.Workbook()
        book.active["A1"] = "KEEP"
        buf = io.BytesIO()
        book.save(buf)
        data = buf.getvalue()
        self.assertIn("KEEP", _xlsx_text(data))
        calls = {"n": 0}
        real = openpyxl.load_workbook

        def wrapped(*args, **kwargs):
            calls["n"] += 1
            return real(*args, **kwargs)

        with (
            patch("tools.web_research._OFFICE_PART_MAX", 40),
            patch("openpyxl.load_workbook", wrapped),
        ):
            text = _xlsx_text(data)
        self.assertEqual(text, "")
        self.assertEqual(calls["n"], 0)
        self.assertNotIn("SECRET-TAIL", text)

    def test_a_large_workbook_member_is_not_opened_for_text(self):
        import tempfile
        from pathlib import Path

        import openpyxl

        from tools.office_check import _extract_text

        calls = {"n": 0}
        real = openpyxl.load_workbook

        def wrapped(*args, **kwargs):
            calls["n"] += 1
            return real(*args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sheet.xlsx"
            book = openpyxl.Workbook()
            book.active["A1"] = "KEEP"
            book.save(path)
            book.close()
            text, _slides = _extract_text(path, "xlsx")
            self.assertIn("KEEP", text)
            with (
                patch("tools.office_check._ZIP_MEMBER_MAX", 40),
                patch("openpyxl.load_workbook", wrapped),
            ):
                with self.assertRaises(ValueError):
                    _extract_text(path, "xlsx")
        self.assertEqual(calls["n"], 0)


class ResearchPdfTests(unittest.TestCase):
    def test_pdf_text_stops_before_later_pages(self):
        from tools.web_research import _pdf_text

        class Page:
            def __init__(self, text: str) -> None:
                self.text = text
                self.reads = 0

            def get_text(self) -> str:
                self.reads += 1
                return self.text

        class Document:
            def __init__(self) -> None:
                self.pages = [Page("KEEP"), Page("MIDDLE"), Page("SECRET-TAIL")]

            def __iter__(self):
                return iter(self.pages)

            def close(self) -> None:
                return None

        document = Document()
        with patch("pymupdf.open", return_value=document), patch("tools.web_research._PDF_PAGE_MAX", 1):
            text = _pdf_text(b"%PDF")
        self.assertIn("KEEP", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertEqual(document.pages[0].reads, 1)
        self.assertEqual(document.pages[2].reads, 0)


if __name__ == "__main__":
    unittest.main()
