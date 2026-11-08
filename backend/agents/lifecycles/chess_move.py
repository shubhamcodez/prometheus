"""Two-click chess move machine (select piece → destination)."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Optional

from agents.lifecycles._base import parse_state, transition


class ChessMovePhase(StrEnum):
    IDLE = "idle"
    PENDING_DEST = "pending_dest"


_TRANSITIONS: dict[ChessMovePhase, frozenset[ChessMovePhase]] = {
    ChessMovePhase.IDLE: frozenset({ChessMovePhase.PENDING_DEST}),
    ChessMovePhase.PENDING_DEST: frozenset({ChessMovePhase.IDLE}),
}


def parse_chess_move_phase(
    raw: object, *, default: ChessMovePhase = ChessMovePhase.IDLE
) -> ChessMovePhase:
    return parse_state(ChessMovePhase, raw, default=default)


def chess_move_phase_from_landmarks(landmarks: Optional[dict[str, Any]]) -> ChessMovePhase:
    data = landmarks or {}
    if data.get("pending_to"):
        return ChessMovePhase.PENDING_DEST
    return ChessMovePhase.IDLE


def set_pending_destination(
    landmarks: dict[str, Any],
    square: Optional[str],
) -> ChessMovePhase:
    """Set or clear ``pending_to`` through the move-phase machine."""
    cur = chess_move_phase_from_landmarks(landmarks)
    if square:
        nxt = transition(cur, ChessMovePhase.PENDING_DEST, _TRANSITIONS, strict=False)
        landmarks["pending_to"] = str(square)
        landmarks["move_phase"] = nxt.value
        return nxt
    nxt = transition(cur, ChessMovePhase.IDLE, _TRANSITIONS, strict=False)
    landmarks.pop("pending_to", None)
    landmarks["move_phase"] = nxt.value
    return nxt
