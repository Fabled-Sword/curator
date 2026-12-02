"""Random-sample query for the showcase.

Uses the tsm_system_rows TABLESAMPLE method (migration 0004) instead of
ORDER BY random(): sampling cost scales with the sample size, not the table,
so it stays fast as the collection grows. SYSTEM_ROWS(n) returns up to n
rows; an empty table yields none.
"""

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ImageRecord
from . import visibility
from .gallery_service import thumbnail_url


class ShowcaseService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def random_sample(self, limit: int = 60, viewer: int | None = None) -> list[dict]:
        """Up to `limit` random pictures; for `viewer`, only those it can see
        (services/visibility.py). A viewer's sample is drawn from what is
        released to it, not from a table sample that is then filtered, which
        would leave a sparse release with an empty showcase."""
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        if viewer is not None:
            rows = (await self.session.execute(visibility.scope(select(
                ImageRecord.id, ImageRecord.sha256, ImageRecord.mime,
                ImageRecord.width, ImageRecord.height, ImageRecord.thumbnail_path,
            ), viewer).order_by(func.random()).limit(limit))).all()
            return [_card(r) for r in rows]
        # Over-sample then random-order: SYSTEM_ROWS reads CONTIGUOUS rows
        # from each sampled page, so sequentially-imported near-duplicates
        # (multi-image posts, variant sets) come back adjacent and cluster in the
        # showcase ("three near-identical in a row"). Sampling a multiple of
        # `limit` spans more pages, and ORDER BY random() before taking `limit`
        # breaks the physical adjacency — far better spread, still cheap
        # (random() over a few hundred rows, not the whole table).
        oversample = min(limit * 5, 1000)
        # Named columns, never SELECT *: the inner query materialises every
        # sampled row for the sort, and with the 1152-float embedding along
        # that took 600-1500 ms against 2 ms without it.
        rows = (
            await self.session.execute(
                text(
                    "SELECT id, sha256, mime, width, height, thumbnail_path FROM ("
                    "  SELECT id, sha256, mime, width, height, thumbnail_path"
                    "  FROM image_record TABLESAMPLE SYSTEM_ROWS(:o)"
                    ") sub ORDER BY random() LIMIT :n"
                ).bindparams(o=oversample, n=limit)
            )
        ).all()
        return [_card(r) for r in rows]


def _card(r) -> dict:
    return {
        "id": r.id,
        "sha256": r.sha256,
        "mime": r.mime,
        "width": r.width,
        "height": r.height,
        "thumbnail_url": thumbnail_url(r.thumbnail_path, r.sha256, r.mime),
    }
