"""Cursor-paginated artists directory.

Mirrors TagDirectoryService surface-for-surface, but backed by
Artist + Source + ImageRecord.artist_id (the authoritative
attribution). Pure read-surface; no writes.

Cursor wire format is identical to tag_directory_service: base64 of
"<name>|<id>". The _encode/_decode helpers are copied (not imported)
to keep the two services decoupled.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artist, ArtistVisit, ImageRecord, Source
from . import artist_profile, visibility
from .gallery_service import thumbnail_url

_SEP = "|"
_PREVIEW_COUNT = 3


def _encode(name: str, artist_id: int) -> str:
    return base64.urlsafe_b64encode(f"{name}{_SEP}{artist_id}".encode()).decode()


def _decode(cursor: str) -> tuple[str, int]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        name, aid = raw.rsplit(_SEP, 1)
        return name, int(aid)
    except Exception as exc:
        raise ValueError(f"invalid cursor: {cursor!r}") from exc


@dataclass(frozen=True)
class DirectoryPage:
    cards: list[dict]
    next_cursor: str | None


class ArtistDirectoryService:
    """`viewer` is whose directory it is (services/visibility.py): an account
    that doesn't curate gets only the artists with a picture it can see, and
    counts and previews of those pictures alone. None is the whole library."""

    def __init__(self, session: AsyncSession, viewer: int | None = None):
        self.session = session
        self.viewer = viewer

    async def list_artists(
        self,
        *,
        q: str | None,
        platform: str | None,
        cursor: str | None,
        limit: int = 60,
    ) -> DirectoryPage:
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")

        count_col = func.count(ImageRecord.id).label("image_count")
        # Unseen = images imported since the artist's last_viewed_at.
        # NULL last_viewed_at (artist created before alembic 0034 seed
        # or before find_or_create autoseed) defensively counts as
        # "never visited" → all images unseen. Single grouped query, no
        # N+1.
        unseen_col = func.count(
            case(
                (
                    or_(
                        ArtistVisit.last_viewed_at.is_(None),
                        ImageRecord.created_at > ArtistVisit.last_viewed_at,
                    ),
                    ImageRecord.id,
                ),
                else_=None,
            )
        ).label("unseen_count")
        joined = ImageRecord.artist_id == Artist.id
        if self.viewer is not None:
            joined = and_(joined, visibility.image_visible(self.viewer))
        stmt = (
            select(Artist, count_col, unseen_col)
            .outerjoin(ImageRecord, joined)
            .outerjoin(ArtistVisit, ArtistVisit.artist_id == Artist.id)
            .group_by(Artist.id)
        )
        if self.viewer is not None:
            stmt = stmt.having(count_col > 0)
        if q:
            stmt = stmt.where(Artist.name.ilike(f"%{q}%"))
        if platform is not None:
            # Correlated EXISTS — NOT a JOIN. A JOIN to Source duplicates
            # the artist row when the artist has multiple sources on this
            # platform, breaking the keyset cursor and image_count.
            stmt = stmt.where(
                exists().where(
                    and_(
                        Source.artist_id == Artist.id,
                        Source.platform == platform,
                    )
                )
            )
        # A viewer's directory lists the owner's own work first, then the
        # rest, each by name. Its cursor's name carries the own-work flag as
        # a leading "1" or "0".
        own_first = self.viewer is not None
        if cursor:
            c_name, c_id = _decode(cursor)
            c_own = False
            if own_first:
                c_own, c_name = c_name[:1] == "1", c_name[1:]
            after = or_(
                Artist.name > c_name,
                and_(Artist.name == c_name, Artist.id > c_id),
            )
            if own_first:
                # Further on within the cursor's group, or (from the own-work
                # group) anywhere in the rest.
                after = and_(Artist.own_work.is_(c_own), after)
                if c_own:
                    after = or_(after, Artist.own_work.is_(False))
            stmt = stmt.where(after)
        order = (Artist.name.asc(), Artist.id.asc())
        if own_first:
            order = (Artist.own_work.desc(), *order)
        stmt = stmt.order_by(*order).limit(limit + 1)
        rows = (await self.session.execute(stmt)).all()

        next_cursor: str | None = None
        if len(rows) > limit:
            last_artist = rows[limit - 1][0]
            key = last_artist.name
            if own_first:
                key = ("1" if last_artist.own_work else "0") + key
            next_cursor = _encode(key, last_artist.id)
            rows = rows[:limit]

        artist_ids = [a.id for a, _, _ in rows]
        previews = await self._previews(artist_ids)
        avatars = await artist_profile.avatar_urls(
            self.session, [(a.id, a.slug, a.avatar_image_id) for a, _, _ in rows], self.viewer,
        )

        cards = [
            {
                "id": artist.id,
                "name": artist.name,
                "slug": artist.slug,
                "image_count": int(image_count),
                "unseen_count": int(unseen_count),
                "preview_thumbnails": previews.get(artist.id, []),
                "avatar_url": avatars.get(artist.id),
                "own_work": artist.own_work,
            }
            for artist, image_count, unseen_count in rows
        ]
        return DirectoryPage(cards=cards, next_cursor=next_cursor)

    async def _previews(self, artist_ids: list[int]) -> dict[int, list[str]]:
        """artist_id -> [thumbnail_url, ...up to _PREVIEW_COUNT].

        Window function ranks ImageRecord rows per artist by id DESC
        (newest first) and slices to the top _PREVIEW_COUNT in one query.
        """
        if not artist_ids:
            return {}
        rn = func.row_number().over(
            partition_by=ImageRecord.artist_id,
            order_by=ImageRecord.id.desc(),
        ).label("rn")
        sub = (
            select(
                ImageRecord.artist_id.label("artist_id"),
                ImageRecord.sha256.label("sha256"),
                ImageRecord.mime.label("mime"),
                ImageRecord.thumbnail_path.label("thumbnail_path"),
                rn,
            )
            .where(ImageRecord.artist_id.in_(artist_ids))
        )
        sub = visibility.scope(sub, self.viewer).subquery()
        stmt = (
            select(
                sub.c.artist_id, sub.c.sha256, sub.c.mime, sub.c.thumbnail_path,
            )
            .where(sub.c.rn <= _PREVIEW_COUNT)
            .order_by(sub.c.artist_id, sub.c.rn)
        )
        out: dict[int, list[str]] = {}
        for aid, sha, mime, tp in (await self.session.execute(stmt)).all():
            out.setdefault(aid, []).append(thumbnail_url(tp, sha, mime))
        return out
