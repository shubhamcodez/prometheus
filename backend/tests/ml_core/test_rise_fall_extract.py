from __future__ import annotations

from py_worker.ml_core.eval.runner import extract_rise_fall_label, _match_choice


def test_extract_skips_meta_preamble():
    text = 'The user asks: "will $csco go Rise or Fall?"\nFall'
    assert extract_rise_fall_label(text) == "Fall"


def test_extract_bare_label():
    assert extract_rise_fall_label("Rise") == "Rise"
    assert extract_rise_fall_label("  fall  ") == "Fall"


def test_match_choice_uses_extracted_label():
    gen = 'The user asks about Rise or Fall.\nRise'
    assert _match_choice(gen, "Rise", ["Rise", "Fall"])
    assert not _match_choice(gen, "Fall", ["Rise", "Fall"])
