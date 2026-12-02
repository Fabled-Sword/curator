"""Variant fold: find pictures an artist posted again in another post — a
high-resolution pack, a repost, a fixed upload — and point each copy at the
earliest one, so the stacked gallery shows a picture once.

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

from collections import defaultdict
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ImageRecord, ImageVariant
from ..utils.phash import ASPECT_TOL, hash_bits

MAX_DISTANCE = 32


class Candidate(NamedTuple):
    image_id: int
    phash: int
    width: int | None
    height: int | None
    post_id: int
    date: datetime | None


def _ratio(c: Candidate) -> float | None:
    if not c.width or not c.height:
        return None
    return c.width / c.height


def _order(c: Candidate) -> tuple[float, int]:
    """Earliest first; an undated picture sorts after every dated one."""
    return (c.date.timestamp() if c.date else float("inf"), c.image_id)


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
        rows = (
            await self.session.execute(
                select(
                    ImageRecord.artist_id, ImageRecord.id, ImageRecord.phash,
                    ImageRecord.width, ImageRecord.height,
                    ImageRecord.primary_post_id, ImageRecord.effective_date,
                ).where(
                    ImageRecord.artist_id.isnot(None),
                    ImageRecord.primary_post_id.isnot(None),
                    ImageRecord.phash.isnot(None),
                    ImageRecord.mime.like("image/%"),
                )
            )
        ).all()
        by_artist: dict[int, list[Candidate]] = defaultdict(list)
        for artist_id, iid, phash, w, h, post_id, date in rows:
            bits = hash_bits(phash)
            if bits is None or len(phash) != 64:
                continue
            by_artist[artist_id].append(Candidate(iid, bits, w, h, post_id, date))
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
