"""What Curator already knows about the language of a picture's text, handed
to Interpreter with each language question so it does not judge a page with
no context.

Interpreter makes every judgement (Curator detects no language of its own);
Curator sends facts about where the text came from:

- **candidates**: the languages the library is known to hold, plus English
  and the languages the operator reads. Interpreter's answer may only be one
  of them. The list is generous on purpose: a real language missing from it
  would be named as its closest candidate, which is worse than no list.
- **hints**: how likely each candidate is for this artist, from the
  languages the artist's pages are known to be in, smoothed so a language
  the artist has never used still has a small weight.
- **a post's title tag**: a post whose title says which language it is in
  ("[English]", "【中文】", "日本語版") leads its own pages' hints. It is the
  poster's own statement, not a guess, so it is also the language of that
  post's pages whose words are too few for Interpreter's answer to be
  trusted (variant_fold).

A page's known language is its post's title tag, else Interpreter's trusted
answer (interpreter_client.trusted_language). The tag comes first because it
does not come from Interpreter: hints built only from Interpreter's past
answers could hold a wrong answer in place.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

# Words that name a language inside a title tag, by primary language code.
_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("english", "eng", "en", "英語", "英訳", "英文"),
    "ja": ("japanese", "jp", "jpn", "日本語", "和文"),
    "zh": ("chinese", "cn", "中文", "中国語", "中國語", "简体", "繁體", "繁体",
           "简中", "繁中", "汉化", "漢化"),
    "ko": ("korean", "kr", "한국어", "한글", "韓国語"),
    "es": ("spanish", "español", "espanol", "esp"),
    "pt": ("portuguese", "português", "portugues", "pt-br", "ptbr"),
    "fr": ("french", "français", "francais"),
    "de": ("german", "deutsch"),
    "ru": ("russian", "русский"),
}
_CODE_OF = {name: code for code, names in _NAMES.items() for name in names}
# Words a tag may carry beside the language: "[English ver.]", "【日本語版】".
_TAG_EXTRAS = frozenset({
    "ver", "ver.", "version", "版", "translation", "translated", "trans", "tl",
    "sub", "subs", "訳", "翻訳", "edition", "only",
})
# A bracketed tag of up to 30 characters, in any of the brackets titles use.
_TAG_RE = re.compile(r"[\[【(（「『]([^\[\]【】()（）「」『』]{1,30})[\]】)）」』]")
_TAG_SPLIT_RE = re.compile(r"[\s/|,&・+＋、]+")
# "English ver", "English version" outside brackets, and "日本語版".
_VER_RE = re.compile(
    r"(?<![A-Za-z])(english|japanese|chinese|korean|spanish|portuguese|french|german|russian)"
    r"\s*(?:ver\b\.?|version\b)",
    re.IGNORECASE,
)
_BAN_RE = re.compile(r"(日本語|英語|中文|中国語|韓国語)版")

# Hints are sent only for an artist with at least this many pages of known
# language: from fewer, a share is noise.
MIN_HINT_PAGES = 20
# A language enters the library's candidates once this many pages are known
# to be in it, so one misnamed page does not widen the list for everyone.
MIN_CANDIDATE_PAGES = 3
# Candidates are sent only once the library knows this many pages' language;
# before that the list would leave out languages it simply has not met yet.
MIN_LIBRARY_PAGES = 50
# The weight a post's own title tag gets among its pages' hints.
DECLARED_WEIGHT = 0.9


def declared_language(title: str | None) -> str | None:
    """The language a post's title says it is in, as a primary language code,
    or None when it says none, or names more than one ("[English/日本語]")."""
    if not title:
        return None
    found: set[str] = set()
    for tag in _TAG_RE.findall(title):
        words = [w for w in _TAG_SPLIT_RE.split(tag.strip().lower()) if w]
        if not words:
            continue
        codes = {_CODE_OF.get(w) for w in words if w not in _TAG_EXTRAS}
        # A tag counts only when every word in it is a language or an extra:
        # "[Eng sketch]" is not a language tag.
        if codes and None not in codes:
            found |= codes
    for m in _VER_RE.finditer(title):
        found.add(_CODE_OF[m.group(1).lower()])
    for m in _BAN_RE.finditer(title):
        found.add(_CODE_OF[m.group(1)])
    return found.pop() if len(found) == 1 else None


def page_language(declared: str | None, trusted: str | None) -> str | None:
    """A page's known language: its post's title tag, else Interpreter's
    trusted answer."""
    return declared or trusted


def candidates(known: Iterable[str], always: Iterable[str]) -> list[str] | None:
    """The languages Interpreter's answer may be: every language `known`
    (one entry per page of known language) holds at least
    MIN_CANDIDATE_PAGES times, plus `always` (English and the preferred
    languages). None while the library knows too few pages to say."""
    counts = Counter(known)
    if sum(counts.values()) < MIN_LIBRARY_PAGES:
        return None
    langs = {lang for lang, n in counts.items() if n >= MIN_CANDIDATE_PAGES}
    langs |= {lang for lang in always if lang}
    return sorted(langs)


def artist_hints(counts: dict[str, int], cands: list[str]) -> dict[str, float] | None:
    """How likely each candidate is for an artist whose pages of known
    language are `counts`: each candidate's share with one page added to
    every candidate, so a language the artist has never used keeps a small
    weight. None for an artist with fewer than MIN_HINT_PAGES such pages."""
    total = sum(n for lang, n in counts.items() if lang in cands)
    if total < MIN_HINT_PAGES or not cands:
        return None
    denom = total + len(cands)
    return {lang: round((counts.get(lang, 0) + 1) / denom, 3) for lang in cands}


def post_hints(
    declared: str | None, artist: dict[str, float] | None, cands: list[str] | None,
) -> dict[str, float] | None:
    """The hints for one post's pages: its title tag at DECLARED_WEIGHT with
    the rest shared as the artist's hints share it (evenly without them), or
    the artist's hints when the title names no language."""
    if not declared or (cands is not None and declared not in cands):
        return artist
    others = [lang for lang in (cands or ([*artist] if artist else [])) if lang != declared]
    if not others:
        return {declared: 1.0}
    rest = 1.0 - DECLARED_WEIGHT
    weights = {lang: (artist or {}).get(lang, 0.0) for lang in others}
    total = sum(weights.values())
    out = {declared: DECLARED_WEIGHT}
    for lang in others:
        share = weights[lang] / total if total else 1 / len(others)
        out[lang] = round(rest * share, 3)
    return out


def version_at_least(version: str | None, wanted: tuple[int, ...]) -> bool:
    """Is a dotted version ('1.2.0', '1.2.0-dev') at least `wanted`?"""
    parts = []
    for piece in (version or "").split("-", 1)[0].split("."):
        if not piece.isdigit():
            break
        parts.append(int(piece))
    return bool(parts) and tuple(parts) >= wanted
