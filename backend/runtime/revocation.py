"""Revocation epoch for capability grants (PR-05 foundations).

A bump invalidates prior approvals/grants that carried an older epoch.
Kinds listed in the revoked set are denied until cleared.
"""
from __future__ import annotations

import threading
from typing import Optional

_LOCK = threading.Lock()
_EPOCH = 0
_REVOKED_KINDS: set[str] = set()


def current_epoch() -> int:
    with _LOCK:
        return _EPOCH


def bump_epoch() -> int:
    global _EPOCH
    with _LOCK:
        _EPOCH += 1
        return _EPOCH


def revoke_kind(kind: str) -> None:
    k = (kind or "").strip().lower()
    if not k:
        return
    with _LOCK:
        _REVOKED_KINDS.add(k)


def clear_revocations() -> None:
    with _LOCK:
        _REVOKED_KINDS.clear()


def is_kind_revoked(kind: str) -> bool:
    k = (kind or "").strip().lower()
    with _LOCK:
        return k in _REVOKED_KINDS


def revocation_blocks(kind: str, *, grant_epoch: Optional[int] = None) -> Optional[str]:
    """Return a denial reason if the kind or grant epoch is revoked."""
    if is_kind_revoked(kind):
        return f"Capability {kind!r} was revoked."
    if grant_epoch is not None and int(grant_epoch) < current_epoch():
        return "Prior grant was revoked; request approval again."
    return None


def reset_for_tests() -> None:
    global _EPOCH
    with _LOCK:
        _EPOCH = 0
        _REVOKED_KINDS.clear()
