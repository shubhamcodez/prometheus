"""QA-45: an empty or junk board read must not crash the live chess loop."""
from agents.computer_use.fen import grid_to_placement, normalize_placement
from agents.computer_use.chess import suggested_uci


def test_empty_fen_is_none():
    assert normalize_placement("") is None
    assert normalize_placement("   ") is None
    assert normalize_placement(None) is None


def test_suggested_uci_survives_empty_read():
    assert suggested_uci({"fen": "", "ranks": None}) is None
    assert grid_to_placement([]) is None


def test_start_position_still_reads():
    assert normalize_placement("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1") == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"