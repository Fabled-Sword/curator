"""Variant fold: find pictures an artist posted again in another post — a
high-resolution pack, a repost, a fixed upload — and point each copy at the
earliest one, so the stacked gallery shows a picture once.

Which copy leads a group: the one in the operator's most preferred language
(ImportSettings.preferred_languages), then the earliest. A copy's language is
its post's language when most of that post's pictures carry the same trusted
language, else its own; a language is Interpreter's detection from the text
read in the picture (services/ml/picture_text), trusted on the same terms as a
post translation (interpreter_client.trusted_language). Curator detects no
language itself. Going by the post keeps a translated post together: a page
with too few words to judge still leads, or follows, with the rest of its post.
A page with no such language takes the one its post's title says it is in
("[English]", "日本語版"; services/language_context.declared_language): the
poster's own statement, not a guess.
A wrong language fails safe: at worst the earliest copy keeps the lead, as with
no preference at all.

Two pictures are copies when their perceptual hashes differ by at most
MAX_DISTANCE bits of 256 and their aspect ratios agree. Different pieces by
one artist sit about 100 bits or more apart, so 32 leaves a wide margin; it is the
same distance the similar-pictures row treats as a near-duplicate. Only pairs
on different posts link: pictures of one post already share a tile. Copies
chain, so a picture three posts deep still folds under the first.

The fold only decides what the stacked gallery shows. It merges and deletes
nothing, and the whole table is rebuilt from the hashes on every run.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import and_, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ImageRecord, ImageVariant, ImportSettings, PictureText, Post
from ..utils.phash import ASPECT_TOL, hash_bits
from . import interpreter_client as ic
from . import language_context as lc
from .ml.picture_text import reading_in_use

MAX_DISTANCE = 32


class Candidate(NamedTuple):
    image_id: int
    phash: int
    width: int | None
    height: int | None
    post_id: int
    date: datetime | None
    # Place of the copy's language in the preferred list; lower leads. Copies
    # in no preferred language, or none at all, share the last place.
    rank: int = 0


def _ratio(c: Candidate) -> float | None:
    if not c.width or not c.height:
        return None
    return c.width / c.height


def _order(c: Candidate) -> tuple[int, float, int]:
    """Preferred language first, then earliest; an undated picture sorts after
    every dated one."""
    return (c.rank, c.date.timestamp() if c.date else float("inf"), c.image_id)


def post_languages(pictures: Iterable[tuple[int, str | None]]) -> dict[int, str]:
    """(post id, trusted language or None) for each picture → each post's
    language: the one more than half of its pictures with a language carry.
    A post with no such majority has none."""
    counts: dict[int, Counter] = defaultdict(Counter)
    for post_id, lang in pictures:
        if lang:
            counts[post_id][lang] += 1
    out: dict[int, str] = {}
    for post_id, c in counts.items():
        lang, n = c.most_common(1)[0]
        if n * 2 > sum(c.values()):
            out[post_id] = lang
    return out


def language_rank(lang: str | None, preferred: list[str]) -> int:
    """Where `lang` stands in the preferred list; anything else comes last."""
    return preferred.index(lang) if lang in preferred else len(preferred)


def translation_needs(
    pages: Iterable[tuple[int, int | None, str | None, str | None]],
    leads: dict[int, int],
    preferred: list[str],
    declared: dict[int, str] | None = None,
) -> dict:
    """Which read pages would need a translation for you to read them.

    `pages` are (image id, post id, language Interpreter named, that language
    if trusted else None) for each page whose words were asked about;
    `leads` maps each copy to its group's lead (image_variant); `declared`
    maps a post to the language its title says it is in. A page's language
    is its post's, else its own, else its post title's, as for choosing the
    lead.

    A group of copies (or a page with none) needs one translation when no
    copy is in a preferred language: the copy the gallery shows is the one to
    translate, so a group counts once. Copies in, or with a copy in, a
    preferred language are covered. A page with a language too unsure to
    trust is counted apart: it cannot be decided. `from_title` counts the
    pages whose language only their post's title gave."""
    pages = list(pages)
    declared = declared or {}
    of_post = post_languages(
        (post, trusted) for _i, post, _d, trusted in pages if post is not None
    )
    groups: dict[int, list[tuple[int, str]]] = defaultdict(list)
    unsure = 0
    from_title = 0
    for image_id, post, detected, trusted in pages:
        lang = (of_post.get(post) if post is not None else None) or trusted
        if lang is None and post is not None and declared.get(post):
            lang = declared[post]
            from_title += 1
        if lang is None:
            if detected:
                unsure += 1
            continue
        groups[leads.get(image_id, image_id)].append((image_id, lang))
    covered = 0
    needed: Counter = Counter()
    for lead, members in groups.items():
        if any(lang in preferred for _i, lang in members):
            covered += len(members)
            continue
        needed[next((lang for i, lang in members if i == lead), members[0][1])] += 1
    return {
        "needed": sum(needed.values()),
        "needed_by_language": [
            {"language": lang, "pages": n}
            for lang, n in sorted(needed.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "covered": covered,
        "unsure": unsure,
        "from_title": from_title,
    }


async def translation_needs_now(session: AsyncSession) -> dict:
    """translation_needs() over the library as it stands, with the preferred
    languages it was measured against."""
    cfg = await ImportSettings.load(session)
    preferred = [ic.primary_language(code) for code in cfg.preferred_languages or []]
    rows = (
        await session.execute(
            select(
                PictureText.image_record_id, ImageRecord.primary_post_id,
                PictureText.language, PictureText.language_confidence,
                PictureText.language_chars, Post.post_title,
            )
            .select_from(PictureText)
            .join(ImageRecord, ImageRecord.id == PictureText.image_record_id)
            .outerjoin(Post, Post.id == ImageRecord.primary_post_id)
            .where(reading_in_use(), PictureText.language.is_not(None))
        )
    ).all()
    declared = _declared(rows)
    leads = dict(
        (await session.execute(select(ImageVariant.image_id, ImageVariant.lead_id))).all()
    )
    pages = [
        (image_id, post, lang,
         ic.trusted_language(lang, conf, cfg.translation_min_confidence, chars))
        for image_id, post, lang, conf, chars, _title in rows
    ]
    return {**translation_needs(pages, leads, preferred, declared), "preferred": preferred}


def _declared(rows) -> dict[int, str]:
    """Each post's title-tag language from (…, post id, …, post title) rows
    whose post id is second and title last."""
    out: dict[int, str] = {}
    for r in rows:
        post, title = r[1], r[-1]
        if post is not None and post not in out and (lang := lc.declared_language(title)):
            out[post] = lang
    return out


def group_variants(cands: list[Candidate], max_distance: int = MAX_DISTANCE) -> dict[int, int]:
    """One artist's pictures → {copy id: lead id}. The lead of a group is its
    earliest picture (by date, then id); a picture with no copy is absent."""
    import numpy as np

    n = len(cands)
    if n < 2:
        return {}
    hashes = np.frombuffer(
        b"".join(c.phash.to_bytes(32, "big") for c in cands), dtype=np.uint8,
    ).reshape(n, 32)
    pop = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)
    posts = np.array([c.post_id for c in cands])
    ratios = np.array([_ratio(c) or -1.0 for c in cands])

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n - 1):
        if ratios[i] <= 0:
            continue
        dist = pop[hashes[i] ^ hashes[i + 1:]].sum(axis=1, dtype=np.int32)
        same_shape = np.abs(ratios[i + 1:] - ratios[i]) <= ASPECT_TOL * ratios[i]
        linked = np.nonzero((dist <= max_distance) & (posts[i + 1:] != posts[i]) & same_shape)[0]
        for j in linked:
            a, b = find(i), find(i + 1 + int(j))
            if a != b:
                parent[a] = b

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    out: dict[int, int] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        lead = min(members, key=lambda k: _order(cands[k]))
        for k in members:
            if k != lead:
                out[cands[k].image_id] = cands[lead].image_id
    return out


class VariantFoldService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _candidates(self) -> dict[int, list[Candidate]]:
        cfg = await ImportSettings.load(self.session)
        preferred = [ic.primary_language(code) for code in cfg.preferred_languages or []]
        rows = (
            await self.session.execute(
                select(
                    ImageRecord.artist_id, ImageRecord.id, ImageRecord.phash,
                    ImageRecord.width, ImageRecord.height,
                    ImageRecord.primary_post_id, ImageRecord.effective_date,
                    PictureText.language, PictureText.language_confidence,
                    PictureText.language_chars, Post.post_title,
                ).select_from(ImageRecord).outerjoin(PictureText, and_(
                    PictureText.image_record_id == ImageRecord.id,
                    reading_in_use(),
                )).outerjoin(
                    Post, Post.id == ImageRecord.primary_post_id,
                ).where(
                    ImageRecord.artist_id.isnot(None),
                    ImageRecord.primary_post_id.isnot(None),
                    ImageRecord.phash.isnot(None),
                    ImageRecord.mime.like("image/%"),
                )
            )
        ).all()
        own = {
            r.id: ic.trusted_language(
                r.language, r.language_confidence, cfg.translation_min_confidence,
                r.language_chars,
            )
            for r in rows
        } if preferred else {}
        of_post = post_languages((r.primary_post_id, own.get(r.id)) for r in rows)
        declared = {}
        if preferred:
            for r in rows:
                post = r.primary_post_id
                if post not in declared:
                    declared[post] = lc.declared_language(r.post_title)
        by_artist: dict[int, list[Candidate]] = defaultdict(list)
        for artist_id, iid, phash, w, h, post_id, date, _lang, _conf, _chars, _title in rows:
            bits = hash_bits(phash)
            if bits is None or len(phash) != 64:
                continue
            lang = of_post.get(post_id) or own.get(iid) or declared.get(post_id)
            rank = language_rank(lang, preferred)
            by_artist[artist_id].append(Candidate(iid, bits, w, h, post_id, date, rank))
        return by_artist

    async def refresh(self) -> dict:
        """Rebuild image_variant from the hashes, writing only what changed."""
        wanted: dict[int, int] = {}
        for cands in (await self._candidates()).values():
            wanted.update(group_variants(cands))
        have = dict(
            (await self.session.execute(select(ImageVariant.image_id, ImageVariant.lead_id))).all()
        )
        gone = [i for i, lead in have.items() if wanted.get(i) != lead]
        if gone:
            for start in range(0, len(gone), 5000):
                await self.session.execute(
                    delete(ImageVariant).where(ImageVariant.image_id.in_(gone[start:start + 5000]))
                )
        new = [(i, lead) for i, lead in wanted.items() if have.get(i) != lead]
        if new:
            self.session.add_all(ImageVariant(image_id=i, lead_id=lead) for i, lead in new)
        await self.session.flush()
        return {
            "variants": len(wanted),
            "leads": len(set(wanted.values())),
            "written": len(new),
            "unfolded": sum(1 for i in gone if i not in wanted),
        }
