"""QA-46: a bare domain in a browser goal opens the real site, not the sandbox."""
from agents.browser_use.agent import _first_url


def test_bare_domain_becomes_https():
    assert _first_url("open youtube.com and search") == "https://youtube.com"
    assert _first_url("go to www.chess.com/play/computer, then play") == "https://www.chess.com/play/computer"


def test_explicit_urls_unchanged():
    assert _first_url("open sandbox://flights") == "sandbox://flights"
    assert _first_url("see https://example.org/x.") == "https://example.org/x"


def test_no_false_hosts():
    assert _first_url("email me at a@b.com about the sandbox practice site") == ""
    assert _first_url("book a seat on the practice site") == ""