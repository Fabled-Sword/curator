"""Series = a series-kind Tag + ONE flat, series-global ordered run of pages,
with optional cosmetic chapter DIVIDERS over it.

Reading order is series_page.page_number alone (rewritten 1..N wholesale on any
reorder; page_number is not unique, so a reorder never transiently collides). A
chapter is NOT a container — it is a labeled divider anchored to the page that
begins it (series_chapter.anchor_page_id); a page's chapter is derived as the
nearest preceding divider. An image lives in at most one series
(series_page.image_id is UNIQUE).

All mutations are Core/set-based and run in the request transaction.
"""

from sqlalchemy import and_, case, func, literal, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artist, ImageRecord, ImportSettings, Post, Tag, TagKind
from ..models.series_chapter import SeriesChapter
from ..models.series_page import SeriesPage
from ..models.series_progress import SeriesProgress
from . import visibility
from .gallery_service import image_url, thumbnail_url
from .page_number_parser import parse_page_range


class SeriesError(ValueError):
    """Series validation failure. The API maps 'not a series'/'not found'
    to 404 and everything else to 400."""


class SeriesService:
    """`viewer` is whose view a read is (services/visibility.py): an account
    that doesn't curate sees only the pages it can see, and the series list
    only the series with one. None is the whole library. Changes to a series
    are an editor's and ignore it."""

    def __init__(self, session: AsyncSession, viewer: int | None = None):
        self.session = session
        self.viewer = viewer

    def _seen(self):
        """A clause on ImageRecord: the page's picture is one the reader sees."""
        return visibility.seen(self.viewer)

    # ---- guards / helpers -------------------------------------------------

    async def _require_series(self, series_tag_id: int) -> Tag:
        tag = await self.session.get(Tag, series_tag_id)
        if tag is None:
            raise SeriesError(f"Tag {series_tag_id} not found")
        if tag.kind != TagKind.series:
            raise SeriesError(f"Tag {series_tag_id} is not a series")
        return tag

    @staticmethod
    def _clean_ids(ids: list[int]) -> list[int]:
        if not ids:
            raise SeriesError("ids must be a non-empty list")
        if len(ids) > 500:
            raise SeriesError("selection too large (max 500)")
        seen: set[int] = set()
        out: list[int] = []
        for x in ids:
            if x not in seen:
                seen.add(x)
                out.append(int(x))
        return out

    async def _page_order(self, series_tag_id: int) -> list[int]:
        """The series' PLACED image_ids in reading order (series-global
        page_number). Pending (staged) pages are excluded — they have no order
        yet."""
        rows = (
            await self.session.execute(
                select(SeriesPage.image_id)
                .where(
                    and_(
                        SeriesPage.series_tag_id == series_tag_id,
                        SeriesPage.status == "placed",
                    )
                )
                .order_by(
                    SeriesPage.page_number.asc().nulls_last(),
                    SeriesPage.id.asc(),
                )
            )
        ).scalars().all()
        return list(rows)

    async def _page_id_for(self, series_tag_id: int, image_id: int) -> int:
        """series_page.id for an image in the series (raises if not a member)."""
        pid = await self.session.scalar(
            select(SeriesPage.id).where(
                and_(
                    SeriesPage.series_tag_id == series_tag_id,
                    SeriesPage.image_id == image_id,
                )
            )
        )
        if pid is None:
            raise SeriesError(f"image {image_id} is not in this series")
        return pid

    async def _require_divider(self, series_tag_id: int, divider_id: int):
        row = (
            await self.session.execute(
                select(SeriesChapter).where(
                    and_(
                        SeriesChapter.id == divider_id,
                        SeriesChapter.series_tag_id == series_tag_id,
                    )
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise SeriesError(
                f"chapter {divider_id} is not in series {series_tag_id}"
            )
        return row

    # ---- read -------------------------------------------------------------

    @staticmethod
    def _part_gaps(dividers: list[dict]) -> list[dict]:
        """Missing-Part hints between consecutive dividers whose stated_part
        numbers jump by more than 1 (e.g. Part 1 then Part 3). Only dividers
        that carry a stated_part participate."""
        out: list[dict] = []
        prev = None
        for d in dividers:
            cur = d["stated_part"]
            if cur is None:
                continue
            if prev is not None and cur > prev["stated_part"] + 1:
                out.append(
                    {
                        "after_divider_id": prev["id"],
                        "start": prev["stated_part"] + 1,
                        "end": cur - 1,
                    }
                )
            prev = d
        return out

    @staticmethod
    def _page_gaps(pages: list[dict]) -> list[dict]:
        """Missing-number gaps between consecutive NUMBERED placed pages — one
        entry per gap (e.g. pages 2 then 5 → one gap 3–4). The UI renders each as
        a single block whose edges accept a dropped page. Unnumbered pages (at
        the tail) don't participate."""
        out: list[dict] = []
        prev = None
        for p in pages:
            n = p["page_number"]
            if n is None:
                continue
            if prev is not None and n > prev["page_number"] + 1:
                out.append(
                    {
                        "after_image_id": prev["image_id"],
                        "before_image_id": p["image_id"],
                        "from": prev["page_number"] + 1,
                        "to": n - 1,
                    }
                )
            prev = p
        return out

    # ---- locked pages ---------------------------------------------------
    #
    # A page a reader hasn't been given yet (fit for viewers, so it could be
    # released to them, but not visible to them) is shown to them blurred,
    # in its place, so they know there is more to come; or,
    # when the series skips locked pages, left out as if it weren't there.
    # The series' own choice (tag.locked_pages) wins over the site default
    # (ImportSettings.series_show_locked_pages). A locked page is sent as its
    # page number and the address of its blurred copy only: nothing that
    # says which picture it is.

    async def _site_shows_locked(self) -> bool:
        return (await ImportSettings.load(self.session)).series_show_locked_pages

    @staticmethod
    def _shows_locked(tag_choice: str | None, site_default: bool) -> bool:
        return site_default if tag_choice is None else tag_choice == "show"

    async def _show_locked(self, tag: Tag) -> bool:
        if tag.locked_pages is not None:
            return tag.locked_pages == "show"
        return await self._site_shows_locked()

    def _shown(self, series_tag_id: int, show_locked: bool, *cols):
        """A select of `cols`, plus `visible`, over the series' placed pages
        this reader is shown, in reading order. A page's position in this
        list (from 1) is how a locked page is named. With locked pages shown
        the list is every page fit for viewers, the same list for every
        viewer, so a position means the same page to all of them."""
        if self.viewer is None:
            shown, visible = true(), literal(True)
        else:
            seen = visibility.image_visible(self.viewer)
            shown = visibility.fit_for_viewers() if show_locked else seen
            visible = case((seen, True), else_=False)
        return (
            select(*cols, visible.label("visible"))
            .select_from(SeriesPage)
            .join(ImageRecord, ImageRecord.id == SeriesPage.image_id)
            .where(
                SeriesPage.series_tag_id == series_tag_id,
                SeriesPage.status == "placed",
                shown,
            )
            .order_by(SeriesPage.page_number.asc().nulls_last(), SeriesPage.id.asc())
        )

    @staticmethod
    def locked_url(series_tag_id: int, position: int) -> str:
        return f"/api/series/{series_tag_id}/locked/{position}"

    async def locked_page(self, series_tag_id: int, position: int):
        """The picture behind a locked page (sha256, thumbnail_path, mime),
        for making its blurred copy. Only for a reader the page is locked
        for, in a series that shows locked pages; any other ask is 'not
        found', the same as a page that doesn't exist."""
        tag = await self._require_series(series_tag_id)
        if self.viewer is None or not await self._show_locked(tag):
            raise SeriesError("page not found")
        rows = (await self.session.execute(self._shown(
            series_tag_id, True,
            ImageRecord.sha256, ImageRecord.thumbnail_path, ImageRecord.mime,
        ))).all()
        if not 1 <= position <= len(rows) or rows[position - 1].visible:
            raise SeriesError("page not found")
        return rows[position - 1]

    async def set_locked_pages(self, series_tag_id: int, choice: str | None) -> None:
        """Whether this series shows locked pages: 'show', 'skip', or None to
        follow the site default."""
        if choice not in (None, "show", "skip"):
            raise SeriesError("locked_pages must be 'show', 'skip' or null")
        tag = await self._require_series(series_tag_id)
        tag.locked_pages = choice

    async def list_pages(self, series_tag_id: int) -> dict:
        tag = await self._require_series(series_tag_id)
        site_shows = await self._site_shows_locked()
        show_locked = self._shows_locked(tag.locked_pages, site_shows)
        rows = (
            await self.session.execute(
                self._shown(
                    series_tag_id, show_locked,
                    SeriesPage.image_id,
                    SeriesPage.page_number,
                    SeriesPage.stated_page,
                    ImageRecord.sha256,
                    ImageRecord.mime,
                    ImageRecord.path,
                    ImageRecord.thumbnail_path,
                    ImageRecord.primary_post_id,
                    Post.post_title,
                ).outerjoin(Post, Post.id == ImageRecord.primary_post_id)
            )
        ).all()
        if self.viewer is not None and not rows:
            # A series with no page the reader is shown is one it doesn't know of.
            raise SeriesError("series not found")
        pages = []
        for position, r in enumerate(rows, 1):
            if not r.visible:
                pages.append({
                    "locked": True,
                    "position": position,
                    "page_number": r.page_number,
                    "blur_url": self.locked_url(series_tag_id, position),
                })
                continue
            pages.append({
                "locked": False,
                "position": position,
                "image_id": r.image_id,
                "page_number": r.page_number,
                "stated_page": r.stated_page,
                "thumbnail_url": thumbnail_url(
                    r.thumbnail_path, r.sha256, r.mime
                ),
                "image_url": image_url(r.path),
                "source_post": (
                    {"id": r.primary_post_id, "title": r.post_title}
                    if r.primary_post_id is not None
                    else None
                ),
            })
        position_of = {r.image_id: i for i, r in enumerate(rows, 1)}

        # Dividers whose first page this reader is shown, in reading order.
        # A chapter runs to the page before the next one starts; it is
        # locked when every page in it is. A locked first page is named by
        # its position, never by its picture.
        drows = (
            await self.session.execute(
                select(
                    SeriesChapter.id,
                    SeriesChapter.title,
                    SeriesChapter.stated_part,
                    SeriesPage.image_id.label("anchor_image_id"),
                    SeriesPage.page_number,
                )
                .join(SeriesPage, SeriesPage.id == SeriesChapter.anchor_page_id)
                .where(SeriesChapter.series_tag_id == series_tag_id)
            )
        ).all()
        drows = sorted(
            (r for r in drows if r.anchor_image_id in position_of),
            key=lambda r: (position_of[r.anchor_image_id], r.id),
        )
        dividers = []
        for k, r in enumerate(drows):
            start = position_of[r.anchor_image_id]
            end = len(pages) + 1
            for later in drows[k + 1:]:
                if position_of[later.anchor_image_id] > start:
                    end = position_of[later.anchor_image_id]
                    break
            span = pages[start - 1:end - 1]
            anchor_visible = not pages[start - 1]["locked"]
            dividers.append({
                "id": r.id,
                "anchor_image_id": r.anchor_image_id if anchor_visible else None,
                "anchor_position": start,
                "page_number": r.page_number,
                "title": r.title,
                "stated_part": r.stated_part,
                "page_count": len(span),
                "locked": all(p["locked"] for p in span),
            })

        # Pending (staged-from-post) pages, grouped by their source post so the
        # operator can drop junk and place the keepers into the run.
        prows = (
            await self.session.execute(
                select(
                    SeriesPage.image_id,
                    SeriesPage.stated_page,
                    ImageRecord.sha256,
                    ImageRecord.mime,
                    ImageRecord.path,
                    ImageRecord.thumbnail_path,
                    ImageRecord.primary_post_id,
                    Post.post_title,
                )
                .select_from(SeriesPage)
                .join(ImageRecord, ImageRecord.id == SeriesPage.image_id)
                .outerjoin(Post, Post.id == ImageRecord.primary_post_id)
                .where(
                    and_(
                        SeriesPage.series_tag_id == series_tag_id,
                        SeriesPage.status == "pending",
                    ),
                    self._seen(),
                )
                .order_by(
                    ImageRecord.primary_post_id.asc().nulls_last(),
                    SeriesPage.id.asc(),
                )
            )
        ).all()
        pending_groups: list[dict] = []
        by_post: dict = {}
        for r in prows:
            grp = by_post.get(r.primary_post_id)
            if grp is None:
                grp = {
                    "post": (
                        {"id": r.primary_post_id, "title": r.post_title}
                        if r.primary_post_id is not None
                        else None
                    ),
                    "start_page": None,
                    "pages": [],
                }
                by_post[r.primary_post_id] = grp
                pending_groups.append(grp)
            grp["pages"].append(
                {
                    "image_id": r.image_id,
                    "stated_page": r.stated_page,
                    "thumbnail_url": thumbnail_url(
                        r.thumbnail_path, r.sha256, r.mime
                    ),
                    "image_url": image_url(r.path),
                }
            )
            # Group start page = the post's parsed starting page (stored on the
            # staged pages); surfaced as the default for "Place from page N".
            if r.stated_page is not None:
                cur = grp["start_page"]
                grp["start_page"] = (
                    r.stated_page if cur is None else min(cur, r.stated_page)
                )

        out = {
            "series": {"id": tag.id, "name": tag.name},
            "pages": pages,
            "page_count": len(pages),
            "locked_count": sum(1 for p in pages if p["locked"]),
            "gaps": self._page_gaps([p for p in pages if not p["locked"]]),
            "dividers": dividers,
            "pending": pending_groups,
            "part_gaps": self._part_gaps(dividers),
        }
        if self.viewer is None:
            # For the series' editing screen: its own choice and the default.
            out["locked_pages"] = {
                "series": tag.locked_pages,
                "site_default": "show" if site_shows else "skip",
            }
        return out

    # ---- pages ------------------------------------------------------------

    async def add_images(
        self,
        series_tag_id: int,
        image_ids: list[int],
        stated_pages: dict[int, int] | None = None,
    ) -> int:
        """Append images as pages at the END of the series' flat run. Images
        already in THIS series are left untouched; images in another series are
        moved here (image_id is UNIQUE)."""
        await self._require_series(series_tag_id)
        ids = self._clean_ids(image_ids)
        existing = dict(
            (
                await self.session.execute(
                    select(SeriesPage.image_id, SeriesPage.series_tag_id)
                    .where(SeriesPage.image_id.in_(ids))
                )
            ).all()
        )
        to_add = [i for i in ids if existing.get(i) != series_tag_id]
        if not to_add:
            return 0
        # Move: drop any prior membership for these images (UNIQUE image_id). A
        # dropped page that anchored a divider in another series cascades it away.
        await self.session.execute(
            SeriesPage.__table__.delete().where(SeriesPage.image_id.in_(to_add))
        )
        max_pn = await self._max_placed_page_number(series_tag_id)
        sp = stated_pages or {}
        await self.session.execute(
            pg_insert(SeriesPage).values(
                [
                    {
                        "series_tag_id": series_tag_id,
                        "image_id": iid,
                        "status": "placed",
                        "page_number": max_pn + offset,
                        "stated_page": sp.get(iid),
                    }
                    for offset, iid in enumerate(to_add, start=1)
                ]
            )
        )
        return len(to_add)

    async def _max_placed_page_number(self, series_tag_id: int) -> int:
        return (
            await self.session.scalar(
                select(
                    func.coalesce(func.max(SeriesPage.page_number), 0)
                ).where(
                    and_(
                        SeriesPage.series_tag_id == series_tag_id,
                        SeriesPage.status == "placed",
                    )
                )
            )
        ) or 0

    async def remove_images(
        self, series_tag_id: int, image_ids: list[int]
    ) -> int:
        await self._require_series(series_tag_id)
        ids = self._clean_ids(image_ids)
        res = await self.session.execute(
            SeriesPage.__table__.delete().where(
                and_(
                    SeriesPage.series_tag_id == series_tag_id,
                    SeriesPage.image_id.in_(ids),
                )
            )
        )
        # Dividers anchored to a removed page cascade away (chapter merges into
        # the preceding run). Page numbers are operator-set and sparse, so we do
        # NOT renumber — removing a page just leaves a gap.
        return res.rowcount or 0

    async def set_page_number(
        self, series_tag_id: int, image_id: int, page_number: int | None
    ) -> None:
        """Set one placed page's number — the operator's value: sparse, gaps
        allowed, or None to leave it unnumbered (sorts to the end). No other page
        is touched; reading order follows the numbers."""
        await self._require_series(series_tag_id)
        res = await self.session.execute(
            update(SeriesPage)
            .where(
                and_(
                    SeriesPage.series_tag_id == series_tag_id,
                    SeriesPage.image_id == image_id,
                    SeriesPage.status == "placed",
                )
            )
            .values(page_number=page_number)
        )
        if (res.rowcount or 0) == 0:
            raise SeriesError(
                f"image {image_id} is not a placed page of this series"
            )

    async def set_cover(self, series_tag_id: int, image_id: int) -> None:
        """Cover = the lowest-numbered page. Renumber the chosen image to sit
        just before the current minimum so it sorts first."""
        await self._require_series(series_tag_id)
        await self._page_id_for(series_tag_id, image_id)  # membership guard
        min_other = await self.session.scalar(
            select(func.min(SeriesPage.page_number)).where(
                and_(
                    SeriesPage.series_tag_id == series_tag_id,
                    SeriesPage.status == "placed",
                    SeriesPage.image_id != image_id,
                )
            )
        )
        new_pn = (min_other - 1) if min_other is not None else 1
        await self.session.execute(
            update(SeriesPage)
            .where(
                and_(
                    SeriesPage.series_tag_id == series_tag_id,
                    SeriesPage.image_id == image_id,
                )
            )
            .values(page_number=new_pn)
        )

    # ---- chapter dividers -------------------------------------------------

    async def create_divider(
        self,
        series_tag_id: int,
        anchor_image_id: int,
        *,
        title: str | None = None,
        stated_part: int | None = None,
    ) -> dict:
        """Place a chapter divider before the page for anchor_image_id ("a new
        chapter starts here"). One divider per page (UNIQUE anchor)."""
        await self._require_series(series_tag_id)
        page_id = await self._page_id_for(series_tag_id, anchor_image_id)
        try:
            async with self.session.begin_nested():
                res = await self.session.execute(
                    pg_insert(SeriesChapter)
                    .values(
                        series_tag_id=series_tag_id,
                        anchor_page_id=page_id,
                        title=title,
                        stated_part=stated_part,
                    )
                    .returning(SeriesChapter.id)
                )
                divider_id = res.scalar_one()
        except IntegrityError as exc:
            raise SeriesError(
                "a chapter divider already starts at that page"
            ) from exc
        return {"id": divider_id, "anchor_image_id": anchor_image_id}

    async def update_divider(
        self,
        series_tag_id: int,
        divider_id: int,
        *,
        title: str | None = None,
        stated_part: int | None = None,
        anchor_image_id: int | None = None,
        set_title: bool = False,
        set_part: bool = False,
        set_anchor: bool = False,
    ) -> None:
        """Partial divider edit. set_* flags say which fields to write (so None
        can be written explicitly, e.g. clearing a stated_part). set_anchor moves
        the divider to sit before a different page."""
        await self._require_series(series_tag_id)
        await self._require_divider(series_tag_id, divider_id)
        values: dict = {}
        if set_title:
            values["title"] = title
        if set_part:
            values["stated_part"] = stated_part
        if set_anchor:
            if anchor_image_id is None:
                raise SeriesError("anchor_image_id required to move a divider")
            values["anchor_page_id"] = await self._page_id_for(
                series_tag_id, anchor_image_id
            )
        if not values:
            return
        try:
            async with self.session.begin_nested():
                await self.session.execute(
                    update(SeriesChapter)
                    .where(SeriesChapter.id == divider_id)
                    .values(**values)
                )
        except IntegrityError as exc:
            raise SeriesError(
                "a chapter divider already starts at that page"
            ) from exc

    async def delete_divider(
        self, series_tag_id: int, divider_id: int
    ) -> None:
        """Remove a divider — the chapter merges into the run above it. Pages
        are untouched (dividers own nothing)."""
        await self._require_series(series_tag_id)
        await self._require_divider(series_tag_id, divider_id)
        await self.session.execute(
            SeriesChapter.__table__.delete().where(
                SeriesChapter.id == divider_id
            )
        )

    # ---- post → series ------------------------------------------

    async def _post_images_ordered(self, post_id: int) -> list[int]:
        """A post's images in capture order (ImageRecord.primary_post_id), the
        same ordering the posts feed renders thumbnails in."""
        rows = (
            await self.session.execute(
                select(ImageRecord.id)
                .where(ImageRecord.primary_post_id == post_id)
                .order_by(ImageRecord.id.asc())
            )
        ).scalars().all()
        return list(rows)

    @staticmethod
    def _stated_map(image_ids: list[int], start: int | None) -> dict | None:
        """Per-image stated_page = start, start+1, ... when the post stated a
        starting page; None when it didn't (fall back to capture order)."""
        if start is None:
            return None
        return {iid: start + i for i, iid in enumerate(image_ids)}

    async def promote_post_to_series(self, post_id: int) -> dict:
        """Case 1: a self-contained multi-image post becomes its own series.
        Creates a series tag named after the post and the post's images as its
        flat pages (stated pages parsed from the post when present)."""
        from .tag_service import TagService

        post = await self.session.get(Post, post_id)
        if post is None:
            raise SeriesError(f"post {post_id} not found")
        image_ids = await self._post_images_ordered(post_id)
        if not image_ids:
            raise SeriesError("post has no images to make a series from")
        name = (post.post_title or f"Series from post {post_id}").strip()[:200]
        tag = await TagService(self.session).find_or_create(name, TagKind.series)
        rng = parse_page_range(f"{post.post_title or ''} {post.description or ''}")
        start = rng[0] if rng else None
        added = await self.add_images(
            tag.id, image_ids, stated_pages=self._stated_map(image_ids, start),
        )
        return {
            "series_tag_id": tag.id, "name": tag.name, "added": added,
        }

    async def add_post(self, series_tag_id: int, post_id: int) -> dict:
        """Case 2: STAGE a post's images as PENDING pages of an existing series
       . They don't enter the ordered run yet — the operator drops junk
        (text-free alts, bumpers) and places the keepers via place_pending, so
        the series-global numbering stays clean. Stated pages are parsed from the
        post when present."""
        await self._require_series(series_tag_id)
        post = await self.session.get(Post, post_id)
        if post is None:
            raise SeriesError(f"post {post_id} not found")
        image_ids = await self._post_images_ordered(post_id)
        if not image_ids:
            raise SeriesError("post has no images to add")
        # Skip images already in THIS series (placed or pending); move any in
        # another series here as pending (image_id is UNIQUE).
        existing = dict(
            (
                await self.session.execute(
                    select(SeriesPage.image_id, SeriesPage.series_tag_id)
                    .where(SeriesPage.image_id.in_(image_ids))
                )
            ).all()
        )
        to_stage = [i for i in image_ids if existing.get(i) != series_tag_id]
        if not to_stage:
            return {"series_tag_id": series_tag_id, "staged": 0}
        await self.session.execute(
            SeriesPage.__table__.delete().where(
                SeriesPage.image_id.in_(to_stage)
            )
        )
        # Store the post's parsed START page on every staged page (constant), so
        # the group's start survives junk removal and seeds "Place from page N".
        rng = parse_page_range(f"{post.post_title or ''} {post.description or ''}")
        start = rng[0] if rng else None
        await self.session.execute(
            pg_insert(SeriesPage).values(
                [
                    {
                        "series_tag_id": series_tag_id,
                        "image_id": iid,
                        "status": "pending",
                        "page_number": None,
                        "stated_page": start,
                    }
                    for iid in to_stage
                ]
            )
        )
        return {"series_tag_id": series_tag_id, "staged": len(to_stage)}

    async def place_pending(
        self,
        series_tag_id: int,
        image_ids: list[int],
        start_page: int | None = None,
    ) -> int:
        """Place staged (pending) pages into the run, numbering them sequentially
        from `start_page` in the given order (start_page, start_page+1, …). With
        start_page None they're placed unnumbered (sorting to the tail). Drop the
        junk BEFORE placing so the numbers line up; only pending pages are
        touched, and other pages keep their numbers."""
        await self._require_series(series_tag_id)
        ids = self._clean_ids(image_ids)
        rows = dict(
            (
                await self.session.execute(
                    select(SeriesPage.image_id, SeriesPage.status).where(
                        and_(
                            SeriesPage.series_tag_id == series_tag_id,
                            SeriesPage.image_id.in_(ids),
                        )
                    )
                )
            ).all()
        )
        # Preserve the caller's order, restricted to actually-pending pages.
        staged = [i for i in ids if rows.get(i) == "pending"]
        if not staged:
            return 0
        for offset, iid in enumerate(staged):
            await self.session.execute(
                update(SeriesPage)
                .where(
                    and_(
                        SeriesPage.series_tag_id == series_tag_id,
                        SeriesPage.image_id == iid,
                    )
                )
                .values(
                    status="placed",
                    page_number=(
                        start_page + offset if start_page is not None else None
                    ),
                )
            )
        return len(staged)

    # ---- reading progress -------------------------------------------

    async def _reader_order(self, tag: Tag) -> list[int | None]:
        """The pages the reader is shown, in reading order: the picture's id
        for a page it sees, None for a locked one. A page's place in the
        reader is its place in this list, counted from 1."""
        show_locked = await self._show_locked(tag)
        rows = (await self.session.execute(
            self._shown(tag.id, show_locked, SeriesPage.image_id)
        )).all()
        return [r.image_id if r.visible else None for r in rows]

    @staticmethod
    def place_in(order: list[int | None], image_id: int | None, saved_page: int) -> int | None:
        """The page number a saved place opens on: where its picture is now,
        or, when the picture has left the series, the page number it was saved
        at, kept within the series. None for a series with no pages."""
        if not order:
            return None
        if image_id in order:
            return order.index(image_id) + 1
        return min(max(saved_page, 1), len(order))

    async def _readable(self, series_tag_id: int) -> list[int | None]:
        order = await self._reader_order(await self._require_series(series_tag_id))
        if self.viewer is not None and not order:
            # A series with no page the reader is shown is one it doesn't know of.
            raise SeriesError("series not found")
        return order

    async def get_progress(self, series_tag_id: int, account_id: int) -> dict:
        """Where `account_id` is in the series: the page to open on, counted
        among the pages it sees (None when it hasn't read it), out of
        `page_count`."""
        order = await self._readable(series_tag_id)
        row = await self.session.scalar(
            select(SeriesProgress).where(
                SeriesProgress.account_id == account_id,
                SeriesProgress.series_tag_id == series_tag_id,
            )
        )
        page = None if row is None else self.place_in(order, row.image_id, row.page)
        return {
            "page": page,
            # The picture on that page, which is how the reader finds it: page
            # numbers it shows can skip pages this account doesn't see. None
            # when the place has fallen on a locked page.
            "image_id": order[page - 1] if page is not None else None,
            "page_count": len(order),
            "updated_at": row.updated_at.isoformat() if row is not None else None,
        }

    async def save_progress(
        self, series_tag_id: int, account_id: int, image_id: int,
    ) -> dict:
        """Remember that `account_id` is on the page showing `image_id`. The
        picture must be a page this reader sees."""
        order = await self._readable(series_tag_id)
        if image_id not in order:
            raise SeriesError(f"image {image_id} is not a page of this series")
        page = order.index(image_id) + 1
        await self.session.execute(
            pg_insert(SeriesProgress)
            .values(
                account_id=account_id, series_tag_id=series_tag_id,
                image_id=image_id, page=page,
            )
            .on_conflict_do_update(
                constraint="uq_series_progress_account_series",
                set_={"image_id": image_id, "page": page, "updated_at": func.now()},
            )
        )
        return {"page": page, "page_count": len(order)}

    async def progress_by_series(self, account_id: int) -> dict[int, int]:
        """{series id: page to open on} for every series `account_id` has a
        place in and can still see a page of."""
        rows = (
            await self.session.execute(
                select(
                    SeriesProgress.series_tag_id,
                    SeriesProgress.image_id,
                    SeriesProgress.page,
                ).where(SeriesProgress.account_id == account_id)
            )
        ).all()
        out: dict[int, int] = {}
        for r in rows:
            tag = await self.session.get(Tag, r.series_tag_id)
            if tag is None:
                continue
            page = self.place_in(await self._reader_order(tag), r.image_id, r.page)
            if page is not None:
                out[r.series_tag_id] = page
        return out

    # ---- browse list --------------------------------------------

    async def _first_pages(self, clause) -> dict:
        """{series id: its first placed page among those matching `clause`}
        with the picture's sha256, mime, thumbnail_path and artist_id."""
        q = (
            select(
                SeriesPage.series_tag_id,
                ImageRecord.sha256,
                ImageRecord.mime,
                ImageRecord.thumbnail_path,
                ImageRecord.artist_id,
                func.row_number()
                .over(
                    partition_by=SeriesPage.series_tag_id,
                    order_by=(SeriesPage.page_number.asc(), SeriesPage.id.asc()),
                )
                .label("rn"),
            )
            .join(ImageRecord, ImageRecord.id == SeriesPage.image_id)
            .where(SeriesPage.status == "placed", clause)
            .subquery()
        )
        rows = (
            await self.session.execute(
                select(
                    q.c.series_tag_id, q.c.sha256, q.c.mime,
                    q.c.thumbnail_path, q.c.artist_id,
                ).where(q.c.rn == 1)
            )
        ).all()
        return {r.series_tag_id: r for r in rows}

    async def list_series(
        self, *, sort: str = "recent", artist_id: int | None = None,
        account_id: int | None = None,
    ) -> list[dict]:
        """Series cards for the browse view: cover thumb, name, artist, divider
        + page counts, a missing-Part flag, and last-updated. sort ∈
        recent|name|size."""
        site_shows = await self._site_shows_locked()
        seen = self._seen()
        # A viewer's page is either one it sees or one it could be given
        # (fit for viewers, so locked until released); editors see them all.
        fit = true() if self.viewer is None else visibility.fit_for_viewers()
        seen_col = literal(True) if self.viewer is None else case((seen, True), else_=False)

        # Per series: the pages it sees, the pages it is shown when locked
        # pages are shown, and the latest change among each.
        page_rows = (
            await self.session.execute(
                select(
                    SeriesPage.series_tag_id,
                    func.count().filter(seen).label("seen"),
                    func.count().label("fit"),
                    func.max(SeriesPage.updated_at).filter(seen).label("seen_at"),
                    func.max(SeriesPage.updated_at).label("fit_at"),
                )
                .join(ImageRecord, ImageRecord.id == SeriesPage.image_id)
                .where(SeriesPage.status == "placed", fit)
                .group_by(SeriesPage.series_tag_id)
            )
        ).all()
        counts = {r.series_tag_id: r for r in page_rows}

        # Dividers per series (for count + missing-Part gap), ordered by the
        # global position of their anchor page.
        drows = (
            await self.session.execute(
                select(
                    SeriesChapter.series_tag_id,
                    SeriesChapter.id,
                    SeriesChapter.stated_part,
                    seen_col.label("seen"),
                )
                .join(SeriesPage, SeriesPage.id == SeriesChapter.anchor_page_id)
                .join(ImageRecord, ImageRecord.id == SeriesPage.image_id)
                .where(fit)
                .order_by(
                    SeriesChapter.series_tag_id, SeriesPage.page_number.asc()
                )
            )
        ).all()
        dividers_by_series: dict[int, list] = {}
        for r in drows:
            dividers_by_series.setdefault(r.series_tag_id, []).append(r)

        # Cover = the first page the reader sees. A series whose pages are
        # all locked for it gets its first page's blurred copy instead, and
        # no artist name: a viewer with nothing of an artist's doesn't learn
        # of them (their artist page is 'not found' to it). The artist filter
        # still finds the series, on a page that already names the artist.
        cover_by_series = await self._first_pages(seen)
        first_fit = (
            await self._first_pages(fit) if self.viewer is not None else cover_by_series
        )

        # Artist names for the covers.
        artist_ids = {
            r.artist_id for r in cover_by_series.values() if r.artist_id is not None
        }
        artist_by_id: dict[int, object] = {}
        if artist_ids:
            arows = (
                await self.session.execute(
                    select(Artist.id, Artist.name, Artist.slug)
                    .where(Artist.id.in_(artist_ids))
                )
            ).all()
            artist_by_id = {a.id: a for a in arows}

        tags = (
            await self.session.execute(
                select(Tag.id, Tag.name, Tag.locked_pages).where(Tag.kind == TagKind.series)
            )
        ).all()

        # The page each series opens on for this account, where it has one.
        progress = (
            await self.progress_by_series(account_id) if account_id is not None else {}
        )

        out: list[dict] = []
        for t in tags:
            show = self._shows_locked(t.locked_pages, site_shows)
            c = counts.get(t.id)
            seen_n = c.seen if c else 0
            total = (c.fit if show else seen_n) if c else 0
            if self.viewer is not None and not total:
                continue
            cover = cover_by_series.get(t.id)
            first = cover or (first_fit.get(t.id) if show else None)
            if artist_id is not None and (
                first is None or first.artist_id != artist_id
            ):
                continue
            divs = [d for d in dividers_by_series.get(t.id, []) if show or d.seen]
            gap = bool(
                self._part_gaps(
                    [{"id": d.id, "stated_part": d.stated_part} for d in divs]
                )
            )
            artist = artist_by_id.get(cover.artist_id) if cover else None
            updated = (c.fit_at if show else c.seen_at) if c else None
            if cover:
                cover_url = thumbnail_url(cover.thumbnail_path, cover.sha256, cover.mime)
            elif first:
                # Every page is locked, so the first is position 1.
                cover_url = self.locked_url(t.id, 1)
            else:
                cover_url = None
            out.append(
                {
                    "id": t.id,
                    "name": t.name,
                    "cover_thumbnail_url": cover_url,
                    "cover_locked": cover is None and first is not None,
                    "artist_name": artist.name if artist else None,
                    "artist_slug": artist.slug if artist else None,
                    "chapter_count": len(divs),
                    # Pages the reader can open, out of the pages it is shown.
                    "page_count": seen_n,
                    "total_pages": total,
                    "locked_count": total - seen_n,
                    "has_gap": gap,
                    "updated_at": updated.isoformat() if updated else None,
                    "progress_page": progress.get(t.id),
                }
            )

        if sort == "name":
            out.sort(key=lambda s: s["name"].lower())
        elif sort == "size":
            out.sort(key=lambda s: s["total_pages"], reverse=True)
        else:  # recent
            out.sort(key=lambda s: s["updated_at"] or "", reverse=True)
        return out
