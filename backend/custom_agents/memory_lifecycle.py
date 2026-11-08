"""Standing memory Open ↔ Done section machine for a custom agent."""
from __future__ import annotations

from enum import StrEnum
from typing import Iterable


class MemorySection(StrEnum):
    OPEN = "open"
    DONE = "done"


def parse_memory_section(
    raw: object, *, default: MemorySection = MemorySection.OPEN
) -> MemorySection:
    text = str(raw or "").strip().lower().rstrip(":")
    if text in ("done", "closed", "complete"):
        return MemorySection.DONE
    if text in ("open", "todo", "active"):
        return MemorySection.OPEN
    return default


def move_item(
    open_items: Iterable[str],
    done_items: Iterable[str],
    *,
    text: str,
    to: MemorySection,
) -> tuple[list[str], list[str]]:
    """Move a matching line into Open or Done (case-insensitive contains)."""
    needle = (text or "").strip().lower()
    open_list = [str(x) for x in open_items if str(x).strip()]
    done_list = [str(x) for x in done_items if str(x).strip()]
    if not needle:
        return open_list, done_list
    section = parse_memory_section(to)
    if section == MemorySection.DONE:
        kept = []
        moved = None
        for item in open_list:
            if moved is None and needle in item.lower():
                moved = item
            else:
                kept.append(item)
        if moved:
            done_list = [moved] + [d for d in done_list if d != moved]
            open_list = kept
    else:
        kept = []
        moved = None
        for item in done_list:
            if moved is None and needle in item.lower():
                moved = item
            else:
                kept.append(item)
        if moved:
            open_list = [moved] + [o for o in open_list if o != moved]
            done_list = kept
    return open_list, done_list
