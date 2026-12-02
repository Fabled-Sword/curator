"""Series found in post titles: the name the posts share and each post's
place, read the way artists number their posts."""

from datetime import UTC, datetime

from backend.app.services.series_detect import PostTitle, group_titles, title_key


def _place(title):
    tk = title_key(title)
    return tk.key, tk.chapter, tk.number


def test_the_numbering_artists_use_gives_each_post_its_place():
    assert _place("Lighthouse # 3") == ("lighthouse", None, 3)
    assert _place("BROWN#12") == ("brown", None, 12)
    assert _place("Mira Vale - Card game - Part 2") == ("mira vale card game", None, 2)
    assert _place("Pip - Paper Boat - 4") == ("pip paper boat", None, 4)
    assert _place("Wren 01") == ("wren", None, 1)
    assert _place("Someday I Will Return chapter 11") == (
        "someday i will return", 11, None)
    assert _place("Story [3/8]") == ("story", None, 3)


def test_chapter_and_page_markers_fold_into_one_series():
    assert _place("KTWB! page 29") == ("ktwb", None, 29)
    assert _place("KTWB Ch3 P186") == ("ktwb", 3, 186)
    assert _place("Rainball Comic - page 1 - 2 + Bonus Panels") == (
        "rainball comic bonus panels", None, 1)
    assert title_key("Rainball Comic - page 1 - 2 + Bonus Panels").name == (
        "Rainball Comic - Bonus Panels")


def test_a_full_width_number_sign_reads_like_a_plain_one():
    assert _place("灯台の妹＃12") == ("灯台の妹", None, 12)


def test_a_year_dates_a_post_and_is_not_its_place():
    assert _place("Full size files for March 2018") == (
        "full size files for march", None, None)


def test_a_title_that_is_only_a_number_names_no_series():
    assert title_key("#5") is None
    assert title_key("") is None
    assert title_key(None) is None


def _posts(*titles):
    return [PostTitle(i + 1, t, datetime(2026, 1, i + 1, tzinfo=UTC))
            for i, t in enumerate(titles)]


def test_posts_group_in_reading_order():
    groups = group_titles(_posts(
        "Lighthouse #3", "A one-off pinup", "Lighthouse #1", "Lighthouse #2",
    ))
    assert len(groups) == 1
    g = groups[0]
    assert g.name == "Lighthouse"
    assert g.post_ids == [3, 4, 1]
    assert g.score == 1.0


def test_chapters_order_before_pages():
    groups = group_titles(_posts(
        "Comic Ch2 P3", "Comic Ch1 P2", "Comic Ch2 P1", "Comic Ch1 P1",
    ))
    assert groups[0].post_ids == [4, 2, 3, 1]


def test_posts_that_share_a_name_but_carry_no_numbers_are_not_a_series():
    assert group_titles(_posts("Sketch dump", "Sketch dump", "Sketch dump")) == []
    assert group_titles(_posts("Monthly pack 2019", "Monthly pack 2020")) == []
    assert group_titles(_posts("Pinup #4", "Pinup #4")) == []


def test_a_scattered_run_scores_below_an_unbroken_one():
    scattered = group_titles(_posts("Blue #27", "Blue #37", "Blue #60"))[0]
    assert 0 < scattered.score < 0.2
