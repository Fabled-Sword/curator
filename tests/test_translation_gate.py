"""Translation acceptance gate — pure unit tests for ``accepts_detection``,
which decides whether curator stores Interpreter's translation or keeps the
original. Curator does no detection of its own; it only thresholds Interpreter's
reported detected language + confidence against the operator-tunable floor.
No DB, no network."""
from backend.app.services.interpreter_client import (
    DEFAULT_MIN_LATIN_CONFIDENCE,
    accepts_detection,
    trusted_language,
)


def test_accept_trusts_cjk_regardless_of_confidence_or_floor():
    # ja/ko/zh are script-detected — accepted even at a low reported number and
    # even against a high floor (pure-kanji Japanese can come back labelled zh
    # ~0.75, still translated).
    assert accepts_detection("ja", None) is True
    assert accepts_detection("ja", 0.10, 0.99) is True
    assert accepts_detection("ko", 0.99) is True
    assert accepts_detection("zh", 0.75) is True
    assert accepts_detection("zh-CN", 0.20) is True      # region suffix is still CJK


def test_accept_default_floor_is_strict():
    # Default floor is 0.90: the ~0.86 band — where genuine German AND
    # mis-flagged short English collide — is now REJECTED (the whole point of the
    # stricter default). Genuine high-confidence non-English (~1.0) still passes.
    assert accepts_detection("de", 0.98) is True
    assert accepts_detection("de", 0.86) is False            # the collision band, now cut
    assert accepts_detection("de", DEFAULT_MIN_LATIN_CONFIDENCE) is True          # at floor
    assert accepts_detection("de", DEFAULT_MIN_LATIN_CONFIDENCE - 0.01) is False
    assert accepts_detection("fr", 0.40) is False            # short mis-flag


def test_accept_honors_an_explicit_floor():
    # The floor is a parameter now (fed from ImportSettings). A looser floor keeps
    # the 0.86 band; a stricter one rejects even a fairly confident detection.
    assert accepts_detection("de", 0.86, 0.80) is True
    assert accepts_detection("de", 0.86, 0.95) is False
    assert accepts_detection("de", 0.96, 0.95) is True


def test_accept_is_case_insensitive():
    assert accepts_detection("JA", None) is True
    assert accepts_detection("DE", 0.40) is False


def test_accept_missing_confidence_fails_open():
    # No confidence reported → don't silently drop a translation.
    assert accepts_detection("de", None) is True
    assert accepts_detection("", None) is True
    assert accepts_detection("de", None, 0.99) is True       # fail-open beats a high floor


def test_a_trusted_language_is_its_primary_code_or_none():
    # What a picture's language counts as when stacks are ordered: the same
    # trust as a translation, as a bare code.
    assert trusted_language("zh-TW", 0.2) == "zh"
    assert trusted_language("EN", 0.99) == "en"
    assert trusted_language("de", 0.5) is None
    assert trusted_language("de", 0.86, 0.8) == "de"
    assert trusted_language("und", 0.0) is None
    assert trusted_language(None, None) is None
    assert trusted_language("", 0.99) is None
