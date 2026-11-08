"""Offline browser sandbox page machine."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class SandboxPage(StrEnum):
    DIRECTORY = "directory"
    SEARCH = "search"
    RESULTS = "results"
    PASSENGER = "passenger"
    DONE = "done"
    HELP = "help"
    DOCS = "docs"


_TRANSITIONS: dict[SandboxPage, frozenset[SandboxPage]] = {
    SandboxPage.DIRECTORY: frozenset(SandboxPage),
    SandboxPage.SEARCH: frozenset(SandboxPage),
    SandboxPage.RESULTS: frozenset(SandboxPage),
    SandboxPage.PASSENGER: frozenset(SandboxPage),
    SandboxPage.DONE: frozenset(SandboxPage),
    SandboxPage.HELP: frozenset(SandboxPage),
    SandboxPage.DOCS: frozenset(SandboxPage),
}


def parse_sandbox_page(
    raw: object, *, default: SandboxPage = SandboxPage.DIRECTORY
) -> SandboxPage:
    text = str(raw or "").strip().lower()
    if text not in {p.value for p in SandboxPage}:
        return default
    return parse_state(SandboxPage, text, default=default)


def set_sandbox_page(current: object, next_page: object, *, strict: bool = False) -> SandboxPage:
    cur = parse_sandbox_page(current)
    nxt = parse_sandbox_page(next_page, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)
