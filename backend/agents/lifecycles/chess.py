"""Live chess scene phase machine (computer-use chess_play)."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state


class ChessPhase(StrEnum):
    INGAME = "ingame"
    OVER = "over"
    OTHER = "other"
    MENU = "menu"
    LOBBY = "lobby"


def parse_chess_phase(raw: object, *, default: ChessPhase = ChessPhase.OTHER) -> ChessPhase:
    text = str(raw or "").strip().lower()
    if text in ("ingame", "in_game", "in-game", "playing"):
        return ChessPhase.INGAME
    if text in ("over", "finished", "ended", "game_over"):
        return ChessPhase.OVER
    if text in ("menu", "home"):
        return ChessPhase.MENU
    if text in ("lobby", "matchmaking"):
        return ChessPhase.LOBBY
    return parse_state(ChessPhase, text, default=default)
