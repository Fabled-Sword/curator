"""Artist overview + paged images.

Images are linked to an artist through the provenance chain
Source(artist_id) -> ImageProvenance(source_id) -> ImageRecord. DISTINCT
guards against an image having several provenance rows for one artist.
Dates come from Post.post_date via ImageProvenance.post_id.
"""

from dataclasses import dataclass

from sqlalchemy import and_, case, exists, func, or_, select, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Artist,
    ArtistVisit,
    ImageProvenance,
    ImageRecord,
    Post,
    Source,
    Tag,
)
from ..models.tag import image_tag
from ..utils.slug import slugify
from . import artist_profile, visibility
from .db_helpers import get_or_create
from .gallery_service import WITHOUT_EMBEDDING, thumbnail_url
from .pagination import decode_cursor, encode_cursor


@dataclass(frozen=True)
class ArtistImagesPage:
    images: list[dict]
    next_cursor: str | None


class ArtistService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _artist_by_slug(self, slug: str) -> Artist | None:
        return (
            await self.session.execute(
                select(Artist).where(Artist.slug == slug)
            )
        ).scalar_one_or_none()

    async def overview(self, slug: str, viewer: int | None = None) -> dict | None:
        """The artist page's header: counts, dates, top tags, sources and
        activity. For `viewer` (services/visibility.py) every figure counts
        only the pictures it can see, an artist with none of them is None
        (404), and the visit isn't recorded: "new since last visit" is the
        editors' marker."""
        artist = await self._artist_by_slug(slug)
        if artist is None:
            return None
        aid = artist.id
        seen = true() if viewer is None else visibility.image_visible(viewer)

        img_join = (
            select(ImageRecord.id).where(ImageRecord.artist_id == aid, seen)
        )
        image_count = (
            await self.session.execute(
                select(func.count(ImageRecord.id))
                .where(ImageRecord.artist_id == aid, seen)
            )
        ).scalar_one()
        if viewer is not None and not image_count:
            return None

        # Posts under this artist that have at least one image attached.
        # Use Post.artist_id (alembic 0030) for the artist filter; keep
        # the ImageProvenance JOIN so date bounds reflect only image-
        # bearing posts (matches the original semantic). NULL-source
        # posts now surface too.
        date_row = (
            await self.session.execute(
                select(func.min(Post.post_date), func.max(Post.post_date))
                .select_from(Post)
                .join(ImageProvenance, ImageProvenance.post_id == Post.id)
                .join(ImageRecord, ImageRecord.id == ImageProvenance.image_record_id)
                .where(Post.artist_id == aid, seen)
            )
        ).first()
        dmin, dmax = date_row if date_row else (None, None)

        cooccurring = (
            await self.session.execute(
                select(
                    Tag.id, Tag.name, Tag.kind,
                    func.count(image_tag.c.image_record_id).label("cnt"),
                )
                .select_from(Tag)
                .join(image_tag, image_tag.c.tag_id == Tag.id)
                .where(image_tag.c.image_record_id.in_(img_join))
                .group_by(Tag.id, Tag.name, Tag.kind)
                .order_by(func.count(image_tag.c.image_record_id).desc())
                .limit(20)
            )
        ).all()

        sources = (
            await self.session.execute(
                select(
                    Source.id, Source.platform, Source.url,
                    func.count(func.distinct(ImageRecord.id)).label("cnt"),
                )
                .select_from(Source)
                .outerjoin(ImageProvenance, ImageProvenance.source_id == Source.id)
                .outerjoin(ImageRecord, and_(
                    ImageRecord.id == ImageProvenance.image_record_id, seen,
                ))
                .where(Source.artist_id == aid)
                .group_by(Source.id, Source.platform, Source.url)
                .order_by(Source.id)
            )
        ).all()

        # Same Post.artist_id direct filter — counts NULL-source posts too.
        month = func.date_trunc("month", Post.post_date).label("m")
        activity = (
            await self.session.execute(
                select(month, func.count(func.distinct(ImageProvenance.image_record_id)))
                .select_from(Post)
                .join(ImageProvenance, ImageProvenance.post_id == Post.id)
                .join(ImageRecord, ImageRecord.id == ImageProvenance.image_record_id)
                .where(and_(Post.artist_id == aid, Post.post_date.isnot(None)), seen)
                .group_by(month)
                .order_by(month)
            )
        ).all()

        posts = select(func.count(func.distinct(Post.id))).where(Post.artist_id == aid)
        if viewer is not None:
            posts = (
                posts.join(ImageProvenance, ImageProvenance.post_id == Post.id)
                .join(ImageRecord, ImageRecord.id == ImageProvenance.image_record_id)
                .where(seen)
            )
        post_count = (await self.session.execute(posts)).scalar_one()

        # Mark this artist as "visited now"; the returned count is what
        # the operator should see in the banner ("N new since last
        # visit"). Done LAST so the read aggregates above all see the
        # pre-visit state (cosmetic — none depend on visit data).
        unseen_at_visit = (
            await self._mark_visited_returning_unseen(aid) if viewer is None else 0
        )

        # A viewer reaching here sees at least one of the artist's pictures.
        shown_profile = await artist_profile.profile(self.session, artist, viewer, seen=True)

        return {
            "id": artist.id,
            "name": artist.name,
            "slug": artist.slug,
            "profile": shown_profile,
            "image_count": int(image_count),
            "post_count": int(post_count),
            "unseen_count_at_visit": unseen_at_visit,
            "date_range": {
                "min": dmin.isoformat() if dmin else None,
                "max": dmax.isoformat() if dmax else None,
            },
            "cooccurring_tags": [
                {
                    "id": tid,
                    "name": name,
                    "kind": kind.value if hasattr(kind, "value") else kind,
                    "count": int(cnt),
                }
                for tid, name, kind, cnt in cooccurring
            ],
            "sources": [
                {
                    "id": sid,
                    "platform": platform,
                    "url": url,
                    "image_count": int(cnt),
                }
                for sid, platform, url, cnt in sources
            ],
            "activity": [
                {"month": m.isoformat(), "count": int(cnt)}
                for m, cnt in activity
            ],
        }

    async def _mark_visited_returning_unseen(self, artist_id: int) -> int:
        """Read pre-visit `last_viewed_at`, count images added since,
        then upsert `last_viewed_at = NOW()`. Returns the count BEFORE
        the upsert so the banner has data to render.

        Postgres UPSERT (`ON CONFLICT DO UPDATE`) keeps the write
        atomic — no SELECT-then-INSERT race per
        `reference_scalar_one_or_none_duplicates`.
        """
        prev = (
            await self.session.execute(
                select(ArtistVisit.last_viewed_at).where(
                    ArtistVisit.artist_id == artist_id
                )
            )
        ).scalar_one_or_none()

        count_stmt = select(func.count(ImageRecord.id)).where(
            ImageRecord.artist_id == artist_id
        )
        if prev is not None:
            count_stmt = count_stmt.where(ImageRecord.created_at > prev)
        unseen = (await self.session.execute(count_stmt)).scalar_one()

        upsert = pg_insert(ArtistVisit.__table__).values(artist_id=artist_id)
        upsert = upsert.on_conflict_do_update(
            index_elements=["artist_id"],
            set_={"last_viewed_at": func.now()},
        )
        await self.session.execute(upsert)
        await self.session.commit()
        return int(unseen)

    async def images(
        self, slug: str, cursor: str | None, limit: int = 60, viewer: int | None = None,
    ) -> ArtistImagesPage | None:
        """A page of the artist's pictures, newest first; for `viewer`, only
        those it can see (services/visibility.py)."""
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        artist = await self._artist_by_slug(slug)
        if artist is None:
            return None

        # Dedupe via IN-subquery rather than JOIN + DISTINCT: an image can
        # have several provenance rows for one artist, and SELECT DISTINCT
        # over ImageRecord fails in Postgres because its json columns have
        # no equality operator.
        stmt = visibility.scope(select(ImageRecord).options(WITHOUT_EMBEDDING).where(
            ImageRecord.artist_id == artist.id
        ), viewer)
        if cursor:
            cur_ts, cur_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    ImageRecord.created_at < cur_ts,
                    and_(ImageRecord.created_at == cur_ts, ImageRecord.id < cur_id),
                )
            )
        stmt = stmt.order_by(
            ImageRecord.created_at.desc(), ImageRecord.id.desc()
        ).limit(limit + 1)
        rows = (await self.session.execute(stmt)).scalars().all()

        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            next_cursor = encode_cursor(last.created_at, last.id)
            rows = rows[:limit]

        return ArtistImagesPage(
            images=[
                {
                    "id": r.id,
                    "sha256": r.sha256,
                    "mime": r.mime,
                    "width": r.width,
                    "height": r.height,
                    "thumbnail_url": thumbnail_url(r.thumbnail_path, r.sha256, r.mime),
                    # A viewer is never given one, so the flag only tells an
                    # editor (the profile's picture picker greys these out).
                    "kept_from_viewers": r.kept_from_viewers,
                }
                for r in rows
            ],
            next_cursor=next_cursor,
        )

    async def find_or_create(self, name: str) -> tuple[Artist, bool]:
        """Return (artist, created). Slug-keyed; idempotent under races via the
        shared race-safe db_helpers.get_or_create (savepoint + IntegrityError
        recovery). A new artist also seeds an ArtistVisit so the directory's
        `+N new` badge starts at 0.
        """
        cleaned = (name or "").strip()
        if not cleaned:
            raise ValueError("artist name must not be empty")
        slug = slugify(cleaned)

        select_existing = select(Artist).where(Artist.slug == slug)

        async def _create() -> Artist:
            artist = Artist(name=cleaned, slug=slug)
            self.session.add(artist)
            await self.session.flush()
            # New artist starts "caught up" — seed ArtistVisit so the
            # directory's `+N new` badge stays at 0 until real new
            # content arrives. Without this, the unseen-count query
            # treats NULL last_viewed_at as "never visited" and would
            # count every image imported in the same session.
            self.session.add(ArtistVisit(artist_id=artist.id))
            await self.session.flush()
            return artist

        artist, created = await get_or_create(
            self.session, select_existing, _create
        )
        if created:
            await self.session.commit()
        return artist, created

    async def rename(self, artist_id: int, name: str) -> Artist | None:
        """Change the display NAME only. The slug — and every on-disk path
        keyed off it — is IMMUTABLE, so a rename never moves files or risks a path
        collision. Name is free text and NON-unique (migration 0077). Returns the
        updated Artist, None if not found; raises ValueError on empty name."""
        cleaned = (name or "").strip()
        if not cleaned:
            raise ValueError("artist name must not be empty")
        artist = (await self.session.execute(
            select(Artist).where(Artist.id == artist_id)
        )).scalar_one_or_none()
        if artist is None:
            return None
        artist.name = cleaned
        await self.session.commit()
        return artist

    async def all_names(self, viewer: int | None = None) -> list[tuple[int, str, str]]:
        """Every artist as (id, name, slug), alphabetical; for `viewer`, only
        those with a picture it can see (services/visibility.py).

        For pickers that should show a full list before anything is typed (the
        Latest feed's artist filter). Three columns and no joins, so it stays
        cheap on a library of thousands of artists.
        """
        stmt = select(Artist.id, Artist.name, Artist.slug).order_by(func.lower(Artist.name))
        rows = (await self.session.execute(_with_a_seen_picture(stmt, viewer))).all()
        return [(r.id, r.name, r.slug) for r in rows]

    async def autocomplete(
        self, prefix: str, limit: int = 20, viewer: int | None = None,
    ) -> list[Artist]:
        """Artists whose name matches `prefix`, best match first; for
        `viewer`, only those with a picture it can see."""
        cleaned = (prefix or "").strip()
        if not cleaned:
            return []
        low = cleaned.lower()
        like = f"%{low}%"
        prefix_like = f"{low}%"
        # Spacing- and punctuation-insensitive too, so "Kasuga Minori" finds
        # "KasugaMinori" and "tovi_art" finds "Tovi Art" — the same creator is
        # spelled differently on every platform, and the browser extension's
        # Add panel matches a Discord server name against these.
        # [[:alnum:]] keeps non-Latin letters; a query with none (all
        # punctuation) skips this arm rather than matching every artist.
        squashed = "".join(ch for ch in low if ch.isalnum())
        name_squashed = func.regexp_replace(func.lower(Artist.name), "[^[:alnum:]]", "", "g")
        matches = [func.lower(Artist.name).like(like)]
        if squashed:
            matches.append(name_squashed.like(f"%{squashed}%"))
        # Rank: exact (0) < exact ignoring spacing (1) < prefix (2) <
        # substring (3) < substring ignoring spacing (4).
        rank = case(
            (func.lower(Artist.name) == low, 0),
            (name_squashed == squashed, 1),
            (func.lower(Artist.name).like(prefix_like), 2),
            (func.lower(Artist.name).like(like), 3),
            else_=4,
        ).label("rank")
        rows = (await self.session.execute(_with_a_seen_picture(
            select(Artist, rank)
            .where(or_(*matches))
            .order_by(rank, Artist.name.asc())
            .limit(limit),
            viewer,
        ))).all()
        return [a for a, _ in rows]


def _with_a_seen_picture(stmt, viewer: int | None):
    """`stmt` (over Artist) kept to artists with a picture `viewer` can see;
    unchanged for None."""
    if viewer is None:
        return stmt
    return stmt.where(exists().where(
        ImageRecord.artist_id == Artist.id, visibility.image_visible(viewer),
    ))
