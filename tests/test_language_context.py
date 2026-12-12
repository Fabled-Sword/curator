"""The language context Curator sends Interpreter: a post title's own
language tag, the library's candidate languages, and each artist's hints."""
import pytest

from backend.app.services import language_context as lc


@pytest.mark.parametrize(("title", "lang"), [
    ("[English] Chapter 3", "en"),
    ("Chapter 3 【日本語版】", "ja"),
    ("Chapter 3 (EN ver.)", "en"),
    ("Chapter 3 English version", "en"),
    ("Chapter 3 日本語版", "ja"),
    ("【中文】 第三話", "zh"),
    ("[KR] chapter 3", "ko"),
    ("[Español] capítulo 3", "es"),
])
def test_a_title_tag_names_the_posts_language(title, lang):
    assert lc.declared_language(title) == lang


@pytest.mark.parametrize("title", [
    None,
    "",
    "Chapter 3",
    "[English/日本語] Chapter 3",      # two languages: no single answer
    "[Eng sketch] warm-up",           # a tag with more than a language in it
    "(2) Chapter 3",
    "Spending the day in English class",
    "[WIP] Chapter 3",
])
def test_a_title_without_a_single_language_tag_names_none(title):
    assert lc.declared_language(title) is None


def test_a_title_tag_leads_a_pages_language_over_interpreters_answer():
    assert lc.page_language("en", "ja") == "en"
    assert lc.page_language(None, "ja") == "ja"
    assert lc.page_language(None, None) is None


def test_candidates_are_the_librarys_languages_plus_english_and_yours():
    known = ["ja"] * 40 + ["zh"] * 8 + ["sw"] * 2
    # sw has too few pages to widen the list; English and Korean always join.
    assert lc.candidates(known, ["en", "ko"]) == ["en", "ja", "ko", "zh"]


def test_a_library_that_knows_too_few_pages_sends_no_candidates():
    assert lc.candidates(["ja"] * (lc.MIN_LIBRARY_PAGES - 1), ["en"]) is None


def test_an_artists_hints_lean_on_their_languages_and_keep_the_rest_possible():
    hints = lc.artist_hints({"ja": 30, "en": 10}, ["en", "ja", "zh"])
    assert hints == {"en": round(11 / 43, 3), "ja": round(31 / 43, 3), "zh": round(1 / 43, 3)}
    assert hints["ja"] > hints["en"] > hints["zh"] > 0


def test_an_artist_with_few_pages_of_known_language_gets_no_hints():
    assert lc.artist_hints({"ja": lc.MIN_HINT_PAGES - 1}, ["en", "ja"]) is None


def test_a_posts_title_tag_leads_its_hints():
    artist = {"en": 0.2, "ja": 0.7, "zh": 0.1}
    hints = lc.post_hints("en", artist, ["en", "ja", "zh"])
    assert hints["en"] == lc.DECLARED_WEIGHT
    # The rest is shared as the artist's own hints share it.
    assert hints["ja"] == pytest.approx(0.1 * 0.7 / 0.8, abs=0.001)
    assert hints["zh"] == pytest.approx(0.1 * 0.1 / 0.8, abs=0.001)
    # No title tag: the artist's hints as they are.
    assert lc.post_hints(None, artist, ["en", "ja", "zh"]) is artist


def test_a_title_tag_with_no_artist_history_shares_the_rest_evenly():
    hints = lc.post_hints("en", None, ["en", "ja"])
    assert hints == {"en": lc.DECLARED_WEIGHT, "ja": pytest.approx(0.1)}


@pytest.mark.parametrize(("version", "ok"), [
    ("1.2.0", True), ("1.10.0", True), ("2.0", True), ("1.2.0-dev", True),
    ("1.1.9", False), ("1.0.0", False), (None, False), ("", False), ("dev", False),
])
def test_context_is_sent_from_interpreter_1_2_0(version, ok):
    assert lc.version_at_least(version, (1, 2, 0)) is ok
