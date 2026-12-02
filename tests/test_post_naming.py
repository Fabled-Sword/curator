"""The creator's own working name, recovered from a filename.

Creators name each export after an internal working title, and the name
survives every platform's file naming. Discord drop grouping keys variant
families on it, so a WRONG match is worse than none: it would fold two
different pieces into one post.

The cases were calibrated against a real library (520 images, 409 distinct
tokens), so they carry their measured numbers.
"""
from collections import Counter

import pytest

from backend.app.services.post_naming import (
    MAX_TOKEN_POSTS,
    leading_name,
    rarity,
    token_frequencies,
    working_name_tokens,
)

# --- what survives each platform's framing -----------------------------------
#
# Three naming eras reach this, and a token has to come out the same
# from all of them or the signal only works on whichever era it was written
# against.


@pytest.mark.parametrize(
    "path, expected, era",
    [
        (
            "/images/alice/patreon/2026-09-23_100000001_Juniper/01_((5-k.jpg",
            "5-k",
            "current Patreon: a per-post media index",
        ),
        (
            "20260923_1000000000000000001_01_5-k_base.jpg",
            "5-k",
            "Discord: gallery-dl's date_messageid_num_ prefix",
        ),
        (
            "10000001_media_20000002_0071 Saltmarsh__a1b2c3d4e5__a1b2c3d4e5.jpg",
            "saltmarsh",
            "legacy: flat at the artist root, post id + media id + doubled hash",
        ),
    ],
)
def test_one_working_name_survives_every_naming_era(path, expected, era):
    assert expected in working_name_tokens(path), era


def test_a_hyphen_stays_inside_a_token():
    """`5-k` is the shape of a real working name. Splitting on hyphen reduces it to two single characters
    and then discards both for being too short, which silently loses the one
    case this was built to catch."""
    assert working_name_tokens("01_((5-k.jpg") == {"5-k"}


def test_a_work_in_progress_matches_the_piece_it_became():
    """Measured: `trvn5150 wip1` (Patreon) and `trvn5150_Base` (Discord) are
    one piece. A decoration is a stage, not a name."""
    assert working_name_tokens("01_trvn5150 wip1.png") == working_name_tokens(
        "20250514_1000000000000000002_01_trvn5150_Base.jpg"
    )


@pytest.mark.parametrize(
    "path, why",
    [
        (
            "100000001_media_200000001_Screenshot 2025-07-27 182450ab.png",
            "the guard matches from the START of the stem, so while the legacy "
            "prefix was left on, a legacy screenshot never looked like one — "
            "and contributed `2025-07-27`, the exact same-day date collision "
            "this module refuses",
        ),
        (
            "100000002_media_200000002_\u30b9\u30af\u30ea\u30fc\u30f3\u30b7\u30e7\u30c3\u30c8 2025-07-27 9.31.png",
            "kasugaminori's screenshots are named in Japanese; a guard that "
            "only knows the English word is a guard for one artist",
        ),
        (
            "100000003_media_200000003_timeline 3-0002.jpg",
            "keeping hyphens inside tokens for `5-k`'s sake let `3-0002` "
            "survive whole, and it was MEASURED spanning three unrelated posts",
        ),
    ],
)
def test_measured_false_positives_contribute_nothing(path, why):
    """Each of these was found by running the module against the operator's
    real library, not by reading it — which is the only way any of them would
    have been found."""
    assert working_name_tokens(path) == set(), why


def test_an_identity_token_must_contain_a_letter():
    """The property behind refusing bare years, bare numbers and date
    fragments, stated once. `5-k`, `318zk` and `r42` all keep a letter."""
    assert working_name_tokens("01_2025-07-27.jpg") == set()
    assert working_name_tokens("01_5-k.jpg") == {"5-k"}


def test_the_literal_string_none_is_not_a_name():
    """An older Discord naming rendered `{user[name]}` as "None" for ~1,600 files, which made it
    the single most common "name" in the library and an identity for nothing."""
    assert working_name_tokens("20180508_None_XYthingwhat__0123456789.jpg") == {
        "xythingwhat"
    }


# --- the false positive that shaped the design -------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "01_Screenshot 2026-08-13 000004.png",       # Patreon's spelling
        "20260813_1234567890123_01_Screenshot_2026-08-13_032144.png",  # Discord's
    ],
)
def test_a_screenshot_contributes_nothing_at_all(path):
    """A first pass matched these two to each other on the token `2026-08-13`.

    A screenshot filename is a camera artifact carrying no working name, and
    its date collides across platforms BY CONSTRUCTION: the teaser and the
    release go out the same day, so their screenshot names always share one.
    That is a signal firing precisely when it is least informative.

    Both spellings matter. `\\b` after "shot" was the first guard and it caught
    only the Patreon one, because `_` is a WORD character so
    `Screenshot_2026-08-13` never presented a word boundary there. Found by
    running against the live library, not by reading the regex.
    """
    assert working_name_tokens(path) == set()


# --- rarity ------------------------------------


def test_a_token_on_two_images_is_full_strength():
    """Two is the floor rather than one: a genuine match means the token is on
    at least two files, so demanding uniqueness rejects every real pair."""
    freqs = Counter({"dellfront": 2})

    assert rarity(freqs["dellfront"], MAX_TOKEN_POSTS) == 1.0


def test_a_character_name_can_never_link_two_posts():
    """THE false-positive guard, and the reason the cap is set where it is.
    Measured on a real library: one character name is on 8 images, others 9 to 16.
    Ungated, every Juniper post would match every Juniper drop."""
    freqs = Counter({"juniper": 8})

    assert rarity(freqs["juniper"], MAX_TOKEN_POSTS) == 0.0


def test_a_token_at_the_cap_names_nothing():
    """It decays to zero, and reporting it anyway would hand the review queue a
    reason with no weight behind it — "matched on harborlightb2", with nothing
    there. A token is named only while it is doing work."""
    freqs = Counter({"tok": MAX_TOKEN_POSTS})

    assert rarity(freqs["tok"], MAX_TOKEN_POSTS) == 0.0


def test_frequencies_are_counted_per_artist_not_per_library():
    """A working name belongs to the person who chose it; the same string is
    one creator's piece and another's boilerplate."""
    counts = token_frequencies([
        ["01_DellFront.jpg"],
        ["20230222_1078078245695664148_01_DellFront.jpg"],
    ])

    assert counts["dellfront"] == 2


# --- the count is of POSTS, which is what makes the cap mean anything --------


def test_a_piece_with_many_exports_is_not_penalised_for_having_them():
    """Counting FILES punishes a piece for the one thing a working name is
    guaranteed to do. Measured: pellwick carries `p342` on four files across
    exactly two posts — the Patreon post and the Discord drop — and roughly
    two hundred comic-page tokens have that shape. File-counting scored every
    one of them at half strength."""
    counts = token_frequencies([
        ["p342.jpg", "p342-clean.jpg"],                    # the Patreon post
        ["20240101_123456789_01_p342.jpg", "..._02_p342-clean.jpg"],  # the drop
    ])

    assert counts["p342"] == 2
    assert rarity(counts["p342"], MAX_TOKEN_POSTS) == 1.0


def test_a_name_reused_across_many_posts_is_still_caught():
    """The other half of the same property — the cap has to keep working once
    the unit changes. Measured habits: kasugaminori's `strip3` spans 8 posts,
    brindle's `knight4` 5."""
    counts = token_frequencies([[f"strip3_{i:02d}.jpg"] for i in range(8)])

    assert counts["strip3"] == 8
    assert rarity(counts["strip3"], MAX_TOKEN_POSTS) == 0.0


# --- the leading name: what a variant family is keyed on ------------


@pytest.mark.parametrize(
    "path, expected",
    [
        ("20240301_1213141516171819_01_Dusk_31K_wip3.png", "dusk"),
        ("20240414_1213141516171820_01_not_today_14-sunfall.png", "not"),
        ("20240101_1213141516171821_02_Glassfrog_c_ins.png", "glassfrog"),
        ("01_((5-k.jpg", "5-k"),
        # The legacy era's `0071` has no letter, so the name is the first
        # token that IS one — not "whatever came first".
        ("10000001_media_20000002_0071 Saltmarsh__a1b2c3d4e5__a1b2c3d4e5.jpg", "saltmarsh"),
    ],
)
def test_the_leading_name_is_the_piece_not_its_decoration(path, expected):
    assert leading_name(path) == expected


def test_a_trailing_content_word_is_never_the_leading_name():
    """Measured: `Kestrel_insert_bottom_only-C` and `Ashwing_Gown_Bottom_21`
    share `bottom`, 56 days apart, and are unrelated. `bottom` spans only three
    posts, so no frequency cap can refuse it — position is what does."""
    assert leading_name("Kestrel_insert_bottom_only-C.png") == "kestrel"
    assert leading_name("Ashwing_Gown_Bottom_21.png") == "ashwing"


@pytest.mark.parametrize(
    "path",
    ["01_Screenshot 2026-08-13 000004.png", "20240101_1213141516171822_01_image0.png"],
)
def test_a_name_with_no_identity_has_no_leading_name(path):
    """`image0` is gallery-dl's fallback for an attachment with no name —
    measured on four unrelated images across 1,974 days."""
    assert leading_name(path) is None


def test_the_leading_name_is_always_one_of_the_names():
    """One tokenizer serves both readings, so they cannot disagree about what
    counts as a name."""
    path = "20240301_1213141516171819_01_Dusk_31K_wip3.png"
    assert leading_name(path) in working_name_tokens(path)
