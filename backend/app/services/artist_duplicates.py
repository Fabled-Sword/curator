"""Pairs of artists that may be one creator, for the operator to merge or
keep apart.

- **Certain:** the two hold the same posts (same platform and post id). A
  platform's post ids are its own, so a shared one is one creator's post
  filed twice.
- **Alike names:** one name, folded (case, spaces and punctuation removed),
  equals the other or begins it, with at least 4 characters in common:
  `Wrenfield` / `wrenfieldart`, `Orrin` / `orrin-games`.

A pair the operator has called different artists (`artist_pair_dismissal`)
is left out. Each pair carries the side to keep unless the operator picks the
other: the one with more pictures, then the older.
"""

from __future__ import annotations

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artist, ArtistPairDismissal, ImageRecord
from .artist_merge import fold_artist_name

# The shortest folded name that can count as beginning another; shorter
# prefixes ("ab", "art") match too many unrelated names.
MIN_PREFIX = 4

_SHARED_POSTS = text("""
SELECT a.artist_id AS low, b.artist_id AS high, count(*) AS shared
FROM post a JOIN post b
  ON a.platform = b.platform AND a.external_post_id = b.external_post_id
 AND a.artist_id < b.artist_id
WHERE a.platform IS NOT NULL
GROUP BY a.artist_id, b.artist_id
""")


def _keys(name: str, slug: str) -> set[str]:
    return {k for k in (fold_artist_name(name), fold_artist_name(slug)) if k}


def names_alike(a: set[str], b: set[str]) -> bool:
    """Whether one artist's folded names equal or begin the other's."""
    for x in a:
        for y in b:
            short, long_ = (x, y) if len(x) <= len(y) else (y, x)
            if short == long_ or (len(short) >= MIN_PREFIX and long_.startswith(short)):
                return True
    return False


class ArtistDuplicateService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def find(self) -> dict:
        artists = {
            a.id: a for a in (await self.session.execute(select(Artist))).scalars()
        }
        pictures = dict((await self.session.execute(
            select(ImageRecord.artist_id, func.count())
            .where(ImageRecord.artist_id.is_not(None))
            .group_by(ImageRecord.artist_id)
        )).all())
        dismissed = set((await self.session.execute(
            select(ArtistPairDismissal.low_id, ArtistPairDismissal.high_id)
        )).all())

        def side(aid: int) -> dict:
            a = artists[aid]
            return {"id": a.id, "name": a.name, "slug": a.slug,
                    "pictures": int(pictures.get(aid, 0))}

        def pair(low: int, high: int, **extra) -> dict:
            a, b = side(low), side(high)
            keep = max((a, b), key=lambda s: (s["pictures"], -s["id"]))
            return {"a": a, "b": b, "keep_id": keep["id"], **extra}

        certain, seen = [], set()
        for low, high, shared in (await self.session.execute(_SHARED_POSTS)).all():
            if (low, high) in dismissed or low not in artists or high not in artists:
                continue
            seen.add((low, high))
            certain.append(pair(low, high, shared_posts=int(shared)))
        certain.sort(key=lambda p: -p["shared_posts"])

        keys = {aid: _keys(a.name, a.slug) for aid, a in artists.items()}
        ids = sorted(artists)
        alike = []
        for i, low in enumerate(ids):
            for high in ids[i + 1:]:
                if (low, high) in seen or (low, high) in dismissed:
                    continue
                if names_alike(keys[low], keys[high]):
                    alike.append(pair(low, high, shared_posts=0))
        alike.sort(key=lambda p: -(p["a"]["pictures"] + p["b"]["pictures"]))
        return {"certain": certain, "alike": alike}

    async def dismiss(self, a_id: int, b_id: int) -> None:
        """Remember that artists `a_id` and `b_id` are different people."""
        if a_id == b_id:
            raise ValueError("a pair needs two artists")
        low, high = sorted((a_id, b_id))
        for aid in (low, high):
            if await self.session.get(Artist, aid) is None:
                raise LookupError(f"artist {aid} not found")
        await self.session.execute(
            pg_insert(ArtistPairDismissal).values(low_id=low, high_id=high)
            .on_conflict_do_nothing()
        )
