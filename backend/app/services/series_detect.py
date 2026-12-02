"""Finding series in an artist's post titles.

Artists who post a comic or a numbered set name its posts the same way each
time: "Lighthouse #3", "KTWB Ch3 P186", "Mira Vale - Card game - Part 2",
"灯台の妹＃12". Take the installment markers out of a title and what is left
is the series' name; the markers give its place in the series.

Years are not installments: "Full size files for March 2018" and
"Fan Vote Results - For May 2020" are monthly posts, not parts of a
series, so a year is dropped before the numbers are read.

These are pure functions. `SeriesProposalService` reads the posts and keeps
the proposals.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

# A year in a title dates the post; it is never its place in a series.
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_CHAPTER = re.compile(
    r"\b(?:chapter|chap|ch|vol(?:ume)?|book|act|season)\.?\s*(\d{1,4})", re.I,
)
# A page or a page range: "page 29", "pages 9-12", "P114", "pg. 3".
_PAGE = re.compile(
    r"\b(?:pages?|pgs?|pp?)\.?\s*(\d{1,4})(?:\s*[-–—~]\s*\d{1,4})?", re.I,
)
_PART = re.compile(
    r"(?:\b(?:part|pt|episode|ep|issue|no)\.?\s*|#\s*)(\d{1,4})", re.I,
)
_BRACKET = re.compile(r"[\[(]\s*(\d{1,4})\s*(?:/\s*\d{1,4})?\s*[\])]")
_TRAILING = re.compile(r"(\d{1,4})\s*$")
# What is left at the ends once the markers are out: "Pip - Paper Boat -".
_EDGE = " \t-–—:|,.+~#_/\\"
_NON_WORD = re.compile(r"[\W_]+")
# Separators left next to each other once a marker between them is out:
# "Rainball Comic - page 1 - 2 + Bonus Panels" -> "Rainball Comic - + Bonus".
_SEP_RUN = re.compile(r"(\s[-–—:|+~/]\s*)(?:[-–—:|+~/]\s*)+")

# A proposal needs at least this many posts, at different places.
MIN_POSTS = 2


@dataclass(frozen=True)
class TitleKey:
    key: str            # what posts of one series share: lower-case, no punctuation
    name: str           # the series' name as the artist wrote it
    chapter: int | None
    number: int | None  # the page, else the part


def _take(rx: re.Pattern, text: str) -> tuple[int | None, str]:
    m = rx.search(text)
    if m is None:
        return None, text
    return int(m.group(1)), f"{text[:m.start()]} {text[m.end():]}"


def title_key(title: str | None) -> TitleKey | None:
    """A post title split into its series' name and its place in the series,
    or None when nothing is left to name a series by."""
    text = unicodedata.normalize("NFKC", title or "")
    text = _YEAR.sub(" ", text)
    chapter, text = _take(_CHAPTER, text)
    page, text = _take(_PAGE, text)
    part, text = _take(_PART, text)
    if part is None:
        part, text = _take(_BRACKET, text)
    if part is None:
        part, text = _take(_TRAILING, text.rstrip(_EDGE))
    name = _SEP_RUN.sub(r"\1", " ".join(text.split())).strip(_EDGE).strip()
    key = _NON_WORD.sub(" ", name.lower()).strip()
    if len(key) < 2:
        return None
    return TitleKey(key, name, chapter, page if page is not None else part)


@dataclass(frozen=True)
class PostTitle:
    post_id: int
    title: str | None
    date: datetime | None


@dataclass
class Group:
    key: str
    name: str
    post_ids: list[int]
    places: dict[int, tuple[int | None, int | None]]  # post id -> (chapter, number)
    score: float


def _place(chapter: int | None, number: int | None) -> int | None:
    return number if number is not None else chapter


def _score(places: list[tuple[int | None, int | None]]) -> float:
    """How much of a run the numbers make: 1.0 for 1, 2, 3, 4; less for a
    scatter such as 27, 37, 60. Chapters and pages are both counted."""
    nums = sorted({_place(c, n) for c, n in places if _place(c, n) is not None})
    if len(nums) < 2:
        return 0.0
    span = nums[-1] - nums[0] + 1
    return round(min(1.0, len(nums) / span), 3)


def group_titles(posts: list[PostTitle]) -> list[Group]:
    """One artist's posts grouped into proposed series, each in reading
    order: by chapter, then page or part, then date. A group needs two posts
    at two different places; a set of posts that share a name but carry no
    numbers is a recurring post, not a series."""
    by_key: dict[str, list[tuple[PostTitle, TitleKey]]] = {}
    for p in posts:
        tk = title_key(p.title)
        if tk is not None:
            by_key.setdefault(tk.key, []).append((p, tk))

    groups = []
    for key, members in by_key.items():
        places = {p.post_id: (tk.chapter, tk.number) for p, tk in members}
        distinct = {pl for pl in places.values() if pl != (None, None)}
        if len(members) < MIN_POSTS or len(distinct) < MIN_POSTS:
            continue
        members.sort(key=lambda m: (
            m[1].chapter or 0,
            m[1].number if m[1].number is not None else 1 << 30,
            m[0].date.timestamp() if m[0].date else 0.0,
            m[0].post_id,
        ))
        names = Counter(tk.name for _, tk in members)
        top = max(names.values())
        name = next(tk.name for _, tk in members if names[tk.name] == top)
        groups.append(Group(
            key=key[:200], name=name[:200],
            post_ids=[p.post_id for p, _ in members],
            places=places,
            score=_score(list(places.values())),
        ))
    groups.sort(key=lambda g: (-g.score, -len(g.post_ids), g.key))
    return groups
