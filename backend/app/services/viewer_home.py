"""What viewers can see, in two views of it.

- `newly_opened`: an account's home page (api/home.py). The artists and
  collections that opened to it most recently, newest first. Its feed of
  posts is the Posts list (services/release_posts.list_posts).
- `releases_summary`: Settings › People's "What viewers can see". Every
  artist, collection and post with a release, who each is released to and
  from when, and how many pictures are kept from viewers.

An item opened to an account on the earliest date of a release that reaches
it and has passed. For editors and admins, who see everything, it opened on
the earliest release date that has passed, whoever that release reaches.

Only collections owned by an editor or admin are listed: a viewer's own
collection opens nothing to anyone (services/visibility.py). An item with no
picture the account can see is left out.
"""

from __future__ import annotations

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Artist,
    Collection,
    ImageRecord,
    ItemRelease,
    ReleasePost,
    collection_image,
)
from . import artist_profile, releases, visibility
from .gallery_service import thumbnail_url
from .sharing import release_reaches

NEW_ITEMS = 12
# Items are read a few times over, so ones with no picture the account sees
# (every picture kept from viewers) can be dropped and the list still fills.
_OVERFETCH = 3


def _opened(column, viewer: int | None):
    """(item id, when it opened to `viewer`) for every item `column` names."""
    reaches = (
        ItemRelease.available_from <= func.now() if viewer is None else release_reaches(viewer)
    )
    return (
        select(column.label("item_id"), func.min(ItemRelease.available_from).label("opened"))
        .where(column.isnot(None), reaches)
        .group_by(column)
        .subquery()
    )


async def _counts_and_covers(
    session: AsyncSession, key, ids: list[int], viewer: int | None, *, in_collection: bool,
) -> dict[int, tuple[int, dict]]:
    """Each item's picture count and cover (its newest picture), counting
    only what `viewer` sees. `key` is ImageRecord.artist_id, or
    collection_image.c.collection_id with `in_collection`."""
    if not ids:
        return {}
    newest = (
        collection_image.c.added_at.desc() if in_collection
        else ImageRecord.effective_date.desc().nulls_last()
    )
    base = select(
        key.label("item_id"), ImageRecord.id.label("image_id"),
        func.row_number().over(partition_by=key, order_by=(newest, ImageRecord.id.desc()))
        .label("rn"),
        func.count().over(partition_by=key).label("n"),
    )
    if in_collection:
        base = base.select_from(collection_image).join(
            ImageRecord, ImageRecord.id == collection_image.c.image_record_id,
        )
    ranked = visibility.scope(base.where(key.in_(ids)), viewer).subquery()
    rows = await session.execute(
        select(
            ranked.c.item_id, ranked.c.n, ImageRecord.id, ImageRecord.thumbnail_path,
            ImageRecord.sha256, ImageRecord.mime,
        )
        .join(ImageRecord, ImageRecord.id == ranked.c.image_id)
        .where(ranked.c.rn == 1)
    )
    return {
        item_id: (int(n), {"id": iid, "thumbnail_url": thumbnail_url(thumb, sha, mime)})
        for item_id, n, iid, thumb, sha, mime in rows
    }


async def _new_artists(session: AsyncSession, viewer: int | None, limit: int) -> list[dict]:
    opened = _opened(ItemRelease.artist_id, viewer)
    # The owner's own work comes first, then the rest, newest opened first.
    rows = (await session.execute(
        select(
            Artist.id, Artist.name, Artist.slug, Artist.own_work, Artist.avatar_image_id,
            opened.c.opened,
        )
        .join(opened, opened.c.item_id == Artist.id)
        .order_by(Artist.own_work.desc(), opened.c.opened.desc(), Artist.id.desc())
        .limit(limit * _OVERFETCH)
    )).all()
    seen = await _counts_and_covers(
        session, ImageRecord.artist_id, [r[0] for r in rows], viewer, in_collection=False,
    )
    avatars = await artist_profile.avatar_urls(
        session, [(r.id, r.slug, r.avatar_image_id) for r in rows if r.id in seen], viewer,
    )
    return [
        {
            "id": r.id, "name": r.name, "slug": r.slug, "opened_at": r.opened.isoformat(),
            "count": seen[r.id][0], "cover": seen[r.id][1],
            "avatar_url": avatars.get(r.id), "own_work": r.own_work,
        }
        for r in rows if r.id in seen
    ][:limit]


async def _new_collections(session: AsyncSession, viewer: int | None, limit: int) -> list[dict]:
    opened = _opened(ItemRelease.collection_id, viewer)
    rows = (await session.execute(
        select(Collection.id, Collection.name, Collection.slug, opened.c.opened)
        .join(opened, opened.c.item_id == Collection.id)
        .where(visibility.owned_by_a_curator(Collection.user_id))
        .order_by(opened.c.opened.desc(), Collection.id.desc())
        .limit(limit * _OVERFETCH)
    )).all()
    seen = await _counts_and_covers(
        session, collection_image.c.collection_id, [r[0] for r in rows], viewer,
        in_collection=True,
    )
    return [
        {
            "id": cid, "name": name, "slug": slug, "opened_at": when.isoformat(),
            "count": seen[cid][0], "cover": seen[cid][1],
        }
        for cid, name, slug, when in rows if cid in seen
    ][:limit]


async def newly_opened(
    session: AsyncSession, viewer: int | None, *, limit: int = NEW_ITEMS,
) -> dict:
    """The artists and collections that opened to `viewer` most recently,
    newest first, each with its picture count and cover."""
    return {
        "artists": await _new_artists(session, viewer, limit),
        "collections": await _new_collections(session, viewer, limit),
    }


async def releases_summary(session: AsyncSession) -> dict:
    """Every released artist, collection and post, by name, with who each
    is released to and from when; and how many pictures are kept from
    viewers."""
    out: dict = {}
    for key, column, model, name in (
        ("artists", ItemRelease.artist_id, Artist, Artist.name),
        ("collections", ItemRelease.collection_id, Collection, Collection.name),
        ("posts", ItemRelease.release_post_id, ReleasePost, ReleasePost.title),
    ):
        extra = (Artist.slug,) if model is Artist else ()
        rows = (await session.execute(
            select(model.id, name, *extra)
            .where(exists().where(column == model.id))
            .order_by(func.lower(name), model.id)
        )).all()
        shared = await releases.releases_json(session, column, [r[0] for r in rows])
        out[key] = [
            {"id": r[0], "name": r[1], **({"slug": r[2]} if extra else {}),
             "releases": shared[r[0]]}
            for r in rows
        ]
    out["kept_pictures"] = int((await session.execute(
        select(func.count()).select_from(ImageRecord)
        .where(ImageRecord.kept_from_viewers.is_(True))
    )).scalar_one())
    return out
