"""Fetch a few pages, extract the article text, and rank passages.

This is the small version of the Exa / context.dev pipeline: discover, extract,
skip what robots.txt disallows, rank with BM25, and return the URL with the passage.
It does not keep a web-scale index.
"""
from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
import urllib.request
from collections import Counter
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable, Optional
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlparse, urlunsplit

_TOKEN = re.compile(r"[a-z0-9]{2,}", re.I)
_SKIP_TAGS = {"script", "style", "noscript", "template", "nav", "footer", "button", "select", "textarea"}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_UA = "PrometheusResearchBot"
_MAX_BYTES = 1_000_000


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._article = 0
        self._main = 0
        self._table = 0
        self._pre = 0
        self._quote = 0
        self._svg = 0
        self._aside = 0
        self.parts: list[str] = []
        self.article_parts: list[str] = []
        self.main_parts: list[str] = []
        self.outside_table: list[str] = []
        self.outside_pre: list[str] = []
        self.outside_quote: list[str] = []
        self.outside_svg: list[str] = []
        self.aside_parts: list[str] = []
        self.alts: list[str] = []
        self._sidebar_marks: list[bool] = []
        self._chrome_marks: list[bool] = []
        self._main_marks: list[bool] = []
        self._article_marks: list[bool] = []
        self._hidden_marks: list[bool] = []
        self.srcdocs: list[str] = []
        self._headers: list[str] = []
        self._row: list[tuple[bool, str, int, int]] = []
        self._cell: list[str] | None = None
        self._cell_header = False
        self._cell_span = 1
        self._cell_down = 1
        self._carry: list[tuple[int, str, bool, int, int]] = []
        self._struct: list[str] = []

    def handle_starttag(self, tag, attrs):
        name = tag.lower()
        opens_article = name == "article" or _aria_role(attrs) == "article"
        if opens_article:
            self._article += 1
        opens_main = name == "main" or _aria_role(attrs) == "main"
        if opens_main:
            self._main += 1
        role = _aria_role(attrs)
        struct = ""
        if name == "table" or role in {"table", "grid"}:
            self._table += 1
            self._headers = []
            self._row = []
            self._cell = None
            self._carry = []
            struct = "table"
        elif (
            name in {"td", "th"} or role in {"cell", "gridcell", "columnheader", "rowheader"}
        ) and self._table and self._skip == 0:
            span = 1
            down = 1
            for key, value in attrs:
                attr = str(key).lower()
                if attr not in {"colspan", "rowspan", "aria-colspan", "aria-rowspan"}:
                    continue
                try:
                    count = max(1, min(12, int(str(value).strip())))
                except (TypeError, ValueError):
                    count = 1
                if "col" in attr:
                    span = min(8, count)
                else:
                    down = count
            self._cell = []
            self._cell_header = name == "th" or role in {"columnheader", "rowheader"}
            self._cell_span = span
            self._cell_down = down
            struct = "cell"
        elif name == "tr" or role == "row":
            struct = "row"
        elif name == "pre":
            self._pre += 1
        elif name == "blockquote":
            self._quote += 1
        elif name == "figcaption":
            self._quote += 1
        elif name == "svg":
            self._svg += 1
        elif name == "iframe" and self._skip == 0 and not _is_hidden(attrs):
            for key, value in attrs:
                if str(key).lower() == "srcdoc" and value:
                    text = str(value).strip()
                    if len(text) >= 40:
                        self.srcdocs.append(text[:20000])
                    break
        opens_sidebar = (name == "aside" or _aria_role(attrs) == "complementary") and self._article == 0 and self._main == 0
        if opens_sidebar:
            self._aside += 1
        opens_chrome = name not in _SKIP_TAGS and _aria_role(attrs) in {"navigation", "contentinfo"}
        if opens_chrome:
            self._skip += 1
        opens_hidden = name not in _VOID_TAGS and _is_hidden(attrs)
        if opens_hidden:
            self._skip += 1
        if name not in _VOID_TAGS:
            self._struct.append(struct)
            self._sidebar_marks.append(opens_sidebar)
            self._chrome_marks.append(opens_chrome)
            self._main_marks.append(opens_main)
            self._article_marks.append(opens_article)
            self._hidden_marks.append(opens_hidden)
        elif name == "img" and self._skip == 0 and not _is_hidden(attrs):
            for key, value in attrs:
                if str(key).lower() == "alt":
                    alt = " ".join(str(value or "").split())
                    if len(alt) >= 40:
                        self.alts.append(alt)
                    break
        if name in _SKIP_TAGS:
            self._skip += 1

    def handle_endtag(self, tag):
        name = tag.lower()
        if name in _SKIP_TAGS and self._skip:
            self._skip -= 1
        struct = self._struct.pop() if name not in _VOID_TAGS and self._struct else ""
        if struct == "cell" and self._cell is not None:
            cell = " ".join(" ".join(self._cell).split())
            self._row.append((self._cell_header, cell, self._cell_span, self._cell_down))
            self._cell = None
        if struct == "row":
            self._flush_row()
        elif struct != "cell" and name in {"p", "div", "br", "h1", "h2", "h3", "li", "pre", "blockquote", "figcaption", "svg", "text"}:
            self._break()
        if struct == "table" and self._table:
            self._table -= 1
        if name == "pre" and self._pre:
            self._pre -= 1
        if name in {"blockquote", "figcaption"} and self._quote:
            self._quote -= 1
        if name == "svg" and self._svg:
            self._svg -= 1
        if name not in _VOID_TAGS and self._sidebar_marks:
            if self._sidebar_marks.pop() and self._aside:
                self._aside -= 1
        if name not in _VOID_TAGS and self._chrome_marks:
            if self._chrome_marks.pop() and self._skip:
                self._skip -= 1
        if name not in _VOID_TAGS and self._main_marks:
            if self._main_marks.pop() and self._main:
                self._main -= 1
        if name not in _VOID_TAGS and self._article_marks:
            if self._article_marks.pop() and self._article:
                self._article -= 1
        if name not in _VOID_TAGS and self._hidden_marks:
            if self._hidden_marks.pop() and self._skip:
                self._skip -= 1

    def _append_piece(self, piece: str) -> None:
        if self._aside and self._article == 0 and self._main == 0:
            self.aside_parts.append(piece)
            return
        self.parts.append(piece)
        if self._article:
            self.article_parts.append(piece)
        elif self._main:
            self.main_parts.append(piece)
        elif self._table:
            self.outside_table.append(piece)
        elif self._pre:
            self.outside_pre.append(piece)
        elif self._quote:
            self.outside_quote.append(piece)
        elif self._svg:
            self.outside_svg.append(piece)

    def _visual_row(self) -> list[tuple[bool, str, int]]:
        """Place this row, repeating a cell that covers the rows below it."""
        placed: list[tuple[bool, str, int]] = []
        carry = list(self._carry)
        fresh: list[tuple[int, str, bool, int, int]] = []
        column = 0
        index = 0
        while index < len(self._row) or any(item[0] == column for item in carry):
            hit = next((item for item in carry if item[0] == column), None)
            if hit is not None:
                carry.remove(hit)
                col, text, is_header, left, span = hit
                width = max(1, span)
                placed.append((is_header, text, width))
                if left > 1:
                    fresh.append((col, text, is_header, left - 1, width))
                column += width
                continue
            if index >= len(self._row):
                break
            is_header, text, span, down = self._row[index]
            index += 1
            width = max(1, span)
            placed.append((is_header, text, width))
            if down > 1:
                fresh.append((column, text, is_header, down - 1, width))
            column += width
        self._carry = fresh + carry
        return placed

    def _flush_row(self) -> None:
        placed = self._visual_row()
        filled = [item for item in placed if item[1]]
        if filled and all(item[0] for item in filled):
            expanded: list[str] = []
            for _header, text, span in placed:
                expanded.extend([text] * max(1, span))
            self._headers = expanded
            line = " ".join(text for text in expanded if text)
        else:
            bits: list[str] = []
            column = 0
            for _header, text, span in placed:
                width = max(1, span)
                labels: list[str] = []
                for offset in range(width):
                    if column + offset < len(self._headers):
                        label = self._headers[column + offset]
                        if label and label not in labels:
                            labels.append(label)
                column += width
                if not text:
                    continue
                bits.append(f"{' '.join(labels)} {text}".strip() if labels else text)
            line = " ".join(bits)
        self._row = []
        if not line:
            self._break()
            return
        self._append_piece(line + " ")
        self._break()

    def _break(self) -> None:
        if self._cell is not None:
            self._cell.append(" ")
            return
        self.parts.append("\n")
        if self._article:
            self.article_parts.append("\n")
        elif self._main:
            self.main_parts.append("\n")
        elif self._table:
            self.outside_table.append("\n")
        elif self._pre:
            self.outside_pre.append("\n")
        elif self._quote:
            self.outside_quote.append("\n")
        elif self._svg:
            self.outside_svg.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        text = (data or "").strip()
        if not text:
            return
        if self._cell is not None:
            self._cell.append(text)
            return
        self._append_piece(text + " ")


def _is_hidden(attrs) -> bool:
    for key, value in attrs:
        name = str(key).lower()
        if name == "hidden":
            return str(value or "").strip().lower() != "until-found"
        if name == "aria-hidden" and str(value or "").strip().lower() == "true":
            return True
    return False


def _aria_role(attrs) -> str:
    for key, value in attrs:
        if str(key).lower() == "role":
            return str(value or "").strip().lower().split()[0] if str(value or "").strip() else ""
    return ""


def _clean_parts(parts: list[str]) -> str:
    raw = "".join(parts)
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    return "\n".join(line for line in lines if line).strip()


_BOILERPLATE = re.compile(
    r"\b(we use cookies|cookie policy|accept all cookies|manage cookies|subscribe to our newsletter|sign up for our newsletter)\b",
    re.I,
)


def _without_boilerplate(text: str) -> str:
    kept = [line for line in (text or "").splitlines() if line.strip() and not _BOILERPLATE.search(line)]
    return "\n".join(kept).strip()


class _MetaDescription(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.og = ""
        self.plain = ""

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "meta":
            return
        attr = {key.lower(): value or "" for key, value in attrs}
        key = (attr.get("property") or attr.get("name") or "").lower()
        content = " ".join(attr.get("content", "").split())
        if not content:
            return
        if key in {"og:description", "twitter:description"} and not self.og:
            self.og = content[:2000]
        elif key == "description" and not self.plain:
            self.plain = content[:2000]


def meta_description(html: str) -> str:
    """The page's description when the body has little article text."""
    parser = _MetaDescription()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return ""
    return parser.og or parser.plain


def extract_text(html: str, _depth: int = 0) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return ""
    article = _clean_parts(parser.article_parts)
    main = _clean_parts(parser.main_parts)
    if len(article) >= 40:
        chosen = article
    elif len(main) >= 40:
        chosen = main
    else:
        visible = _clean_parts(parser.parts)
        extra, _date = structured_article(html)
        if not extra:
            extra = meta_description(html)
        if extra and extra not in visible:
            chosen = extra if len(visible) < 40 else visible + "\n" + extra
        else:
            chosen = visible
    aside = _clean_parts(parser.aside_parts)
    if len(chosen) < 40 and aside:
        chosen = f"{chosen}\n{aside}".strip() if chosen else aside
    table = _clean_parts(parser.outside_table)
    if table and table not in chosen and len(table) > len(chosen):
        chosen = f"{chosen}\n{table}".strip() if chosen else table
    pre = _clean_parts(parser.outside_pre)
    if pre and pre not in chosen:
        chosen = f"{chosen}\n{pre[:2000]}".strip() if chosen else pre[:2000]
    quote = _clean_parts(parser.outside_quote)
    if quote and quote not in chosen:
        chosen = f"{chosen}\n{quote[:2000]}".strip() if chosen else quote[:2000]
    for alt in parser.alts:
        if alt and alt not in chosen:
            chosen = f"{chosen}\n{alt}".strip() if chosen else alt
    chart = _clean_parts(parser.outside_svg)
    if chart and chart not in chosen:
        chosen = f"{chosen}\n{chart[:2000]}".strip() if chosen else chart[:2000]
    if _depth < 2:
        for srcdoc in parser.srcdocs[:4]:
            inner = extract_text(srcdoc, _depth=_depth + 1)
            if inner and inner not in chosen:
                chosen = f"{chosen}\n{inner[:2000]}".strip() if chosen else inner[:2000]
    offer = structured_offer(html)
    if offer and offer not in chosen:
        chosen = f"{chosen}\n{offer}".strip() if chosen else offer
    answers = structured_answers(html)
    if answers and answers not in chosen:
        chosen = f"{chosen}\n{answers}".strip() if chosen else answers
    return _without_boilerplate(chosen)


_ARTICLE_TYPES = {"article", "newsarticle", "blogposting", "report", "scholarlyarticle"}
_OFFER_TYPES = {"offer", "aggregateoffer"}


class _JsonLdBlocks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._capture = False
        self._buf: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "script":
            return
        kind = ""
        for key, value in attrs:
            if key.lower() == "type":
                kind = (value or "").lower()
        self._capture = "ld+json" in kind
        self._buf = []

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._capture:
            self.blocks.append("".join(self._buf))
            self._capture = False
            self._buf = []

    def handle_data(self, data):
        if self._capture and data:
            self._buf.append(data)


def _offer_line(node: dict, fallback_name: str = "") -> str:
    price = node.get("price")
    currency = str(node.get("priceCurrency") or "").strip()
    if price in (None, "") and node.get("lowPrice") not in (None, ""):
        price = node.get("lowPrice")
    spec = node.get("priceSpecification")
    if isinstance(spec, list):
        spec = spec[0] if spec and isinstance(spec[0], dict) else None
    if isinstance(spec, dict):
        if price in (None, ""):
            price = spec.get("price") or spec.get("minPrice")
        if not currency:
            currency = str(spec.get("priceCurrency") or "").strip()
    if not isinstance(price, (str, int, float)) or price == "":
        return ""
    name = str(node.get("name") or fallback_name or "Fare").strip()
    return f"{name} is {price} {currency}".strip()


def _plain_value(value) -> str:
    text = str(value or "")
    if "<" in text:
        text = re.sub(r"<[^>]{0,300}>", " ", text)
    return " ".join(text.split())


def _answer_line(node: dict) -> str:
    kind = node.get("@type") or ""
    kinds = kind if isinstance(kind, list) else [kind]
    names = {str(item).lower() for item in kinds}
    if "question" in names:
        question = _plain_value(node.get("name"))
        answer = node.get("acceptedAnswer")
        if isinstance(answer, list):
            answer = answer[0] if answer else ""
        if isinstance(answer, dict):
            reply = _plain_value(answer.get("text"))
        else:
            reply = _plain_value(answer)
        if question and reply:
            return f"{question} {reply}"[:500]
        return ""
    if "howtostep" in names:
        reply = _plain_value(node.get("text") or node.get("name"))
        return reply[:500]
    return ""


def _walk_jsonld(
    node,
    found: list[dict[str, str]],
    offers: list[str] | None = None,
    parent_name: str = "",
    offer_urls: list[str] | None = None,
    answers: list[str] | None = None,
) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_jsonld(item, found, offers, parent_name, offer_urls, answers)
        return
    if not isinstance(node, dict):
        return
    own_name = str(node.get("name") or parent_name or "")
    if "@graph" in node:
        _walk_jsonld(node["@graph"], found, offers, own_name, offer_urls, answers)
    kind = node.get("@type") or ""
    kinds = kind if isinstance(kind, list) else [kind]
    names = {str(item).lower() for item in kinds}
    if names & _ARTICLE_TYPES:
        body = node.get("articleBody") or node.get("description") or ""
        when = node.get("datePublished") or node.get("dateModified") or ""
        title = node.get("headline") or node.get("name") or ""
        url = node.get("url") or ""
        if isinstance(body, str) and body.strip():
            found.append(
                {
                    "text": body.strip(),
                    "date": _iso_date(str(when)),
                    "title": str(title or "").strip()[:180],
                    "url": str(url or "").strip(),
                }
            )
    elif names & _OFFER_TYPES and (offers is not None or offer_urls is not None):
        if offers is not None:
            line = _offer_line(node, parent_name)
            if line and line not in offers:
                offers.append(line)
        if offer_urls is not None:
            raw_url = str(node.get("url") or "").strip()
            if raw_url and raw_url not in offer_urls:
                offer_urls.append(raw_url)
    if answers is not None:
        line = _answer_line(node)
        if line and line not in answers:
            answers.append(line)
    for key, value in node.items():
        if key in {"@graph", "@context"}:
            continue
        if isinstance(value, (dict, list)):
            _walk_jsonld(value, found, offers, own_name, offer_urls, answers)


def _jsonld_articles(html: str) -> list[dict[str, str]]:
    parser = _JsonLdBlocks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return []
    found: list[dict[str, str]] = []
    for block in parser.blocks:
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        _walk_jsonld(payload, found)
    return found


def structured_offer(html: str) -> str:
    """A price line from JSON-LD. The script is parsed, never run."""
    parser = _JsonLdBlocks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return ""
    offers: list[str] = []
    for block in parser.blocks:
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        _walk_jsonld(payload, [], offers)
    return "\n".join(offers[:8])


def structured_offer_urls(html: str) -> list[str]:
    """Booking links named by an offer. The script is parsed, never run."""
    parser = _JsonLdBlocks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return []
    urls: list[str] = []
    for block in parser.blocks:
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        _walk_jsonld(payload, [], None, "", urls)
    return urls


def structured_answers(html: str) -> str:
    """FAQ and how-to lines from JSON-LD. The script is parsed, never run."""
    parser = _JsonLdBlocks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return ""
    answers: list[str] = []
    for block in parser.blocks:
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        _walk_jsonld(payload, [], None, "", None, answers)
    return "\n".join(answers[:8])


def structured_article(html: str) -> tuple[str, str]:
    """Article text and date from JSON-LD. The script is parsed, never run."""
    found = _jsonld_articles(html)
    if not found:
        return "", ""
    best = max(found, key=lambda item: (len(item["text"]), bool(item["date"])))
    return best["text"][:8000], best["date"]


def structured_title(html: str) -> str:
    found = [item for item in _jsonld_articles(html) if item.get("title")]
    if not found:
        return ""
    return max(found, key=lambda item: len(item["text"]))["title"]


_SKIP_SUFFIXES = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".css",
    ".js",
    ".zip",
    ".mp4",
    ".mp3",
)


_NEXT_LABEL = re.compile(
    r"^(next( page)?|older( posts)?|more results|»|›|>>|››)$",
    re.I,
)


class _PageLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title = False
        self._anchor = ""
        self._anchor_text: list[str] = []
        self.title_parts: list[str] = []
        self.social_title = ""
        self._in_h1 = False
        self.h1_parts: list[str] = []
        self.hrefs: list[str] = []
        self.href_labels: list[str] = []
        self._pending_caption: int | None = None
        self.next_hrefs: list[str] = []
        self.frame_hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        name = tag.lower()
        if name == "title":
            self._in_title = True
        if name == "h1" and not self.h1_parts and not self._in_h1:
            self._in_h1 = True
        if name == "meta" and not self.social_title:
            attr = {key.lower(): value or "" for key, value in attrs}
            prop = (attr.get("property") or attr.get("name") or "").lower()
            if prop in {"og:title", "twitter:title"}:
                self.social_title = " ".join(attr.get("content", "").split())[:180]
        if name in {"iframe", "embed", "object"}:
            attr = {key.lower(): value or "" for key, value in attrs}
            src = (attr.get("src") or attr.get("data") or "").strip()
            hidden = attr.get("hidden", None)
            if hidden is not None and str(hidden).strip().lower() != "until-found":
                return
            if attr.get("aria-hidden", "").strip().lower() == "true":
                return
            if src and not src.lower().startswith(("about:", "javascript:", "data:")):
                self.frame_hrefs.append(src)
            return
        if name == "img" and self._anchor:
            attr = {key.lower(): value or "" for key, value in attrs}
            alt = (attr.get("alt") or "").strip()
            if alt:
                self._anchor_text.append(alt)
            return
        if name not in {"a", "link"}:
            return
        attr = {key.lower(): value or "" for key, value in attrs}
        href = attr.get("href", "").strip()
        if not href:
            return
        rel = attr.get("rel", "").lower().split()
        if any(flag in rel for flag in ("nofollow", "sponsored", "ugc")):
            return
        if "next" in rel:
            self.next_hrefs.append(href)
        lang = attr.get("hreflang", "").lower().replace("_", "-")
        if "alternate" in rel and (lang in {"en", "x-default"} or lang.startswith("en-")):
            self.next_hrefs.append(href)
        if name == "a":
            self._pending_caption = None
            self._anchor = href
            self._anchor_text = []
            self.hrefs.append(href)
            bits = [attr.get("aria-label", ""), attr.get("title", "")]
            self.href_labels.append(" ".join(bit.strip() for bit in bits if bit and bit.strip()))

    def handle_endtag(self, tag):
        name = tag.lower()
        if name == "title":
            self._in_title = False
        if name == "h1":
            self._in_h1 = False
        if name == "a" and self._anchor:
            text = " ".join("".join(self._anchor_text).split())
            if self.href_labels:
                prior = self.href_labels[-1]
                self.href_labels[-1] = " ".join(part for part in (prior, text) if part)
            if _NEXT_LABEL.match(text):
                self.next_hrefs.append(self._anchor)
            self._pending_caption = len(self.href_labels) - 1
            self._anchor = ""
            self._anchor_text = []

    def handle_data(self, data):
        if self._in_title and data:
            self.title_parts.append(data)
        if self._in_h1 and data:
            self.h1_parts.append(data)
        if self._anchor and data:
            self._anchor_text.append(data)
        elif self._pending_caption is not None and data and data.strip():
            extra = " ".join(data.split())
            if extra and self._pending_caption < len(self.href_labels):
                if len(extra) > 80:
                    match = _CODE.search(extra)
                    if match:
                        start = max(0, match.start() - 20)
                        extra = extra[start : match.end() + 40]
                    else:
                        extra = ""
                if extra:
                    prior = self.href_labels[self._pending_caption]
                    self.href_labels[self._pending_caption] = " ".join(part for part in (prior, extra) if part)
            self._pending_caption = None


_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "fbclid",
        "gclid",
    }
)


def _without_userinfo(url: str) -> str:
    """Drop a user name and password from an address. The rest of the address stays."""
    parts = urlparse(url)
    if not parts.username and not parts.password:
        return url
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit((parts.scheme, netloc, parts.path or "", parts.query, parts.fragment))


def redact_url_secrets(text: str) -> str:
    """Remove a user name and password from any address in a report."""
    return re.sub(r"(https?://)(?:[^/\s:@]*):[^/\s@]+@", r"\1", text or "")


def canonical_url(url: str) -> str:
    """One identity for tracking parameters and a trailing slash."""
    parts = urlparse(_without_userinfo(url))
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return url
    query = urlencode(
        [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key.lower() not in _TRACKING_PARAMS]
    )
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def _site_host(url: str) -> str:
    """Host without a leading www, and without the scheme's default port."""
    parts = urlparse(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    if not host:
        return ""
    port = parts.port
    if port is None or (parts.scheme == "https" and port == 443) or (parts.scheme == "http" and port == 80):
        return host
    return f"{host}:{port}"


def _same_site(left: str, right: str) -> bool:
    """True when both URLs are the same host, ignoring a leading www and the default port."""
    a = _site_host(left)
    b = _site_host(right)
    return bool(a) and a == b


def _ipv4_from_host(host: str):
    """Decimal, hex, octal, and short dotted forms, such as 2130706433 or 127.1."""
    if host.isdigit():
        number = int(host)
        if 0 <= number <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(number)
        return None
    if re.fullmatch(r"0x[0-9a-f]+", host):
        number = int(host, 16)
        if 0 <= number <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(number)
        return None
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    numbers = []
    for part in parts:
        if re.fullmatch(r"0x[0-9a-f]+", part):
            numbers.append(int(part, 16))
        elif re.fullmatch(r"0[0-7]+", part):
            numbers.append(int(part, 8))
        elif part.isdigit():
            numbers.append(int(part))
        else:
            return None
    if len(numbers) == 1:
        packed = numbers[0]
    elif len(numbers) == 2:
        packed = (numbers[0] << 24) | numbers[1]
    elif len(numbers) == 3:
        packed = (numbers[0] << 24) | (numbers[1] << 16) | numbers[2]
    else:
        packed = (numbers[0] << 24) | (numbers[1] << 16) | (numbers[2] << 8) | numbers[3]
    if packed > 0xFFFFFFFF:
        return None
    return ipaddress.IPv4Address(packed)


# 100.64.0.0/10 is shared CGNAT. ipaddress treats it as global on Python 3.11.
_SHARED_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _blocked_address(address) -> bool:
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    if getattr(address, "version", None) == 4 and address in _SHARED_CGNAT:
        return True
    return not bool(address.is_global)


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def browser_ignore_https_errors() -> bool:
    """TLS verification is on by default. Opt in only with an explicit dangerous flag.

    ``PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS=1`` rewrites HTTPS continues to the
    checked IP and disables certificate checks for the Playwright context
    (dangerous). Prefer the default: hostname continue through the HTTPS pin
    proxy (TLS on, connect-time DNS TOCTOU closed).
    """
    return _truthy_env("PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS")


def browser_https_ip_pin() -> bool:
    """Legacy operator flag for HTTPS IP-pin policy.

    Product sessions register pins on ``HttpsPinTable`` and dial via the
    loopback CONNECT proxy (TLS on). This flag alone, without a pin table and
    without ``PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS=1``, still **aborts** HTTPS
    (fail closed). With ignore, HTTPS URL continues rewrite to the checked IP.
    """
    return _truthy_env("PROMETHEUS_BROWSER_HTTPS_IP_PIN")


# Stable egress refusal codes for browser routes and graders (F24 / NET-* matrix).
EGRESS_OK = ""
EGRESS_FORBIDDEN_SCHEME = "FORBIDDEN_SCHEME"
EGRESS_USERINFO = "USERINFO"
EGRESS_PRIVATE_ADDRESS = "PRIVATE_ADDRESS"
EGRESS_DNS_UNRESOLVED = "DNS_UNRESOLVED"

_BROWSER_INTERNAL_SCHEMES = ("about:", "data:", "blob:")
_BROWSER_FORBIDDEN_SCHEMES = (
    "javascript:",
    "file:",
    "ws:",
    "wss:",
    "filesystem:",
    "chrome:",
    "chrome-extension:",
    "view-source:",
)


def classify_browser_egress(url: str, *, resolve: bool = True) -> str:
    """Return ``EGRESS_OK`` when a browser request may proceed, else a stable reason.

    Distinguishes ``DNS_UNRESOLVED`` from ``PRIVATE_ADDRESS`` so unresolved names
    such as ``shop.example`` are not mislabeled as private networks (NET-12).

    Pass ``resolve=False`` for scheme/literal checks only so a following
    ``_pinned_fetch`` can perform the single authoritative DNS lookup (rebinding
    tests rely on one lookup per continue).
    """
    text = (url or "").strip()
    if not text:
        return EGRESS_OK
    low = text.lower()
    if low.startswith(_BROWSER_INTERNAL_SCHEMES):
        return EGRESS_OK
    if low.startswith(_BROWSER_FORBIDDEN_SCHEMES):
        return EGRESS_FORBIDDEN_SCHEME
    if not low.startswith(("http://", "https://")):
        return EGRESS_FORBIDDEN_SCHEME
    parsed = urlparse(text)
    if parsed.username or parsed.password:
        return EGRESS_USERINFO
    if not public_web_url(text):
        return EGRESS_PRIVATE_ADDRESS
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return EGRESS_PRIVATE_ADDRESS
    try:
        ipaddress.ip_address(host)
        return EGRESS_OK
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fx.]+", host):
        literal = _ipv4_from_host(host)
        if literal is None:
            return EGRESS_PRIVATE_ADDRESS
        return EGRESS_PRIVATE_ADDRESS if _blocked_address(literal) else EGRESS_OK
    if not resolve:
        return EGRESS_OK
    try:
        host_ascii = host.encode("idna").decode("ascii")
    except UnicodeError:
        return EGRESS_DNS_UNRESOLVED
    try:
        infos = socket.getaddrinfo(host_ascii, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return EGRESS_DNS_UNRESOLVED
    found = False
    for info in infos:
        sockaddr = info[4] if len(info) > 4 else ()
        if not sockaddr:
            return EGRESS_DNS_UNRESOLVED
        raw = str(sockaddr[0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            return EGRESS_DNS_UNRESOLVED
        found = True
        if _blocked_address(address):
            return EGRESS_PRIVATE_ADDRESS
    return EGRESS_OK if found else EGRESS_DNS_UNRESOLVED


class _McpNoRedirect(urllib.request.HTTPRedirectHandler):
    """Fail closed: MCP HTTP must not follow redirects to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise RuntimeError(
            "Refusing MCP HTTP redirects (SSRF: destination must stay on the approved URL)."
        )


def mcp_urlopen(req: urllib.request.Request, timeout: float = 20):
    """``urlopen`` for MCP that never follows redirects."""
    opener = urllib.request.build_opener(_McpNoRedirect)
    return opener.open(req, timeout=timeout)


def _mcp_address_allowed(address) -> bool:
    """Loopback is allowed for local MCP. Other non-global addresses are refused."""
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    if bool(getattr(address, "is_loopback", False)):
        return True
    return not _blocked_address(address)


def mcp_http_url_allowed(url: str) -> bool:
    """True for public http(s) MCP endpoints and loopback; false for LAN/metadata/link-local.

    Personal plugins and ``.prometheus/mcp.json`` may point at a local server.
    Cloud metadata, link-local, CGNAT, and RFC1918 hosts are refused so the
    MCP HTTP path cannot be used as SSRF egress.
    """
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if host in {"localhost"} or host.endswith(".localhost"):
        return True
    literal = None
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        if re.fullmatch(r"[0-9a-fx.]+", host):
            literal = _ipv4_from_host(host)
    if literal is not None:
        return _mcp_address_allowed(literal)
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    found = False
    for info in infos:
        sockaddr = info[4] if len(info) > 4 else ()
        if not sockaddr:
            return False
        raw = str(sockaddr[0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            return False
        found = True
        if not _mcp_address_allowed(address):
            return False
    return found


def public_web_url(url: str) -> bool:
    """False for non-global addresses, including loopback, link-local, private, and shared CGNAT."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in {"localhost", "0.0.0.0"} or host.endswith(".localhost") or host.endswith(".local"):
        return False
    if re.fullmatch(r"[0-9a-fx.]+", host):
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = _ipv4_from_host(host)
        if address is None:
            return False
        return not _blocked_address(address)
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not _blocked_address(address)


def host_resolves_public(url: str) -> bool:
    """False when a name resolves to an address that is not global.

    Literal addresses are classified by public_web_url. A name that does not
    resolve is refused so the fetch cannot connect to an address this check
    never saw.
    """
    if not public_web_url(url):
        return False
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fx.]+", host) and _ipv4_from_host(host) is not None:
        return True
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    found = False
    for info in infos:
        sockaddr = info[4] if len(info) > 4 else ()
        if not sockaddr:
            return False
        raw = str(sockaddr[0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            return False
        found = True
        if _blocked_address(address):
            return False
    return found


def _address_for_host(host: str, port: int) -> str:
    """One public address for this name. A later lookup cannot swap in a private one."""
    literal = None
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        if re.fullmatch(r"[0-9a-fx.]+", host):
            literal = _ipv4_from_host(host)
    if literal is not None:
        if _blocked_address(literal):
            raise OSError(host)
        return str(literal)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise OSError(host) from exc
    chosen = ""
    for info in infos:
        sockaddr = info[4] if len(info) > 4 else ()
        if not sockaddr:
            raise OSError(host)
        raw = str(sockaddr[0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise OSError(host) from exc
        if _blocked_address(address):
            raise OSError(host)
        if not chosen:
            chosen = raw
    if not chosen:
        raise OSError(host)
    return chosen


def _pinned_fetch(url: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """URL whose host is the checked address, plus the original Host and SNI."""
    if not public_web_url(url):
        raise OSError(url)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise OSError(url)
    try:
        host_ascii = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise OSError(url) from exc
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    ip = _address_for_host(host_ascii, port)
    ip_host = f"[{ip}]" if ":" in ip else ip
    netloc = ip_host if parsed.port is None else f"{ip_host}:{parsed.port}"
    pinned = urlunsplit((parsed.scheme, netloc, parsed.path or "/", parsed.query, ""))
    host_header = host_ascii if parsed.port is None else f"{host_ascii}:{parsed.port}"
    extensions: dict[str, str] = {}
    if parsed.scheme == "https":
        extensions["sni_hostname"] = host_ascii
    return pinned, {"Host": host_header}, extensions


_DEAD_TITLE = re.compile(
    r"^(sign in|log in|login|access denied|just a moment|attention required|403 forbidden|401 unauthorized)\b"
    r"|\b(404|page not found)\b",
    re.I,
)
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_FRESH_QUERY = re.compile(r"\b(latest|newest|recent|today|current|this year)\b", re.I)
_YEAR_IN_QUERY = re.compile(r"\b(?:19|20)\d{2}\b")
_DATE_META = {
    "article:published_time",
    "article:modified_time",
    "pubdate",
    "publishdate",
    "datepublished",
    "date",
}


def _iso_date(value: str) -> str:
    match = _ISO_DATE.search(value or "")
    if not match:
        return ""
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if not 1900 <= year <= 2100:
        return ""
    try:
        from datetime import date, timedelta

        found = date(year, month, day)
    except ValueError:
        return ""
    if found > date.today() + timedelta(days=2):
        return ""
    return found.isoformat()


class _DateExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.published = ""
        self.modified = ""

    def handle_starttag(self, tag, attrs):
        attr = {key.lower(): value or "" for key, value in attrs}
        name = tag.lower()
        if name == "meta":
            key = (attr.get("property") or attr.get("name") or attr.get("itemprop") or "").lower()
            if key == "article:modified_time" and not self.modified:
                self.modified = _iso_date(attr.get("content", ""))
            elif key in _DATE_META and key != "article:modified_time" and not self.published:
                self.published = _iso_date(attr.get("content", ""))
        elif name == "time" and not self.published:
            self.published = _iso_date(attr.get("datetime", ""))


def published_date(html: str) -> str:
    """The page's own date, as YYYY-MM-DD, when it declares one."""
    parser = _DateExtractor()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return ""
    found = parser.published or parser.modified
    if found:
        return found
    _text, date = structured_article(html)
    return date


def prefer_newer(query: str, rows: list[dict]) -> list[dict]:
    """Prefer a close page from the year the question names, or a close newer page.

    A page that matches much better stays ahead of a weaker dated one.
    """
    if len(rows) < 2:
        return rows
    years = list(dict.fromkeys(_YEAR_IN_QUERY.findall(query or "")))
    fresh = bool(_FRESH_QUERY.search(query or ""))
    if len(years) != 1 and not fresh:
        return rows

    def score(row: dict) -> float:
        try:
            return float(row.get("score") or 0)
        except (TypeError, ValueError):
            return 0.0

    best = max(score(row) for row in rows)
    span = abs(best) * 0.15 if best else 0.15
    threshold = best - span
    close_ids = {id(row) for row in rows if score(row) >= threshold - 1e-9}
    close = [row for row in rows if id(row) in close_ids]
    rest = [row for row in rows if id(row) not in close_ids]
    if len(years) == 1:
        year = years[0]
        close.sort(key=lambda row: 0 if str(row.get("published") or "").startswith(year) else 1)
    else:
        close.sort(key=lambda row: row.get("published") or "", reverse=True)
    return close + rest


def prefer_part_of_day(query: str, rows: list[dict]) -> list[dict]:
    """An evening question cites the later departure ahead of the morning one."""
    part = _part_of_day(query)
    if not part or len(rows) < 2:
        return rows
    clocks = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")

    def matches(row: dict) -> bool:
        return any(_hour_in_part(int(hour), part) for hour, _minute in clocks.findall(row.get("text") or ""))

    matched = [row for row in rows if matches(row)]
    if not matched:
        return rows
    rest = [row for row in rows if not matches(row)]
    return matched + rest


_CODE = re.compile(r"\b[A-Za-z]{1,8}-\d{2,}\b")


def _query_codes(query: str) -> list[str]:
    found: list[str] = []
    for match in _CODE.finditer(query or ""):
        code = match.group(0).lower()
        if code not in found:
            found.append(code)
    return found


def prefer_codes(query: str, rows: list[dict]) -> list[dict]:
    """Pages that contain more of the codes named in the question come first."""
    codes = _query_codes(query)
    if not codes or not rows:
        return rows

    def found(row: dict) -> int:
        text = (row.get("text") or "").lower()
        return sum(1 for code in codes if code in text)

    if not any(found(row) for row in rows):
        return rows
    return sorted(rows, key=found, reverse=True)


def prefer_cheaper(query: str, rows: list[dict]) -> list[dict]:
    """A cheapest question cites the lower fare ahead of the higher one."""
    if not _wants_cheap_query(query) or len(rows) < 2:
        return rows

    def cost(row: dict) -> int | None:
        amounts = _dollar_amounts(row.get("text") or "")
        return min(amounts) if amounts else None

    priced = [row for row in rows if cost(row) is not None]
    if len(priced) < 2:
        return rows
    priced.sort(key=lambda row: cost(row) or 0)
    rest = [row for row in rows if cost(row) is None]
    return priced + rest


def _passage_tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{2,}", (text or "").lower()))


def _near_copy(left: set[str], right: set[str]) -> bool:
    """True when the shorter passage is almost entirely inside the other."""
    if not left or not right:
        return False
    return len(left & right) / min(len(left), len(right)) >= 0.85


def unique_passages(rows: list[dict], limit: int) -> list[dict]:
    """Drop a repeated passage, or a near copy, so it is not cited twice."""
    seen: set[str] = set()
    tokens: list[set[str]] = []
    kept: list[dict] = []
    for row in rows:
        key = " ".join((row.get("text") or "").lower().split())
        if not key or key in seen:
            continue
        bag = _passage_tokens(key)
        if any(_near_copy(bag, earlier) for earlier in tokens):
            continue
        seen.add(key)
        tokens.append(bag)
        kept.append(row)
        if len(kept) >= limit:
            break
    return kept


def spread_hosts(rows: list[dict], limit: int) -> list[dict]:
    """The best page from each site comes before a second page from the first site.

    A www address counts as the same site. When only one site answered, its pages stay.
    """
    if limit <= 0:
        return []
    buckets: dict[str, list[dict]] = {}
    order: list[str] = []
    for row in rows:
        host = _site_host(str(row.get("url") or "")) or str(row.get("url") or "")
        if host not in buckets:
            buckets[host] = []
            order.append(host)
        buckets[host].append(row)
    picked: list[dict] = []
    while len(picked) < limit:
        grew = False
        for host in order:
            waiting = buckets[host]
            if not waiting:
                continue
            picked.append(waiting.pop(0))
            grew = True
            if len(picked) >= limit:
                break
        if not grew:
            break
    return picked


def _part_of_day(query: str) -> str:
    low = (query or "").lower()
    if re.search(r"\b(evening|tonight|night)\b", low):
        return "evening"
    if re.search(r"\bmorning\b", low):
        return "morning"
    if re.search(r"\bafternoon\b", low):
        return "afternoon"
    return ""


def _hour_in_part(hour: int, part: str) -> bool:
    if part == "morning":
        return 5 <= hour < 12
    if part == "afternoon":
        return 12 <= hour < 17
    if part == "evening":
        return hour >= 17
    return False


def _wants_cheap_query(query: str) -> bool:
    return bool(re.search(r"\b(cheapest|cheaper|lowest)\b", query or "", re.I))


_MONEY = re.compile(r"\$(\d+)|\b(\d+)\s+dollars\b", re.I)
_FEE_WORD = re.compile(r"\b(tax|fee|fees|tip|surcharge)\b", re.I)


def _is_tax_or_fee(text: str, start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    """A tax or fee word belongs to the nearest amount, not the next fare."""
    for word in _FEE_WORD.finditer(text or ""):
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


def _dollar_amounts(text: str) -> list[int]:
    found: list[int] = []
    matches = list(_MONEY.finditer(text or ""))
    spans = [(match.start(), match.end()) for match in matches]
    for match in matches:
        if _is_tax_or_fee(text or "", match.start(), match.end(), spans):
            continue
        found.append(int(match.group(1) or match.group(2)))
    return found


def highlight(query: str, text: str, window: int = 280) -> str:
    """The slice of a passage that covers the most words from the question.

    An earlier sentence that mentions only one of those words is left out.
    A code named in the question stays in the slice when the page contains it.
    """
    return _keep_codes(query, text or "", _cite_window(query, text, window), window)


def _keep_codes(query: str, body: str, snippet: str, window: int) -> str:
    codes = _query_codes(query)
    if not codes or not body:
        return snippet
    low = body.lower()
    if not all(code in low for code in codes):
        return snippet
    if all(code in (snippet or "").lower() for code in codes):
        return snippet
    spots = [(low.find(code), len(code)) for code in codes]
    start_code = min(at for at, _length in spots)
    end_code = max(at + length for at, length in spots)
    if end_code - start_code <= window:
        extra = window - (end_code - start_code)
        start = max(0, start_code - extra // 2)
        end = min(len(body), start + window)
        if end < end_code:
            end = min(len(body), end_code)
            start = max(0, end - window)
        raw = body[start:end].strip()
        if start > 0:
            raw = "…" + raw
        if end < len(body):
            raw = raw + "…"
        return raw
    parts: list[str] = []
    for code in codes:
        at = low.find(code)
        start = max(0, at - 60)
        end = min(len(body), at + len(code) + 60)
        raw = body[start:end].strip()
        if start > 0:
            raw = "…" + raw
        if end < len(body):
            raw = raw + "…"
        parts.append(raw)
    return " ".join(parts)


def _cite_window(query: str, text: str, window: int = 280) -> str:
    body = text or ""
    part = _part_of_day(query)
    if _wants_cheap_query(query) and body:
        skip = {"evening", "morning", "afternoon", "tonight", "night", "cheapest", "cheaper", "lowest"}
        terms = [term for term in _tokens(query) if len(term) >= 4 and term not in skip]
        best_fare: tuple[int, int, int, str] | None = None
        matches = list(_MONEY.finditer(body))
        spans = [(match.start(), match.end()) for match in matches]
        for match in matches:
            if _is_tax_or_fee(body, match.start(), match.end(), spans):
                continue
            amount = int(match.group(1) or match.group(2))
            start = max(0, match.start() - 80)
            end = min(len(body), start + window)
            raw = body[start:end]
            if terms and not any(term in raw.lower() for term in terms):
                continue
            if part and not any(
                _hour_in_part(int(hour), part)
                for hour, _minute in re.findall(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", raw)
            ):
                continue
            if best_fare is None or amount < best_fare[0]:
                best_fare = (amount, start, end, raw)
        if best_fare is not None:
            _amount, start, end, raw = best_fare
            snippet = raw.strip()
            if start > 0:
                snippet = "…" + snippet
            if end < len(body):
                snippet = snippet + "…"
            return snippet
    if part and body:
        skip = {"evening", "morning", "afternoon", "tonight", "night"}
        terms = [term for term in _tokens(query) if len(term) >= 4 and term not in skip]
        best: tuple[int, int, int, str] | None = None
        for match in re.finditer(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", body):
            if not _hour_in_part(int(match.group(1)), part):
                continue
            start = max(0, match.start() - 80)
            end = min(len(body), start + window)
            raw = body[start:end]
            score = sum(1 for term in terms if term in raw.lower())
            if best is None or score > best[0]:
                best = (score, start, end, raw)
        if best is not None:
            _score, start, end, raw = best
            snippet = raw.strip()
            if start > 0:
                snippet = "…" + snippet
            if end < len(body):
                snippet = snippet + "…"
            return snippet
    terms = list(dict.fromkeys(term for term in _tokens(query) if len(term) >= 4))
    if not body or not terms:
        return body[:window].strip()
    low = body.lower()
    best_score = -1
    best_at = 0
    for term in terms:
        start_at = 0
        while start_at < len(low):
            found = low.find(term, start_at)
            if found < 0:
                break
            start = max(0, found - 60)
            snippet = low[start : start + window]
            score = sum(1 for item in terms if item in snippet)
            if score > best_score or (score == best_score and start < best_at):
                best_score = score
                best_at = start
            start_at = found + len(term)
    if best_score <= 0:
        return body[:window].strip()
    end = min(len(body), best_at + window)
    snippet = body[best_at:end].strip()
    if best_at > 0:
        snippet = "…" + snippet
    if end < len(body):
        snippet = snippet + "…"
    return snippet


def dead_page(title: str) -> bool:
    """A soft 404 or a sign-in wall should not be cited or saved."""
    return bool(_DEAD_TITLE.search(title or ""))


_LOGIN_BODY = re.compile(
    r"\b(sign in to continue|log in to continue|create an account to continue|please sign in|please log in|subscribers only|enable javascript)\b",
    re.I,
)


def login_wall(text: str) -> bool:
    """A short page that only asks the reader to sign in is not a citation."""
    body = text or ""
    return len(body) < 280 and bool(_LOGIN_BODY.search(body))


_META_TAG = re.compile(r"<meta\b[^>]*>", re.I)


def meta_robots(html: str) -> tuple[bool, bool]:
    """A robots meta tag: (do not cite, do not follow). `none` means both.

    A tag aimed at another bot is ignored.
    """
    noindex_flag = False
    nofollow_flag = False
    for tag in _META_TAG.findall(html or ""):
        if not re.search(r"""name\s*=\s*["']robots["']""", tag, re.I):
            continue
        match = re.search(r"""content\s*=\s*["']([^"']+)["']""", tag, re.I)
        if not match:
            continue
        for piece in match.group(1).lower().split(","):
            text = piece.strip()
            token = text.split()[0].rstrip(":") if text else ""
            if token in {"noindex", "none"}:
                noindex_flag = True
            if token in {"nofollow", "none"}:
                nofollow_flag = True
            if token == "unavailable_after":
                from datetime import date

                day = _robots_day(text)
                if day is not None and day < date.today():
                    noindex_flag = True
    return noindex_flag, nofollow_flag


def _robots_day(text: str):
    """An ISO day from an unavailable_after directive, including one still in the future."""
    from datetime import date

    match = _ISO_DATE.search(text or "")
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def noindex(html: str) -> bool:
    """A robots noindex meta tag means the page is not a citation."""
    return meta_robots(html)[0]


def header_robots(headers: dict | None) -> tuple[bool, bool]:
    """X-Robots-Tag for this bot: (do not cite, do not follow links).

    A directive aimed at another bot is ignored. `none` means both.
    """
    if not headers:
        return False, False
    values: list[str] = []
    for key, value in headers.items():
        if str(key).lower() == "x-robots-tag":
            values.append(str(value))
    noindex_flag = False
    nofollow_flag = False
    for raw in values:
        for part in raw.split(","):
            piece = part.strip().lower()
            if not piece:
                continue
            if ":" in piece:
                who, directive = [item.strip() for item in piece.split(":", 1)]
                if who not in {"prometheusresearchbot", "*"}:
                    continue
                piece = directive
            token = piece.split()[0] if piece else ""
            if token in {"noindex", "none"}:
                noindex_flag = True
            if token in {"nofollow", "none"}:
                nofollow_flag = True
    return noindex_flag, nofollow_flag


def _split_fetch(result) -> tuple[str, dict]:
    """A fetch may return the body, or the body plus response headers."""
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
        return str(result[0] or ""), result[1]
    return str(result or ""), {}


_LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
_HREF = re.compile(r"""href=["']([^"']+)["']""", re.I)


def declared_canonical(html: str, base_url: str) -> str:
    """The canonical URL this page names, if it names one."""
    for tag in _LINK_TAG.findall(html or ""):
        if "canonical" not in tag.lower():
            continue
        match = _HREF.search(tag)
        if not match:
            continue
        absolute = canonical_url(urldefrag(urljoin(base_url, match.group(1).strip()))[0])
        parsed = urlparse(absolute)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return absolute
    return ""


def meta_refresh_targets(html: str) -> list[str]:
    """Immediate meta-refresh destinations. A script URL is left for the caller to drop."""
    found: list[str] = []
    for tag in _META_TAG.findall(html or ""):
        if "refresh" not in tag.lower():
            continue
        match = re.search(r"""content\s*=\s*["']([^"']+)["']""", tag, re.I)
        if not match:
            continue
        content = match.group(1)
        delay = re.match(r"\s*(\d+)", content)
        if delay and int(delay.group(1)) > 0:
            continue
        url_match = re.search(r"""url\s*=\s*['"]?([^'">\s]+)""", content, re.I)
        if not url_match:
            continue
        target = unescape(url_match.group(1).strip())
        if target and target not in found:
            found.append(target)
    return found


def _generic_title(text: str) -> bool:
    """A window title that names the site, not the article."""
    raw = " ".join((text or "").split())
    if not raw:
        return False
    head = re.split(r"\s+[|\-–—·]\s+", raw, maxsplit=1)[0].strip().lower()
    return head in {"home", "welcome", "index", "untitled"}


def _preferred_title(window: str, social: str, headline: str) -> str:
    """The article headline, not a site name sitting in the window title."""
    social = " ".join((social or "").split())
    window = " ".join((window or "").split())[:180]
    headline = " ".join((headline or "").split())[:180]
    if social and not _generic_title(social):
        return social[:180]
    if _generic_title(window) and headline and not _generic_title(headline) and headline.lower() != window.lower():
        return headline
    parts = re.split(r"\s+[|\-–—·]\s+", window, maxsplit=1)
    if headline and len(parts) > 1 and headline.lower() == parts[0].strip().lower():
        return headline
    if window and not _generic_title(window):
        return window
    if headline:
        return headline
    if social:
        return social[:180]
    return window


def page_links(html: str, base_url: str, limit: int = 8, query: str = "") -> tuple[str, list[str]]:
    """Title plus a few http(s) links from this page. Fragments and files are dropped."""
    parser = _PageLinks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return "", []
    title = _preferred_title(
        " ".join("".join(parser.title_parts).split()),
        parser.social_title,
        " ".join("".join(parser.h1_parts).split()),
    )
    found: list[str] = []

    def add(href: str) -> None:
        if len(found) >= limit:
            return
        low = href.lower()
        if not href or low.startswith(("#", "mailto:", "javascript:", "tel:")):
            return
        absolute = urljoin(base_url, href)
        absolute, _frag = urldefrag(absolute)
        absolute = canonical_url(absolute)
        if not public_web_url(absolute):
            return
        parsed = urlparse(absolute)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return
        if absolute.lower().endswith(_SKIP_SUFFIXES):
            return
        if absolute not in found and absolute.rstrip("/") != base_url.rstrip("/"):
            found.append(absolute)

    for href in meta_refresh_targets(html):
        add(href)
    for href in parser.frame_hrefs:
        if _same_site(urljoin(base_url, href), base_url):
            add(href)
    for href in parser.next_hrefs:
        add(href)
    labeled = [
        (href, parser.href_labels[index] if index < len(parser.href_labels) else "")
        for index, href in enumerate(parser.hrefs)
    ]
    codes = _query_codes(query)
    if codes:
        labeled.sort(key=lambda item: 0 if any(code in f"{item[0]} {item[1]}".lower() for code in codes) else 1)
    for href, _text in labeled:
        add(href)
    if not title or _generic_title(title):
        structured = structured_title(html)
        if structured and not _generic_title(structured):
            title = structured
    for raw in (item.get("url") or "" for item in _jsonld_articles(html)):
        if len(found) >= limit or not raw:
            break
        absolute = canonical_url(urldefrag(urljoin(base_url, raw))[0])
        if not public_web_url(absolute):
            continue
        if absolute not in found and absolute.rstrip("/") != base_url.rstrip("/"):
            found.append(absolute)
    for raw in structured_offer_urls(html):
        if len(found) >= limit or not raw:
            break
        absolute = canonical_url(urldefrag(urljoin(base_url, raw))[0])
        if not public_web_url(absolute):
            continue
        if absolute not in found and absolute.rstrip("/") != base_url.rstrip("/"):
            found.append(absolute)
    return title, found


_LOC = re.compile(r"<loc>\s*([^<]+?)\s*</loc>", re.I)


def sitemap_locs(xml: str) -> list[str]:
    """Page URLs named in a sitemap. Sitemap indexes of other sitemaps are kept as URLs too."""
    found: list[str] = []
    for raw in _LOC.findall(xml or ""):
        url = canonical_url(raw.strip())
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        if url not in found and public_web_url(url):
            found.append(url)
    return found


def _looks_like_heading(line: str) -> bool:
    """A short untitled line, such as a section name, rather than a sentence."""
    text = " ".join((line or "").split())
    if not text or len(text) > 80 or text[-1] in ".!:":
        return False
    words = text.split()
    if not 2 <= len(words) <= 8:
        return False
    return any(ch.isalpha() for ch in text)


def chunk_text(text: str, size: int = 700, sticky: str = "") -> list[str]:
    """Split a page into passages, keeping a section heading on the later lines it names.

    A page title passed as sticky stays on the later passage too, even when it is a sentence.
    """
    parts = [p.strip() for p in re.split(r"\n+", text or "") if p.strip()]
    chunks: list[str] = []
    buf = ""
    heading = ""
    sticky = " ".join((sticky or "").split())

    def _with_heading(part: str) -> str:
        body = part
        if heading and part != heading and not part.startswith(heading + "\n"):
            body = f"{heading}\n{part}"
        if sticky and sticky not in body:
            body = f"{sticky}\n{body}"
        return body

    def _keep_together(block: str) -> bool:
        text = block.strip()
        if _looks_like_heading(text):
            return True
        return bool(sticky) and text == sticky

    for part in parts:
        if _looks_like_heading(part):
            heading = part
        overflow = bool(buf) and len(buf) + len(part) + 1 > size
        if overflow and _keep_together(buf):
            buf = f"{buf}\n{part}".strip()
            continue
        if overflow:
            chunks.append(buf.strip())
            buf = _with_heading(part)
            continue
        buf = f"{buf}\n{part}".strip()
    if buf:
        chunks.append(buf.strip())
    return chunks


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text or "")]


_EXPAND = {
    "send": ("return", "refund"),
    "back": ("return", "refund"),
    "broken": ("damaged", "defective"),
    "purchase": ("order", "goods"),
    "refund": ("return",),
    "return": ("refund",),
    "damaged": ("broken",),
    "price": ("cost", "fare"),
    "cost": ("price", "fare"),
    "book": ("reserve", "reservation"),
    "reserve": ("book",),
    "flight": ("airfare",),
    "airfare": ("flight",),
}


def expanded_terms(query: str) -> list[str]:
    """Question words plus a few paraphrases, so a refund page can match "send back"."""
    base = _tokens(query)
    extra: list[str] = []
    for term in base:
        extra.extend(_EXPAND.get(term, ()))
    seen: list[str] = []
    for term in base + extra:
        if term not in seen:
            seen.append(term)
    return seen


def fuse_ranks(*rankings: list[tuple[int, float]], k: int = 60) -> list[tuple[int, float]]:
    """Reciprocal rank fusion. A page found by only one of the queries still survives."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, (index, _score) in enumerate(ranking, start=1):
            scores[index] = scores.get(index, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def coverage_rerank(query: str, passages: list[str]) -> list[tuple[int, float]]:
    """Second stage: share of the expanded question that the passage actually contains.

    A long token from the question itself, such as an order code, counts extra.
    """
    terms = expanded_terms(query)
    exact = {term for term in _tokens(query) if len(term) >= 5}
    scored: list[tuple[int, float]] = []
    for index, text in enumerate(passages):
        tokens = set(_tokens(text))
        if not terms:
            scored.append((index, 0.0))
            continue
        cover = sum(1 for term in terms if term in tokens) / len(terms)
        bonus = 1.0 if exact and exact & tokens else 0.0
        scored.append((index, cover + bonus))
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


_ENCODER = None
_ENCODER_FAILED = False


def cross_encoder_rerank(query: str, passages: list[str]) -> list[tuple[int, float]] | None:
    """Score the short list with MiniLM when that model can load. Scores stay in passage order, then we sort."""
    global _ENCODER, _ENCODER_FAILED
    if _ENCODER_FAILED or not passages:
        return None
    if _ENCODER is None:
        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            _ENCODER = TextCrossEncoder(model_name="Xenova/ms-marco-MiniLM-L-6-v2")
        except Exception:
            _ENCODER_FAILED = True
            return None
    try:
        scores = list(_ENCODER.rerank(query, passages))
    except Exception:
        return None
    order = sorted(enumerate(float(score) for score in scores), key=lambda item: item[1], reverse=True)
    return order


def bm25_rank(query: str, chunks: list[str], *, k1: float = 1.2, b: float = 0.75) -> list[tuple[int, float]]:
    docs = [_tokens(chunk) for chunk in chunks]
    q = _tokens(query)
    if not q or not docs:
        return []
    n = len(docs)
    avg = sum(len(doc) for doc in docs) / n
    df: Counter[str] = Counter()
    for doc in docs:
        for term in set(doc):
            df[term] += 1
    scored: list[tuple[int, float]] = []
    for i, doc in enumerate(docs):
        tf = Counter(doc)
        score = 0.0
        for term in q:
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            freq = tf[term]
            denom = freq + k1 * (1 - b + b * len(doc) / (avg or 1))
            score += idf * (freq * (k1 + 1)) / (denom or 1)
        if score > 0:
            scored.append((i, score))
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


def reciprocal_rank_fusion(rankings: Iterable[list[str]], *, k: int = 60) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, key in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def _robots_star_rules(robots_txt: str):
    """Rules in groups that name User-agent: *. Consecutive agents are one group."""
    agents: list[str] = []
    started = False
    for raw in (robots_txt or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if started:
                agents = []
                started = False
            agents.append(value)
            continue
        started = True
        if "*" in agents and key in {"allow", "disallow", "crawl-delay"}:
            yield key, value


def _robots_matches(path: str, prefix: str) -> bool:
    """Match a robots rule. * is any text, and a final $ is the end of the URL."""
    anchored = prefix.endswith("$")
    body = prefix[:-1] if anchored else prefix
    pattern = ".*".join(re.escape(piece) for piece in body.split("*"))
    pattern = f"^{pattern}$" if anchored else f"^{pattern}"
    return re.match(pattern, path) is not None


def robots_allows(url: str, robots_txt: str) -> bool:
    """Honor User-agent: * Allow and Disallow. The longer matching rule wins.

    The query string is part of the match, so a rule can name /search? only.
    """
    parsed = urlparse(url)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    rules: list[tuple[str, bool]] = []
    for key, value in _robots_star_rules(robots_txt):
        if key == "disallow" and value:
            rules.append((value, False))
        elif key == "allow" and value:
            rules.append((value, True))
    best: tuple[int, bool] | None = None
    for prefix, allowed in rules:
        if _robots_matches(path, prefix) and (best is None or len(prefix) >= best[0]):
            best = (len(prefix), allowed)
    if best is None:
        return True
    return best[1]


def crawl_delay_seconds(robots_txt: str) -> float:
    """Crawl-delay for User-agent: *, capped so one question cannot stall."""
    delay = 0.0
    for key, value in _robots_star_rules(robots_txt):
        if key != "crawl-delay" or not value:
            continue
        try:
            delay = float(value)
        except ValueError:
            continue
    return max(0.0, min(delay, 2.0))


def _robots_url(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}/robots.txt"


def take_diverse(
    order: list[tuple[int, float]],
    hits: list[dict[str, str]],
    top_k: int,
    per_url: int = 2,
) -> list[tuple[int, float]]:
    """Keep at most a few chunks from one page, then fill any leftover slots.

    A long page would otherwise occupy the whole result list and hide a short page.
    """
    primary: list[tuple[int, float]] = []
    rest: list[tuple[int, float]] = []
    counts: dict[str, int] = {}
    for index, score in order:
        url = hits[index].get("url") or ""
        if counts.get(url, 0) < per_url:
            counts[url] = counts.get(url, 0) + 1
            primary.append((index, score))
        else:
            rest.append((index, score))
    picked = primary[:top_k]
    if len(picked) < top_k:
        picked.extend(rest[: top_k - len(picked)])
    return picked


_PAGE_CACHE_MAX = 32


def _cached_body(cache: dict, url: str, clock: float, max_age: float) -> str | None:
    hit = cache.get(url)
    if not hit:
        return None
    if clock - float(hit[0]) > max_age:
        cache.pop(url, None)
        return None
    return hit[1]


def _json_error_document(body: str) -> bool:
    """True when a fetch body is an API error object, not a page to cite or cache."""
    text = (body or "").strip()
    if not text.startswith("{"):
        return False
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return False
    if not isinstance(data, dict):
        return False
    # A real page can mention an error and still have a title or a result list.
    if str(data.get("title") or "").strip() or "results" in data:
        return False
    error = data.get("error")
    if error is True:
        return True
    if isinstance(error, str) and error.strip():
        return True
    if isinstance(error, (dict, list)) and error:
        return True
    if isinstance(error, (int, float)) and error not in (0, 0.0):
        return True
    message = str(data.get("message") or "").strip()
    if message:
        return True
    errors = data.get("errors")
    if isinstance(errors, str) and errors.strip():
        return True
    return isinstance(errors, (dict, list)) and bool(errors)


def _empty_page(body: str) -> bool:
    """Whitespace, ``{}``, or a JSON object with a blank title is not a page to reuse."""
    text = (body or "").strip()
    if not text:
        return True
    if not text.startswith("{"):
        return False
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return False
    if not isinstance(data, dict):
        return False
    if str(data.get("title") or "").strip():
        return False
    results = data.get("results")
    if isinstance(results, (list, dict)) and results:
        return False
    return True


def _store_body(cache: dict, url: str, clock: float, body: str, max_age: float) -> None:
    """Keep a fetched page, then drop expired and oldest bodies."""
    cache[url] = (clock, body)
    for key, item in list(cache.items()):
        if clock - float(item[0]) > max_age:
            cache.pop(key, None)
    while len(cache) > _PAGE_CACHE_MAX:
        oldest = min(cache, key=lambda key: float(cache[key][0]))
        cache.pop(oldest, None)


def research(
    query: str,
    urls: list[str],
    *,
    fetch: Optional[Callable[[str], str]] = None,
    top_k: int = 5,
    cache: dict | None = None,
    max_age_sec: float = 0,
    now: float | None = None,
    index_path: Path | None = None,
    render: Optional[Callable[[str], str]] = None,
) -> list[dict[str, str]]:
    """Rank extracted passages from the given URLs. `fetch` returns the body, or raises.

    Robots files and pages are fetched together, a few at a time, then ranked.
    A cache keeps a page until it is older than max_age_sec, then fetches it again.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor

    getter = fetch or _http_document
    clock = time.time() if now is None else float(now)
    origins = []
    for url in urls:
        if not public_web_url(url):
            continue
        origin = _robots_url(canonical_url(url))
        if origin not in origins:
            origins.append(origin)
    blocked_index: set[str] = set()
    blocked_follow: set[str] = set()

    def _load(url: str) -> tuple[str, str]:
        if cache is not None and max_age_sec > 0:
            cached = _cached_body(cache, url, clock, max_age_sec)
            if cached is not None:
                return url, cached
        try:
            body, headers = _split_fetch(getter(url))
        except Exception:
            return url, ""
        skip_index, skip_follow = header_robots(headers)
        if skip_index:
            blocked_index.add(url)
        if skip_follow:
            blocked_follow.add(url)
        if _json_error_document(body) or _empty_page(body):
            return url, ""
        if cache is not None and max_age_sec > 0 and body and not skip_index:
            _store_body(cache, url, clock, body, max_age_sec)
        return url, body

    seen_robots: dict[str, str] = {}
    workers = max(1, min(4, len(origins) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for origin, body in pool.map(_load, origins):
            seen_robots[origin] = body
    allowed = []
    for url in urls:
        clean = canonical_url(url)
        if clean in allowed or not public_web_url(clean):
            continue
        if robots_allows(clean, seen_robots.get(_robots_url(clean), "")):
            allowed.append(clean)
    import threading

    host_locks: dict[str, threading.Lock] = {}
    lock_guard = threading.Lock()

    def _polite(url: str) -> tuple[str, str]:
        """Wait for this site's crawl delay without holding up a different site."""
        origin = _robots_url(url)
        delay = crawl_delay_seconds(seen_robots.get(origin, ""))
        with lock_guard:
            lock = host_locks.get(origin)
            if lock is None:
                lock = threading.Lock()
                host_locks[origin] = lock
        with lock:
            if delay:
                time.sleep(delay)
            return _load(url)

    pages: list[tuple[str, str]] = []
    if allowed:
        with ThreadPoolExecutor(max_workers=max(1, min(4, len(allowed)))) as pool:
            pages = list(pool.map(_polite, allowed))
    titles: dict[str, str] = {}
    extra: list[str] = []
    seen = set(allowed)
    render_budget = [2]

    def _with_render(url: str, body: str) -> str:
        if url.lower().split("?", 1)[0].endswith((".pdf", ".docx", ".xlsx", ".pptx")):
            return body
        if not render or render_budget[0] <= 0 or not body:
            return body
        plain = extract_text(body)
        if len(plain) >= 40:
            return body
        render_budget[0] -= 1
        try:
            rendered = render(url) or ""
        except Exception:
            return body
        if not rendered:
            return body
        richer = extract_text(rendered)
        if len(richer) > len(plain):
            return rendered
        if len(page_links(rendered, url)[1]) > len(page_links(body, url)[1]):
            return rendered
        return body

    enriched: list[tuple[str, str]] = []
    for url, body in pages:
        if not body:
            continue
        body = _with_render(url, body)
        enriched.append((url, body))
        title, links = page_links(body, url, query=query)
        if url in blocked_follow or meta_robots(body)[1] or dead_page(title) or login_wall(extract_text(body)):
            links = []
        if title:
            titles[url] = title
        for link in links:
            if link in seen:
                continue
            origin = _robots_url(link)
            if origin not in seen_robots:
                seen_robots[origin] = _load(origin)[1]
            if not robots_allows(link, seen_robots.get(origin, "")):
                continue
            seen.add(link)
            extra.append(link)
            if len(extra) >= 6:
                break
        if len(extra) >= 6:
            break
    pages = enriched
    for origin in list(seen_robots):
        if len(extra) >= 6:
            break
        if not origin.endswith("/robots.txt"):
            continue
        sitemap = canonical_url(origin[: -len("robots.txt")] + "sitemap.xml")
        if sitemap in seen or not robots_allows(sitemap, seen_robots.get(origin, "")):
            continue
        seen.add(sitemap)
        _sitemap_url, body = _load(sitemap)
        for loc in sitemap_locs(body):
            if loc in seen:
                continue
            loc_origin = _robots_url(loc)
            if loc_origin not in seen_robots:
                seen_robots[loc_origin] = _load(loc_origin)[1]
            if not robots_allows(loc, seen_robots.get(loc_origin, "")):
                continue
            seen.add(loc)
            extra.append(loc)
            if len(extra) >= 6:
                break
    if extra:
        with ThreadPoolExecutor(max_workers=max(1, min(4, len(extra)))) as pool:
            followed = list(pool.map(_polite, extra))
        hop2: list[str] = []

        def _admit(link: str) -> None:
            if len(extra) + len(hop2) >= 6 or link in seen or link in hop2:
                return
            origin = _robots_url(link)
            if origin not in seen_robots:
                seen_robots[origin] = _load(origin)[1]
            if not robots_allows(link, seen_robots.get(origin, "")):
                return
            seen.add(link)
            hop2.append(link)

        for url, body in followed:
            if not body:
                continue
            locs = sitemap_locs(body)
            if locs and "<html" not in body[:800].lower():
                for loc in locs:
                    _admit(loc)
                    if len(extra) + len(hop2) >= 6:
                        break
                continue
            body = _with_render(url, body)
            title, links = page_links(body, url, query=query)
            if url in blocked_follow or meta_robots(body)[1] or dead_page(title) or login_wall(extract_text(body)):
                links = []
            if title:
                titles[url] = title
            pages.append((url, body))
            if len(extra) + len(hop2) >= 6:
                continue
            for link in links:
                _admit(link)
                if len(extra) + len(hop2) >= 6:
                    break
        if hop2:
            with ThreadPoolExecutor(max_workers=max(1, min(4, len(hop2)))) as pool:
                for url, body in pool.map(_polite, hop2):
                    if not body:
                        continue
                    body = _with_render(url, body)
                    title, _links = page_links(body, url)
                    if title:
                        titles[url] = title
                    pages.append((url, body))
    hits: list[dict[str, str]] = []
    cited: set[str] = set()
    fresh: dict[str, dict] = {}
    drop_urls: list[str] = []
    for url, body in pages:
        if not body:
            continue
        title = titles.get(url, "")
        if dead_page(title) or noindex(body) or url in blocked_index or login_wall(extract_text(body)):
            drop_urls.append(url)
            canonical = declared_canonical(body, url)
            if canonical and canonical != url and _same_site(canonical, url):
                drop_urls.append(canonical)
            continue
        text = redact_url_secrets(extract_text(body))
        title = redact_url_secrets(title)
        sticky = ""
        if title and title.lower() not in text.lower():
            sticky = " ".join(title.split())
            text = f"{sticky}\n{text}".strip() if text else sticky
        if len(text) > _PAGE_TEXT_LIMIT:
            text = text[:_PAGE_TEXT_LIMIT]
        cite = declared_canonical(body, url) or canonical_url(url)
        cited.add(cite)
        published = published_date(body)
        if cite != url:
            drop_urls.append(url)
        fresh[cite] = {
            "url": cite,
            "title": title,
            "text": text,
            "published": published,
            "fetched_at": clock,
        }
        for chunk in chunk_text(text, sticky=sticky):
            hits.append({"url": cite, "title": title, "text": chunk, "published": published})
    if index_path is not None:
        stored = _load_index(index_path)
        for url in drop_urls:
            stored.pop(url, None)
        stored.update(fresh)
        live = {url for url, body in pages if body}
        window = max_age_sec if max_age_sec > 0 else _PAGE_MAX_AGE
        for url, row in list(stored.items()):
            if dead_page(str(row.get("title") or "")):
                stored.pop(url, None)
                continue
            if url in live or url in cited:
                continue
            age = clock - float(row.get("fetched_at") or 0)
            if age > window:
                continue
            saved = redact_url_secrets(str(row.get("text") or ""))
            title = redact_url_secrets(str(row.get("title") or ""))
            shown_url = canonical_url(url)
            if shown_url in fresh or shown_url in cited:
                if shown_url != url:
                    stored.pop(url, None)
                continue
            if saved != row.get("text") or title != row.get("title") or shown_url != url:
                row["text"] = saved
                row["title"] = title
                row["url"] = shown_url
                if shown_url != url:
                    stored.pop(url, None)
                    current = stored.get(shown_url)
                    if current is not None and float(current.get("fetched_at") or 0) > float(row.get("fetched_at") or 0):
                        continue
                    stored[shown_url] = row
            if len(saved) > _PAGE_TEXT_LIMIT:
                saved = saved[:_PAGE_TEXT_LIMIT]
                row["text"] = saved
            for chunk in chunk_text(saved, sticky=title if saved.lower().startswith(title.strip().lower()) else ""):
                hits.append(
                    {
                        "url": shown_url,
                        "title": title,
                        "text": chunk,
                        "published": str(row.get("published") or ""),
                    }
                )
        _save_index(index_path, stored)
    if not hits:
        return []
    texts = [hit["text"] for hit in hits]
    raw = bm25_rank(query, texts)
    broadened = " ".join(expanded_terms(query))
    wide = bm25_rank(broadened, texts)
    fused = fuse_ranks(raw, wide)
    pool = take_diverse(fused, hits, max(top_k * 4, top_k), per_url=2)
    subset = [hits[index] for index, _score in pool]
    passages = [item["text"] for item in subset]
    neural = cross_encoder_rerank(query, passages)
    reranked = neural if neural is not None else coverage_rerank(query, passages)
    ranked = []
    for local_index, score in reranked:
        if neural is None and score <= 0:
            continue
        item = dict(subset[local_index])
        item["text"] = highlight(query, item["text"])
        item["score"] = f"{score:.3f}"
        ranked.append(item)
    ranked = unique_passages(
        prefer_codes(query, prefer_part_of_day(query, prefer_cheaper(query, prefer_newer(query, ranked)))),
        max(top_k * 4, top_k),
    )
    if ranked:
        return spread_hosts(ranked, top_k)
    for index, score in take_diverse(raw, hits, top_k * 3):
        item = dict(hits[index])
        item["text"] = highlight(query, item["text"])
        item["score"] = f"{score:.3f}"
        ranked.append(item)
    return spread_hosts(
        unique_passages(prefer_codes(query, prefer_newer(query, ranked)), max(top_k * 4, top_k)),
        top_k,
    )


_REDIRECTS = {301, 302, 303, 307, 308}


def follow_public(url: str, get, hops: int = 4) -> str:
    """Fetch a public URL. A redirect to a private address is refused before it is requested."""
    body, _headers = _follow_public(url, get, hops)
    return body


def _follow_public(url: str, get, hops: int = 4) -> tuple[str, dict]:
    current = url
    for _ in range(hops):
        if not public_web_url(current):
            raise OSError(current)
        status, headers, body = get(current)
        if status in _REDIRECTS:
            location = ""
            for key, value in (headers or {}).items():
                if str(key).lower() == "location":
                    location = str(value)
                    break
            if not location:
                raise OSError("redirect without location")
            current = _without_userinfo(urljoin(current, location))
            continue
        if int(status) >= 400:
            raise OSError(status)
        return body, dict(headers or {})
    raise OSError("too many redirects")


def _pdf_text(data: bytes) -> str:
    """Text from a PDF body. An unreadable file yields nothing, so it is not cited as garbage."""
    try:
        import pymupdf
    except Exception:
        return ""
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return ""
    try:
        chunks: list[str] = []
        used = 0
        for index, page in enumerate(document):
            if index >= _PDF_PAGE_MAX:
                break
            piece = (page.get_text() or "").strip()
            if not piece:
                continue
            chunks.append(piece)
            used += len(piece)
            if used >= 12_000:
                break
        return "\n\n".join(chunks).strip()
    finally:
        document.close()


def _download_title(url: str) -> str:
    name = urlparse(url).path.rsplit("/", 1)[-1]
    for suffix in (".pdf", ".docx", ".xlsx", ".pptx"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
    return " ".join(name.replace("-", " ").replace("_", " ").split()) or "Document"


def _article_html(title: str, text: str) -> str:
    paragraphs = [escape(line.strip()) for line in text.splitlines() if line.strip()]
    body = "".join(f"<p>{line}</p>" for line in paragraphs)
    return f"<html><head><title>{escape(title)}</title></head><body><article>{body}</article></body></html>"


_OFFICE_PART_MAX = 1_000_000
_PDF_PAGE_MAX = 40


def _zip_member(archive, name: str) -> bytes | None:
    """One zip part, or None when the uncompressed part is too large to parse."""
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > _OFFICE_PART_MAX:
        return None
    try:
        data = archive.read(name)
    except Exception:
        return None
    if len(data) > _OFFICE_PART_MAX:
        return None
    return data


def _docx_text(data: bytes) -> str:
    """Paragraphs from a Word file. Any other zip is left unread."""
    import io
    import zipfile
    from xml.etree import ElementTree

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return ""
    try:
        if "word/document.xml" not in archive.namelist():
            return ""
        part = _zip_member(archive, "word/document.xml")
        if not part:
            return ""
        root = ElementTree.fromstring(part)
    except Exception:
        return ""
    finally:
        archive.close()
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    lines: list[str] = []
    used = 0
    for paragraph in root.iter(ns + "p"):
        bits = [node.text for node in paragraph.iter(ns + "t") if node.text]
        line = "".join(bits).strip()
        if not line:
            continue
        lines.append(line)
        used += len(line)
        if used >= 12_000:
            break
    return "\n".join(lines).strip()


def _xlsx_text(data: bytes) -> str:
    """Rows from a spreadsheet. A zip that is not a workbook is left unread."""
    import io
    import zipfile

    try:
        import openpyxl
    except Exception:
        return ""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return ""
    try:
        for info in archive.infolist():
            if int(info.file_size or 0) > _OFFICE_PART_MAX:
                return ""
        if "xl/workbook.xml" not in archive.namelist():
            return ""
    finally:
        archive.close()
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=False, read_only=True)
    except Exception:
        return ""
    try:
        lines: list[str] = []
        used = 0
        for sheet in book.worksheets:
            lines.append(f"# {sheet.title}")
            used += len(lines[-1])
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if value is None else str(value) for value in row]
                if not any(cell.strip() for cell in cells):
                    continue
                lines.append("\t".join(cells).rstrip())
                used += len(lines[-1])
                if used >= 12_000:
                    return "\n".join(lines).strip()
        return "\n".join(lines).strip()
    finally:
        book.close()


def _pptx_text(data: bytes) -> str:
    """Slide text in slide order. A zip that is not a deck is left unread."""
    import io
    import zipfile
    from xml.etree import ElementTree

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return ""
    try:
        names = [
            name
            for name in archive.namelist()
            if name.startswith("ppt/slides/slide") and name.endswith(".xml") and "/_rels/" not in name
        ]

        def slide_number(name: str) -> int:
            match = re.search(r"slide(\d+)\.xml$", name)
            return int(match.group(1)) if match else 0

        names.sort(key=slide_number)
        paragraph = "{http://schemas.openxmlformats.org/drawingml/2006/main}p"
        run = "{http://schemas.openxmlformats.org/drawingml/2006/main}t"
        lines: list[str] = []
        used = 0
        for name in names:
            try:
                part = _zip_member(archive, name)
                if not part:
                    continue
                root = ElementTree.fromstring(part)
            except Exception:
                continue
            for node in root.iter(paragraph):
                bits = [item.text for item in node.iter(run) if item.text]
                line = "".join(bits).strip()
                if not line:
                    continue
                lines.append(line)
                used += len(line)
                if used >= 12_000:
                    return "\n".join(lines).strip()
        return "\n".join(lines).strip()
    finally:
        archive.close()


def html_from_download(data: bytes, content_type: str, url: str, encoding: str | None = None) -> str:
    """HTML as-is. A PDF, Word file, spreadsheet, or slide deck becomes an article. Other binary files are not cited."""
    kind = (content_type or "").split(";", 1)[0].strip().lower()
    if data.startswith(b"%PDF") or kind == "application/pdf":
        text = _pdf_text(data)
        return _article_html(_download_title(url), text) if text else ""
    if data.startswith(b"PK\x03\x04") or kind.endswith(
        ("wordprocessingml.document", "spreadsheetml.sheet", "presentationml.presentation")
    ):
        text = _docx_text(data) or _xlsx_text(data) or _pptx_text(data)
        return _article_html(_download_title(url), text) if text else ""
    if data.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF")):
        return ""
    if b"\x00" in data[:2000]:
        return ""
    return data.decode(encoding or "utf-8", errors="replace")


def _http_get(url: str) -> str:
    body, _headers = _http_document(url)
    return body


def _http_document(url: str) -> tuple[str, dict]:
    import httpx

    with httpx.Client(timeout=12.0, follow_redirects=False, headers={"User-Agent": _UA}) as client:

        def get(current: str):
            pinned, headers, extensions = _pinned_fetch(current)
            with client.stream("GET", pinned, headers=headers, extensions=extensions) as response:
                headers = dict(response.headers)
                status = response.status_code
                encoding = response.encoding
                if status in _REDIRECTS or int(status) >= 400:
                    return status, headers, ""
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    if not chunk:
                        continue
                    room = _MAX_BYTES - total
                    if room <= 0:
                        break
                    piece = chunk[:room]
                    chunks.append(piece)
                    total += len(piece)
                    if total >= _MAX_BYTES:
                        break
                data = b"".join(chunks)
            text = html_from_download(data, headers.get("content-type", ""), current, encoding)
            return status, headers, text

        return _follow_public(url, get)


def _search_result_urls(text: str) -> list[tuple[str, str]]:
    """Each result URL with the title and snippet written next to it."""
    lines = (text or "").splitlines()
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for index, line in enumerate(lines):
        match = re.match(r"\s*URL:\s*(\S+)", line)
        if not match:
            continue
        url = match.group(1).strip()
        if not url.startswith("http") or not public_web_url(url) or url in seen:
            continue
        title = lines[index - 1] if index else ""
        snippet = ""
        if index + 1 < len(lines) and lines[index + 1].strip() and not re.match(
            r"\s*(?:URL:|\d+\.)", lines[index + 1]
        ):
            snippet = lines[index + 1]
        seen.add(url)
        found.append((url, f"{title} {snippet}"))
    return found


def discover_urls(query: str, limit: int = 5) -> list[str]:
    from tools.web_search import search_web

    codes = _query_codes(query)
    text = search_web(query, max_results=max(limit * 3, limit) if codes else limit)
    found = _search_result_urls(text)
    if codes:
        found.sort(
            key=lambda item: 0
            if any(code in f"{item[0]} {item[1]}".lower() for code in codes)
            else 1
        )
    return [url for url, _blob in found][:limit]


_PAGE_CACHE: dict[str, tuple[float, str]] = {}
_PAGE_MAX_AGE = 3600.0
_INDEX_LIMIT = 200
_INDEX_LINE_MAX = 64_000
_PAGE_TEXT_LIMIT = 12_000


def index_file() -> Path:
    import os

    override = (os.environ.get("PROMETHEUS_RESEARCH_INDEX") or "").strip()
    if override:
        return Path(override)
    from config import data_root

    return data_root() / "research-index.jsonl"


def _load_index(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    rows: dict[str, dict] = {}
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            while len(rows) < _INDEX_LIMIT:
                line = handle.readline(_INDEX_LINE_MAX)
                if not line:
                    break
                if len(line) >= _INDEX_LINE_MAX and not line.endswith(("\n", "\r")):
                    while True:
                        extra = handle.readline(_INDEX_LINE_MAX)
                        if not extra or len(extra) < _INDEX_LINE_MAX or extra.endswith(("\n", "\r")):
                            break
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "")
                if url:
                    rows[url] = item
    except OSError:
        return rows
    return rows


def _save_index(path: Path, rows: dict[str, dict]) -> None:
    newest = sorted(rows.values(), key=lambda row: float(row.get("fetched_at") or 0), reverse=True)[:_INDEX_LIMIT]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.{int(time.time() * 1000)}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            for row in newest:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def render_request_allowed(url: str) -> bool:
    """A rendered page may load public sites and browser internals, not local or private addresses."""
    low = (url or "").strip().lower()
    if low.startswith(("http://", "https://")):
        return host_resolves_public(url)
    if low.startswith(("about:", "data:", "blob:")):
        return True
    return False


def pinned_browser_continue(
    url: str,
    *,
    pin_table: object | None = None,
) -> tuple[str, dict[str, str]] | None:
    """Pin an http(s) browser request to the address that was already checked.

    Returns (pinned_url, headers) for route.continue_, or None to abort.
    Private, link-local, metadata, CGNAT, unresolved DNS, websockets, and other
    forbidden schemes abort (see ``classify_browser_egress``).

    HTTPS (TLS on, default):

    - With a pin table (product Playwright sessions): register the checked
      public IP, then keep the hostname so certificates validate. The session's
      CONNECT proxy dials that IP — connect-time DNS TOCTOU is closed without
      ``ignore_https_errors``.
    - Without a pin table: **abort** (fail closed). Hostname-only continue would
      leave a rebind window; do not pretend otherwise.
    - ``PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS=1``: rewrite to the checked IP
      (dangerous; cert checks off at the context).

    HTTP still rewrites to the checked public IP. When a pin table is present,
    the hostname→IP mapping is stored for proxy absolute-form requests too.
    """
    # Scheme/literal/userinfo only here; DNS runs once inside _pinned_fetch.
    reason = classify_browser_egress(url, resolve=False)
    if reason:
        return None
    low = (url or "").strip().lower()
    if not low.startswith(("http://", "https://")):
        # about:/data:/blob: internals already classified as OK.
        return "", {}
    try:
        pinned, headers, _extensions = _pinned_fetch(url)
    except OSError:
        return None
    pinned_ip = (urlparse(pinned).hostname or "").strip()
    origin_host = (urlparse(url).hostname or "").strip()
    if pin_table is not None and pinned_ip and hasattr(pin_table, "remember"):
        try:
            if origin_host:
                pin_table.remember(origin_host, pinned_ip)  # type: ignore[attr-defined]
            pin_table.remember(pinned_ip, pinned_ip)  # type: ignore[attr-defined]
        except Exception:
            return None
    if low.startswith("https://"):
        if browser_ignore_https_errors():
            return pinned, headers
        if pin_table is None:
            # No CONNECT pin proxy → refuse HTTPS rather than leave TOCTOU open.
            return None
        # Hostname continue; proxy dials the registered public IP (TLS on).
        return "", {}
    return pinned, headers


def _render_thin_page(url: str) -> str:
    """Open a shell page in the browser so script-filled text can be read."""
    try:
        from agents.browser_use.playwright_session import PlaywrightSession
    except Exception:
        return ""
    try:
        session = PlaywrightSession()
    except Exception:
        return ""
    try:
        if hasattr(session, "refuse_private_navigation"):
            session.refuse_private_navigation()
        session.goto(url)
        final = session.page_url()
        if final and not public_web_url(final):
            return ""
        return session.html()
    except Exception:
        return ""
    finally:
        session.close()


def research_query(query: str, *, limit: int = 4, top_k: int = 5) -> str:
    """Discover URLs, read them, and also search pages already saved on disk.

    A saved page can answer even when the live search returns nothing.
    A page fetched in the last hour is reused. Older than that, it is fetched again.
    """
    urls = discover_urls(query, limit=limit)
    rows = research(
        query,
        urls,
        top_k=top_k,
        cache=_PAGE_CACHE,
        max_age_sec=_PAGE_MAX_AGE,
        index_path=index_file(),
        render=_render_thin_page,
    )
    if not rows:
        if not urls:
            return f"No pages found for: {query}"
        return f"No readable passages for: {query}"
    lines = [f"Query: {query}"]
    for i, row in enumerate(rows, start=1):
        title = row.get("title") or ""
        published = row.get("published") or ""
        head = f"{i}. {title}\n   {row['url']}" if title else f"{i}. {row['url']}"
        if published:
            head += f"\n   published {published}"
        lines.append(f"{head}\n   {row['text'][:700]}")
    return "\n\n".join(lines)
