"""Series that set themselves up.

`scan` reads every artist's post titles, groups them with `group_titles`, and
keeps the groups as proposals:

- **pending** — waiting for the operator: refreshed on every scan with the
  posts that are not yet in any series, and removed once fewer than two such
  posts are left;
- **accepted** — a series: a new post with the same name joins it on its own
  (or, with auto-join off, waits in the suggestion queue as a continuation);
- **dismissed** — not a series, and not proposed again.

`accept` makes the series: one series tag, the posts' pictures as its pages in
reading order, and a chapter divider wherever the chapter number changes.
"""

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artist, ImageRecord, Post, SeriesChapter, Tag, TagKind
from ..models.series_page import SeriesPage
from ..models.series_proposal import SeriesProposal
from ..models.series_suggestion import SeriesSuggestion
from .gallery_service import thumbnail_url
from .series_detect import PostTitle, group_titles, title_key
from .series_service import SeriesError, SeriesService


class SeriesProposalService:
    def __init__(self, session: AsyncSession):
        self.session = session

    # ---- reading the library ----------------------------------------------

    async def _titled_posts(self) -> dict[int, list[PostTitle]]:
        """Every titled post that has pictures, by artist."""
        rows = (
            await self.session.execute(
                select(Post.id, Post.artist_id, Post.post_title, Post.post_date)
                .where(and_(
                    Post.post_title.isnot(None), Post.post_title != "",
                    select(ImageRecord.id)
                    .where(ImageRecord.primary_post_id == Post.id)
                    .exists(),
                ))
            )
        ).all()
        out: dict[int, list[PostTitle]] = {}
        for pid, aid, title, date in rows:
            out.setdefault(aid, []).append(PostTitle(pid, title, date))
        return out

    async def _posts_in_a_series(self) -> set[int]:
        rows = (
            await self.session.execute(
                select(ImageRecord.primary_post_id)
                .join(SeriesPage, SeriesPage.image_id == ImageRecord.id)
                .where(ImageRecord.primary_post_id.isnot(None))
                .distinct()
            )
        ).scalars().all()
        return set(rows)

    async def _images_of(self, post_ids: list[int]) -> dict[int, list[int]]:
        """Each post's pictures in capture order."""
        if not post_ids:
            return {}
        rows = (
            await self.session.execute(
                select(ImageRecord.primary_post_id, ImageRecord.id)
                .where(ImageRecord.primary_post_id.in_(post_ids))
                .order_by(ImageRecord.id.asc())
            )
        ).all()
        out: dict[int, list[int]] = {pid: [] for pid in post_ids}
        for pid, iid in rows:
            out[pid].append(iid)
        return out

    # ---- scan --------------------------------------------------------------

    async def scan(self, *, autojoin: bool = True) -> dict:
        """Refresh every artist's proposals and let new posts join their
        accepted series. Safe to run at any time and as often as wanted."""
        posts_by_artist = await self._titled_posts()
        in_series = await self._posts_in_a_series()
        existing = {
            (p.artist_id, p.key): p
            for p in (await self.session.execute(select(SeriesProposal))).scalars()
        }
        summary = {"proposed": 0, "refreshed": 0, "removed": 0, "joined": 0, "queued": 0}
        seen: set[tuple[int, str]] = set()

        for artist_id, posts in posts_by_artist.items():
            for group in group_titles(posts):
                ident = (artist_id, group.key)
                seen.add(ident)
                prop = existing.get(ident)
                if prop is not None and prop.status == "dismissed":
                    continue
                if prop is not None and prop.status == "accepted":
                    taken = set(prop.post_ids or [])
                    new = [p for p in group.post_ids
                           if p not in taken and p not in in_series]
                    if new and prop.series_tag_id is not None:
                        n = await self._join(prop, new, group.places, autojoin)
                        summary["joined" if autojoin else "queued"] += n
                    continue
                free = [p for p in group.post_ids if p not in in_series]
                free_places = {group.places[p] for p in free} - {(None, None)}
                if len(free) < 2 or len(free_places) < 2:
                    if prop is not None:
                        await self.session.delete(prop)
                        summary["removed"] += 1
                    continue
                if prop is None:
                    self.session.add(SeriesProposal(
                        artist_id=artist_id, key=group.key, name=group.name,
                        post_ids=free, score=group.score, status="pending",
                    ))
                    summary["proposed"] += 1
                elif (prop.post_ids, prop.score, prop.name) != (free, group.score, group.name):
                    prop.post_ids, prop.score, prop.name = free, group.score, group.name
                    summary["refreshed"] += 1

        # A pending proposal whose posts were renamed or deleted.
        for ident, prop in existing.items():
            if ident not in seen and prop.status == "pending":
                await self.session.delete(prop)
                summary["removed"] += 1
        await self.session.flush()
        return summary

    async def _join(self, prop: SeriesProposal, post_ids: list[int],
                    places: dict, autojoin: bool) -> int:
        """New posts named like an accepted series: appended to it, or put in
        the suggestion queue when auto-join is off."""
        if not autojoin:
            for pid in post_ids:
                await self.session.execute(
                    pg_insert(SeriesSuggestion)
                    .values(post_id=pid, series_tag_id=prop.series_tag_id, score=1.0,
                            signals={"title": 1.0, "artist": 1.0}, status="pending")
                    .on_conflict_do_nothing(constraint="uq_series_suggestion_post_series")
                )
            prop.post_ids = [*prop.post_ids, *post_ids]
            return len(post_ids)
        images = await self._images_of(post_ids)
        series = SeriesService(self.session)
        for pid in post_ids:
            if images[pid]:
                await series.add_images(prop.series_tag_id, images[pid])
                await self._divide(prop.series_tag_id, images[pid][0],
                                   places.get(pid, (None, None))[0])
        prop.post_ids = [*prop.post_ids, *post_ids]
        return len(post_ids)

    async def _divide(self, series_tag_id: int, image_id: int, chapter: int | None):
        """A chapter divider before `image_id` when the series has none for
        this chapter yet."""
        if chapter is None:
            return
        has = await self.session.scalar(
            select(func.count()).select_from(SeriesChapter).where(and_(
                SeriesChapter.series_tag_id == series_tag_id,
                SeriesChapter.stated_part == chapter,
            ))
        )
        if not has:
            await SeriesService(self.session).create_divider(
                series_tag_id, image_id, title=f"Chapter {chapter}", stated_part=chapter,
            )

    # ---- the review queue ------------------------------------------------

    async def list_pending(self, artist_id: int | None = None) -> list[dict]:
        q = (
            select(SeriesProposal, Artist.name, Artist.slug)
            .join(Artist, Artist.id == SeriesProposal.artist_id)
            .where(SeriesProposal.status == "pending")
            .order_by(SeriesProposal.score.desc(), SeriesProposal.id.asc())
        )
        if artist_id is not None:
            q = q.where(SeriesProposal.artist_id == artist_id)
        rows = (await self.session.execute(q)).all()
        post_ids = sorted({pid for prop, _, _ in rows for pid in prop.post_ids})
        posts = {}
        if post_ids:
            posts = {
                p.id: p for p in (
                    await self.session.execute(
                        select(Post.id, Post.post_title, Post.post_date)
                        .where(Post.id.in_(post_ids))
                    )
                ).all()
            }
        covers, counts = await self._covers(post_ids)
        out = []
        for prop, artist_name, artist_slug in rows:
            items = []
            for pid in prop.post_ids:
                p = posts.get(pid)
                if p is None:
                    continue
                tk = title_key(p.post_title)
                items.append({
                    "post_id": pid,
                    "title": p.post_title,
                    "date": p.post_date.isoformat() if p.post_date else None,
                    "chapter": tk.chapter if tk else None,
                    "number": tk.number if tk else None,
                    "image_count": counts.get(pid, 0),
                    "thumbnail_url": covers.get(pid),
                })
            out.append({
                "id": prop.id,
                "name": prop.name,
                "score": prop.score,
                "artist_id": prop.artist_id,
                "artist_name": artist_name,
                "artist_slug": artist_slug,
                "posts": items,
                "image_count": sum(i["image_count"] for i in items),
            })
        return out

    async def _covers(self, post_ids: list[int]) -> tuple[dict, dict]:
        """Each post's first picture's thumbnail, and its picture count."""
        if not post_ids:
            return {}, {}
        first = (
            select(ImageRecord.primary_post_id.label("pid"),
                   func.min(ImageRecord.id).label("iid"),
                   func.count(ImageRecord.id).label("n"))
            .where(ImageRecord.primary_post_id.in_(post_ids))
            .group_by(ImageRecord.primary_post_id)
            .subquery()
        )
        rows = (
            await self.session.execute(
                select(first.c.pid, first.c.n, ImageRecord.thumbnail_path,
                       ImageRecord.sha256, ImageRecord.mime)
                .join(ImageRecord, ImageRecord.id == first.c.iid)
            )
        ).all()
        covers = {r.pid: thumbnail_url(r.thumbnail_path, r.sha256, r.mime) for r in rows}
        return covers, {r.pid: r.n for r in rows}

    async def _series_name(self, artist_id: int, name: str) -> str:
        """`name`, or `name (artist)` when a series of that name already holds
        another artist's pages, so two artists' "Sketchbook" stay apart."""
        tag = await self.session.scalar(
            select(Tag).where(and_(Tag.name == name, Tag.kind == TagKind.series))
        )
        if tag is None:
            return name
        other = await self.session.scalar(
            select(func.count()).select_from(SeriesPage)
            .join(ImageRecord, ImageRecord.id == SeriesPage.image_id)
            .where(and_(SeriesPage.series_tag_id == tag.id,
                        ImageRecord.artist_id != artist_id))
        )
        if not other:
            return name
        artist = await self.session.get(Artist, artist_id)
        return f"{name} ({artist.name})"[:200]

    async def accept(self, proposal_id: int, *, name: str | None = None,
                     post_ids: list[int] | None = None) -> dict:
        """Make the proposal a series. `name` renames it; `post_ids` picks and
        orders the posts, from those the proposal holds."""
        from .tag_service import TagService

        prop = await self.session.get(SeriesProposal, proposal_id)
        if prop is None:
            raise SeriesError(f"proposal {proposal_id} not found")
        if prop.status != "pending":
            raise SeriesError(f"proposal {proposal_id} is already {prop.status}")
        chosen = list(prop.post_ids) if post_ids is None else [
            p for p in dict.fromkeys(post_ids) if p in set(prop.post_ids)
        ]
        if not chosen:
            raise SeriesError("choose at least one post for the series")
        name = (name or prop.name).strip()[:200]
        if not name:
            raise SeriesError("a series needs a name")
        in_series = await self._posts_in_a_series()
        chosen = [p for p in chosen if p not in in_series]
        if not chosen:
            raise SeriesError("every chosen post is already in a series")

        name = await self._series_name(prop.artist_id, name)
        tag = await TagService(self.session).find_or_create(name, TagKind.series)
        images = await self._images_of(chosen)
        titles = dict(
            (await self.session.execute(
                select(Post.id, Post.post_title).where(Post.id.in_(chosen))
            )).all()
        )
        series = SeriesService(self.session)
        pages = 0
        for pid in chosen:
            if not images[pid]:
                continue
            pages += await series.add_images(tag.id, images[pid])
            tk = title_key(titles.get(pid))
            await self._divide(tag.id, images[pid][0], tk.chapter if tk else None)

        prop.status = "accepted"
        prop.series_tag_id = tag.id
        prop.name = name
        # The posts left out count as handled too, so a later scan does not
        # add them to the series behind the operator's back.
        prop.post_ids = [*chosen, *(p for p in prop.post_ids if p not in set(chosen))]
        await self.session.flush()
        return {"series_tag_id": tag.id, "name": tag.name, "pages": pages,
                "posts": len(chosen)}

    async def dismiss(self, proposal_id: int) -> None:
        prop = await self.session.get(SeriesProposal, proposal_id)
        if prop is None:
            raise SeriesError(f"proposal {proposal_id} not found")
        if prop.status == "pending":
            prop.status = "dismissed"
            await self.session.flush()

    async def dismiss_artist(self, artist_id: int) -> int:
        """Dismiss every pending proposal for one artist."""
        props = (
            await self.session.execute(
                select(SeriesProposal).where(and_(
                    SeriesProposal.artist_id == artist_id,
                    SeriesProposal.status == "pending",
                ))
            )
        ).scalars().all()
        for prop in props:
            prop.status = "dismissed"
        await self.session.flush()
        return len(props)
