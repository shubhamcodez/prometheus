"""Web search via DuckDuckGo (no API key). Used by chat tools and agent goals."""
from __future__ import annotations

import re
from typing import Optional

from tools.tool_cache import TtlCache, cache_key

_MAX_SNIPPET = 320
_DEFAULT_RESULTS = 10
_MAX_RESULTS_CAP = 12
# 10 minutes, matching the AgentSysBench tool-result cache window.
_SEARCH_TTL_SEC = 600.0
_SEARCH_CACHE_MAX = 64
_SEARCH_CACHE = TtlCache(ttl_sec=_SEARCH_TTL_SEC, max_entries=_SEARCH_CACHE_MAX)

_EXTRACT_PATTERNS = [
    re.compile(r"(?is)^\s*search\s+(?:the\s+)?web\s+for\s+(.+)$"),
    re.compile(r"(?is)^\s*search\s+(?:the\s+)?web\s*:\s*(.+)$"),
    re.compile(r"(?is)^\s*web\s*search\s*:\s*(.+)$"),
    re.compile(r"(?is)^\s*google\s+search\s*:\s*(.+)$"),
]


def try_extract_web_search_query(message: str) -> Optional[str]:
    """If the user message is clearly a web-search command, return the query string."""
    text = (message or "").strip()
    if not text:
        return None
    for rx in _EXTRACT_PATTERNS:
        m = rx.match(text)
        if m:
            q = (m.group(1) or "").strip()
            return q or None
    return None


def resolve_web_search_query(
    *,
    message: str = "",
    explicit: str = "",
    decision: Optional[dict] = None,
) -> str:
    """Client toggle/explicit query wins; else Prometheus may set decision.web_search."""
    q = (explicit or "").strip()
    if q:
        return q
    extracted = try_extract_web_search_query(message or "")
    if extracted:
        return extracted
    if isinstance(decision, dict) and decision.get("web_search"):
        return (message or "").strip()
    return ""


def _effective_max_results(requested: int) -> int:
    """Clamp to a sensible band (default ~10, cap 12). Override with PROMETHEUS_WEB_SEARCH_MAX_RESULTS."""
    import os

    try:
        raw = (os.environ.get("PROMETHEUS_WEB_SEARCH_MAX_RESULTS") or "").strip()
        env_n = int(raw or str(_DEFAULT_RESULTS))
    except ValueError:
        env_n = _DEFAULT_RESULTS
    env_n = max(5, min(env_n, _MAX_RESULTS_CAP))
    n = min(requested, env_n)
    return max(1, min(n, _MAX_RESULTS_CAP))


def _fetch_hits(query: str, n_results: int) -> list | str:
    """Live search. A string return is an error and must not be cached."""
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS  # legacy package name
        except ImportError:
            return (
                "Web search unavailable: install backend dependency "
                "`ddgs` (e.g. pip install ddgs)."
            )

    try:
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout

        def _search() -> list:
            ddgs = DDGS()
            return list(ddgs.text(query, max_results=n_results))

        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(_search).result(timeout=15)
    except FuturesTimeout:
        return f"Web search timed out for: {query!r}"
    except Exception as e:
        return f"Web search failed: {e}"


def _usable_hit(item: object) -> bool:
    """A hit the next search can trust has a title or a URL. Blank fields do not."""
    if not isinstance(item, dict):
        return False
    title = str(item.get("title") or "").strip()
    href = str(item.get("href") or item.get("url") or "").strip()
    return bool(title or href)


def _format_hits(query: str, hits: list) -> str:
    lines: list[str] = [f"Query: {query}\n"]
    for i, r in enumerate(hits, 1):
        title = (r.get("title") or "").strip()
        href = (r.get("href") or r.get("url") or "").strip()
        body = (r.get("body") or "").strip().replace("\n", " ")
        if len(body) > _MAX_SNIPPET:
            body = body[: _MAX_SNIPPET - 1] + "…"
        lines.append(f"{i}. {title}\n   URL: {href}\n   {body}")
    return "\n\n".join(lines)


def search_web(query: str, max_results: int = _DEFAULT_RESULTS) -> str:
    """
    Run a text web search; return a plain-text block for the model (titles, URLs, snippets).
    Typically the top 5–10 results (default 10, max 12 unless env overrides default).

    A repeated query inside the TTL reuses the previous block. Timeouts, import
    errors, and empty result sets are not cached.
    """
    q = (query or "").strip()
    if not q:
        return "Empty search query."

    n_results = _effective_max_results(max_results)
    key = cache_key(q, str(n_results))
    cached = _SEARCH_CACHE.get(key)
    if isinstance(cached, str) and cached:
        return cached

    fetched = _fetch_hits(q, n_results)
    if isinstance(fetched, str):
        return fetched
    hits = [item for item in list(fetched or []) if isinstance(item, dict)]
    if not hits:
        return f"No web results found for: {q!r}"
    if all(item.get("error") and not str(item.get("href") or item.get("url") or "").strip() for item in hits):
        return f"Web search failed: {hits[0].get('error')}"
    usable = [item for item in hits if _usable_hit(item)]
    if not usable:
        return f"No web results found for: {q!r}"

    text = _format_hits(q, usable)
    from observability.redact import redact_for_model

    text = redact_for_model(text, 20000)
    _SEARCH_CACHE.put(key, text)
    return text


def _research_is_useful(text: str) -> bool:
    body = (text or "").strip()
    if not body or "http" not in body:
        return False
    return not body.startswith(("No pages found", "No readable passages"))


def web_search_text(query: str) -> str:
    """
    Web search for a chat turn.

    Reads the pages behind the result list and returns the passages that match
    the query. If those pages cannot be read, the snippet list is used instead.
    The tool name stays web_search.
    """
    q = (query or "").strip()
    if not q:
        return "Empty search query."
    researched = ""
    try:
        from tools.web_research import research_query

        researched = research_query(q)
    except Exception:
        researched = ""
    if _research_is_useful(researched):
        return researched.strip()
    return search_web(q)


def web_search_tool_block(query: str) -> tuple[str, dict]:
    """System prompt block + tool_used dict for logging/UI."""
    text = web_search_text(query)
    block = (
        "WEB SEARCH RESULTS (passages read from the result pages when they could be fetched; "
        "otherwise titles and snippets. Cite the URLs. Do not invent sources):\n"
        + text
    )
    tool_used = {"name": "web_search", "input": query.strip(), "result": text[:20000]}
    return block, tool_used


def augment_goal_with_web_search(state: dict) -> tuple[str, Optional[dict]]:
    """
    If the request includes a web search query (API field or natural language), prepend results to the agent goal.
    Returns (goal_for_agent, tool_used or None).
    """
    msg = (state.get("message") or "").strip()
    goal = (state.get("goal") or "").strip() or msg
    wq = resolve_web_search_query(
        message=msg,
        explicit=state.get("web_search_query") or "",
        decision=state.get("supervisor_decision"),
    )
    if not wq:
        return goal, None
    text = web_search_text(wq)
    block = (
        "WEB SEARCH RESULTS (ground your work in these; cite URLs when relevant):\n"
        f"{text}\n\n---\n\nTASK / USER REQUEST:\n"
    )
    return block + goal, {"name": "web_search", "input": wq, "result": text[:20000]}
