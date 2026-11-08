"""Shared parse / transition helpers for named lifecycle enums."""
from __future__ import annotations

from enum import StrEnum
from typing import Iterable, Mapping, Optional, Type, TypeVar

E = TypeVar("E", bound=StrEnum)


class IllegalTransition(ValueError):
    """Raised when a caller asks for a disallowed state change."""


class UnknownState(ValueError):
    """Raised when a raw label does not match a known enum member."""


def parse_state(enum_cls: Type[E], raw: object, *, default: Optional[E] = None) -> E:
    """Map a stored string (or enum) onto ``enum_cls``."""
    if isinstance(raw, enum_cls):
        return raw
    text = str(raw or "").strip().lower()
    if not text:
        if default is not None:
            return default
        raise UnknownState(f"{enum_cls.__name__} is empty")
    try:
        return enum_cls(text)
    except ValueError as exc:
        if default is not None:
            return default
        raise UnknownState(f"Unknown {enum_cls.__name__}: {raw!r}") from exc


def can_transition(
    current: E,
    next_state: E,
    allowed: Mapping[E, Iterable[E]],
) -> bool:
    if current == next_state:
        return True
    return next_state in frozenset(allowed.get(current, ()))


def transition(
    current: E,
    next_state: E,
    allowed: Mapping[E, Iterable[E]],
    *,
    strict: bool = True,
) -> E:
    """Return ``next_state`` when legal; optionally raise on illegal edges."""
    if can_transition(current, next_state, allowed):
        return next_state
    if strict:
        raise IllegalTransition(f"{current} → {next_state}")
    return current
