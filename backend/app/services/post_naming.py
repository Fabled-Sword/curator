"""The creator's own working name for a piece, recovered from a filename.

Pure functions, no database and no ML: this signal is free.

Creators name each export after an internal working title (`318ZK_Harbor`,
`5-k_base`), and that name survives every platform the file passes through.
Discord drop grouping uses it to tell a later variant of a piece from an
unrelated image posted nearby: a rare enough shared name is identity evidence,
where two posts being close in time is only circumstance.

A filename with no working name contributes nothing. A screenshot's name is a
camera artifact whose date token collides across any two posts made the same
day, so it is never read as a match.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from pathlib import PurePosixPath

# A screenshot name, on either platform. Patreon's importer writes
# `01_Screenshot 2026-08-13 000004`; gallery-dl's Discord naming writes
# `Screenshot_2026-09-22_003651`. Matched after the index/message prefixes are
# stripped, so both shapes reach this as a bare `Screenshot ...`.
# NOT `\b` after "shot": `\b` needs a word/non-word transition and `_` is a
# WORD character, so `Screenshot_2026-08-13_032144` — gallery-dl's Discord
# spelling — sailed straight past the guard while the space-separated Patreon
# spelling was caught. Found by running this against the live library rather
# than by reading it. Assert the next character is not a letter instead.
_SCREENSHOT = re.compile(r"^(?:screen[ _-]?shot(?![a-z])|\u30b9\u30af\u30ea\u30fc\u30f3\u30b7\u30e7\u30c3\u30c8|\u30b9\u30af\u30b7\u30e7)", re.I)

# The importer's per-post media index: `01_`, `02_`. Not part of any name.
_MEDIA_INDEX = re.compile(r"^\d{1,3}_")

# gallery-dl's Discord filename pattern:
# `{date:%Y%m%d}_{message_id}_{num:>02}_{filename}`.
_DISCORD_PREFIX = re.compile(r"^\d{8}_\d{6,}_\d{1,3}_")

# The legacy era: images sit FLAT at the artist root as
# `<post id>_media_<media id>_<name>`. Stripping it is not cosmetic — the
# SCREENSHOT guard below matches from the start of the stem, so while this
# prefix was left on, a legacy screenshot never looked like one. Measured on
# kasugaminori: `100000001_media_200000001_Screenshot 2025-07-27 182450ab`
# sailed through and contributed `2025-07-27`, which is precisely the
# same-day date collision this module was built to refuse.
_LEGACY_PREFIX = re.compile(r"^\d+_media_\d+_")

# The importer's content-hash suffix, `__<10 hex>`, sometimes doubled on files
# that went through an older import era.
_HASH_SUFFIX = re.compile(r"(?:__[0-9a-f]{10})+$")

# Generic export decorations. Stripped as SUFFIXES so the stem survives:
# `trvn31y_wip3` and `trvn31y` must yield the same token, or a work-in-progress
# would never match the piece it became.
_DECORATION = re.compile(
    r"(?:[_-]?(?:wip|base|final|alt|alts|edit|edits|border|clean|raw|hd|full|"
    r"censored|uncensored|nsfw|sfw|ver|v)\d*)+$",
    re.I,
)

# Tokens that carry no identity even when they survive the rules above.
_STOPWORDS = frozenset({
    "img", "image", "untitled", "new", "test", "page", "final", "copy",
    "post", "media", "file", "avatar", "cover", "banner", "icon", "splash",
    # Each of these was MEASURED carrying a false match in the 3..6 frequency
    # band, where the rarity gate still admits a token: `capture` across six
    # unrelated pellwick posts, `the` and `patreon` out of legacy title-derived
    # names, `main` out of `Ivy Main CST`, `timeline` and `gif` out of
    # kasugaminori's exports.
    "the", "gif", "main", "patreon", "capture", "timeline", "screenshot",
    # Literally the string "None": an older Discord naming rendered
    # `{user[name]}` as it for ~1,600 files, so it is the single most common
    # "name" in the library and identifies nothing.
    "none",
    # gallery-dl's fallback when a Discord attachment has no filename of its
    # own. Measured on a real library: four unrelated images across five years, and
    # the one false family the leading-name rule admitted inside 60 days.
    "image0",
})

# A bare year: still needed for the TEXT signal, where words and numbers are
# tokenised separately.
_YEAR = re.compile(r"^(?:19|20)\d{2}$")

# An identity token must contain a LETTER. This replaces separate "all digits"
# and "bare year" rules with the property behind both, and it is the rule that
# holds once hyphens are kept inside tokens for `5-k`'s sake: without it
# `2025-07-27` and `3-0002` survive as single tokens, and both were measured
# linking unrelated posts — the second across three of them, out of
# kasugaminori's `timeline 3-0002` exports.
#
# `5-k`, `318zk`, `trvn31y` and `r42` all keep a letter and are unaffected.
_HAS_LETTER = re.compile(r"[A-Za-z]")

MIN_TOKEN_LEN = 3

# A token appearing in more than this many of ONE ARTIST's POSTS is a habit,
# not an identity — a character name, a series tag, a recurring export preset.
#
# POSTS, not files, and the difference is not bookkeeping. Counting files
# punishes a piece for having many exports, which is the one thing a working
# name is GUARANTEED to do. Measured on artists who post
# on two platforms: pellwick's comic pages carry `p342` on four files spread over exactly
# two posts — the Patreon post and the Discord drop — and file-counting scored
# every one of ~200 such tokens at half strength for it. Counting posts scores
# them 1.00 while still catching the real habits, which span many posts:
# kasugaminori's `strip3` spans 8, brindle's `knight4` 5, `chef` 4.
#
# Six rather than two, because a creator legitimately revisits one working
# name: a wip post, then an alt, then the release. Measured on a real library, two names
# each span four posts and both are genuine.
MAX_TOKEN_POSTS = 6

# A LEADING name spanning this many of ONE ARTIST's posts is a habit — a
# character the creator returns to — not one piece's trickle. Used wherever a
# name gathers a FAMILY, such as the Discord grouper's trickle merge.
#
# Its own value rather than MAX_TOKEN_POSTS (6), which is calibrated for
# PAIRING two posts and measured too tight for a family. On a real library,
# one name spans 6 posts over 7 days and another 6 posts over 10: both real
# families, both gated out at 6. At 8, a character's name (7) passes the cap — and has no
# pair inside any family window, which is what the window is for.
FAMILY_MAX_POSTS = 8


def _strip_prefixes(stem: str) -> str:
    """Remove the framing each platform's importer adds around the real name."""
    stem = _DISCORD_PREFIX.sub("", stem)
    stem = _LEGACY_PREFIX.sub("", stem)
    stem = _MEDIA_INDEX.sub("", stem)
    return _HASH_SUFFIX.sub("", stem)


def _ordered_tokens(path: str) -> list[str]:
    """The identity-bearing tokens of one filename, in the order written.

    The one tokenizer both public readings share, so the set of names and the
    leading name cannot disagree about what counts as a name.
    """
    stem = _strip_prefixes(PurePosixPath(path).stem)
    if _SCREENSHOT.match(stem.strip()):
        return []

    out: list[str] = []
    # Hyphens are kept INSIDE tokens — `5-k` is a real working name on the live
    # instance, and splitting on hyphen would reduce it to a single character
    # and then discard it for being too short.
    for raw in re.split(r"[^0-9A-Za-z-]+", stem.lower()):
        tok = _DECORATION.sub("", raw).strip("-")
        if len(tok) < MIN_TOKEN_LEN:
            continue
        if tok in _STOPWORDS or not _HAS_LETTER.search(tok):
            continue
        if tok not in out:
            out.append(tok)
    return out


def working_name_tokens(path: str) -> set[str]:
    """The identity-bearing tokens in one image's filename.

    Returns an EMPTY set for a name that carries no working title — a
    screenshot, a bare number, a stopword. Empty means "no evidence", which the
    caller must treat as silence rather than as a weak match; see the module
    docstring for the false positive that rule exists for.
    """
    return set(_ordered_tokens(path))


def leading_name(path: str) -> str | None:
    """The FIRST identity token of a filename — the piece, not its decoration.

    Creators lead with what the piece is and trail with what this export of it
    is: `Dusk_31k_wip1`, `not_today_14-sunfall`, `Glassfrog_c_ins`. Content
    words sit at the tail, and they span too FEW posts for any frequency cap
    to catch — words like `top` sit on three of one artist's posts each.
    Position is what separates them from a name.

    Measured on a real library, Discord messages 2-60 days apart sharing a gated
    token: 121 pairs. The 106 sharing the leading name all read as one piece's
    trickle; of the 15 sharing only a trailing word, 14 are sibling pieces
    (`Ada_Ferngrove_Shiny_*` / `Ada_Fernhill_Shiny_*`) and one is a plain
    collision (`Kestrel_insert_bottom_only-C` / `Ashwing_Gown_Bottom_21`).

    None when the name carries no identity at all — see `working_name_tokens`.
    """
    tokens = _ordered_tokens(path)
    return tokens[0] if tokens else None


def token_frequencies(posts: Iterable[Iterable[str]]) -> Counter[str]:
    """How many of ONE ARTIST's POSTS each working-name token appears in.

    Takes posts — each an iterable of that post's image paths — rather than a
    flat list of paths, because the unit of the count is the post. See
    MAX_TOKEN_POSTS for what that buys; the short version is that a piece with
    six exports in one post has used its name once.

    Scoped to the ARTIST, not the library: a working name belongs to the person
    who chose it, and the same string can be one creator's piece and another's
    boilerplate. Built once per artist per sweep, not per candidate pair.
    """
    counts: Counter[str] = Counter()
    for paths in posts:
        counts.update({t for path in paths for t in working_name_tokens(path)})
    return counts


def rarity(freq: int, max_frequency: int) -> float:
    """Rarity of one token within an artist's own corpus, in [0, 1].

    Full strength at 2 rather than 1: a genuine match means the token is on
    at least two things, so demanding uniqueness would reject every real
    pair. Decays to zero AT the cap rather than falling off it, so nothing
    sits on a cliff edge.
    """
    if freq <= 2:
        return 1.0
    if freq >= max_frequency:
        return 0.0
    return (max_frequency - freq) / (max_frequency - 2)
