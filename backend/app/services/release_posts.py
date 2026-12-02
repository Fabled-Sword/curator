"""Reading and changing posts an editor writes (models/release_post.py).

A post's status follows from its releases:

- draft: no release;
- scheduled: released, but no release has opened yet;
- released: at least one release has opened.

Editors and admins read every post with its body as written and who it is
released to. Anyone else reads only the posts released to them that have
opened (services/sharing.post_readable), with the body rendered and the
pictures they can see (services/visibility.py): a picture kept from viewers
stays hidden in a post too.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ImageRecord, ItemRelease, ReleasePost, ReleasePostImage, UserAccount
from ..models.release_post import MAX_POST_BODY, MAX_POST_IMAGES, MAX_POST_TITLE
from . import releases, visibility
from .gallery_service import image_url, thumbnail_url
from .post_writing import excerpt, render_body
from .sharing import post_readable

STATUSES = ("draft", "scheduled", "released")


def clean_title(raw) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("a post needs a title")
    title = " ".join(raw.split())
    if len(title) > MAX_POST_TITLE:
        raise ValueError(f"a title is at most {MAX_POST_TITLE} characters")
    return title


def clean_body(raw) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("body must be text")
    if len(raw) > MAX_POST_BODY:
        raise ValueError(f"a post's text is at most {MAX_POST_BODY:,} characters")
    return raw


def image_ids_of(raw, *, allow_empty: bool) -> list[int]:
    """`image_ids` from a request body, duplicates dropped, order kept."""
    if not isinstance(raw, list) or (not raw and not allow_empty):
        raise ValueError("image_ids must be a list of picture ids")
    if not all(isinstance(i, int) and not isinstance(i, bool) for i in raw):
        raise ValueError("image_ids must be picture ids")
    ids = list(dict.fromkeys(raw))
    if len(ids) > MAX_POST_IMAGES:
        raise ValueError(f"a post holds at most {MAX_POST_IMAGES} pictures")
    return ids


async def existing(session: AsyncSession, ids: list[int]) -> list[int]:
    """The ones of `ids` that are pictures in the library, in order."""
    if not ids:
        return []
    found = set((await session.execute(
        select(ImageRecord.id).where(ImageRecord.id.in_(ids))
    )).scalars())
    return [i for i in ids if i in found]


async def set_images(session: AsyncSession, post: ReleasePost, ids: list[int]) -> None:
    """Make `ids` the post's pictures, in that order. A cover that is no
    longer among them is cleared."""
    await session.execute(
        delete(ReleasePostImage).where(ReleasePostImage.release_post_id == post.id)
    )
    session.add_all(
        ReleasePostImage(release_post_id=post.id, image_id=i, position=n)
        for n, i in enumerate(ids)
    )
    if post.cover_image_id is not None and post.cover_image_id not in ids:
        post.cover_image_id = None
    post.updated_at = func.now()
    await session.flush()


async def image_ids(session: AsyncSession, post_id: int) -> list[int]:
    return list((await session.execute(
        select(ReleasePostImage.image_id)
        .where(ReleasePostImage.release_post_id == post_id)
        .order_by(ReleasePostImage.position)
    )).scalars())


async def readable(session: AsyncSession, post_id: int, viewer: int | None) -> ReleasePost | None:
    """The post, when `viewer` (None: an editor or admin) may read it."""
    stmt = select(ReleasePost).where(ReleasePost.id == post_id)
    if viewer is not None:
        stmt = stmt.where(post_readable(viewer))
    return (await session.execute(stmt)).scalar_one_or_none()


async def _release_dates(session: AsyncSession, post_ids: list[int]) -> dict[int, tuple]:
    """Each post's (first release date, first date that has opened)."""
    if not post_ids:
        return {}
    now = datetime.now(UTC)
    rows = await session.execute(
        select(ItemRelease.release_post_id, ItemRelease.available_from)
        .where(ItemRelease.release_post_id.in_(post_ids))
    )
    out: dict[int, tuple] = {}
    for pid, when in rows:
        first, opened = out.get(pid, (None, None))
        first = when if first is None else min(first, when)
        if when <= now:
            opened = when if opened is None else min(opened, when)
        out[pid] = (first, opened)
    return out


def _status(dates: tuple | None) -> str:
    if dates is None:
        return "draft"
    return "released" if dates[1] is not None else "scheduled"


async def _pictures(session: AsyncSession, post_ids: list[int], viewer: int | None) -> dict:
    """Each post's pictures that `viewer` sees, in the post's order."""
    out: dict[int, list] = {p: [] for p in post_ids}
    if not post_ids:
        return out
    stmt = visibility.scope(
        select(
            ReleasePostImage.release_post_id, ImageRecord.id, ImageRecord.path,
            ImageRecord.sha256, ImageRecord.mime, ImageRecord.thumbnail_path,
            ImageRecord.width, ImageRecord.height,
        )
        .join(ImageRecord, ImageRecord.id == ReleasePostImage.image_id)
        .where(ReleasePostImage.release_post_id.in_(post_ids))
        .order_by(ReleasePostImage.release_post_id, ReleasePostImage.position),
        viewer,
    )
    for pid, iid, path, sha, mime, thumb, width, height in await session.execute(stmt):
        out[pid].append({
            "id": iid, "mime": mime, "width": width, "height": height,
            "thumbnail_url": thumbnail_url(thumb, sha, mime), "image_url": image_url(path),
        })
    return out


async def posts_json(
    session: AsyncSession, posts: list[ReleasePost], viewer: int | None, *, full: bool,
) -> list[dict]:
    """The posts as the API answers them. `full` carries every picture and
    the rendered body; without it a post carries its first four pictures
    and the opening of its body as plain text, for a list. Editors (viewer
    None) also get the body as written, the status and the releases."""
    ids = [p.id for p in posts]
    pictures = await _pictures(session, ids, viewer)
    dates = await _release_dates(session, ids)
    authors = dict((await session.execute(
        select(UserAccount.id, UserAccount.username)
        .where(UserAccount.id.in_({p.user_id for p in posts if p.user_id is not None}))
    )).all()) if posts else {}
    shared = await releases.releases_json(session, ItemRelease.release_post_id, ids)
    out = []
    for post in posts:
        pics = pictures[post.id]
        cover = next((p for p in pics if p["id"] == post.cover_image_id), pics[0] if pics else None)
        first, opened = dates.get(post.id, (None, None))
        row = {
            "id": post.id, "title": post.title,
            "author": {"id": post.user_id, "username": authors.get(post.user_id)},
            "cover": cover, "image_count": len(pics),
            "images": pics if full else pics[:4],
            "released_at": (opened or first).isoformat() if (opened or first) else None,
            "updated_at": post.updated_at.isoformat() if post.updated_at else None,
        }
        if full:
            row["body_html"] = render_body(post.body)
        else:
            row["excerpt"] = excerpt(post.body)
        if viewer is None:
            row.update({
                "status": _status(dates.get(post.id)), "body": post.body if full else None,
                "cover_image_id": post.cover_image_id, "releases": shared[post.id],
                "created_at": post.created_at.isoformat() if post.created_at else None,
            })
        out.append(row)
    return out


async def list_posts(
    session: AsyncSession, viewer: int | None, *, status: str | None, offset: int, limit: int,
    title: str = "",
) -> tuple[list[ReleasePost], bool]:
    """A page of posts, newest first, and whether more follow. For a reader
    who isn't an editor, the posts released to it, by when they opened;
    for an editor, every post (or those with `status`), by last change.
    `title` keeps those whose title contains it, ignoring case."""
    if viewer is not None:
        opened = (
            select(func.min(ItemRelease.available_from))
            .where(ItemRelease.release_post_id == ReleasePost.id,
                   ItemRelease.available_from <= func.now())
            .correlate(ReleasePost).scalar_subquery()
        )
        stmt = select(ReleasePost).where(post_readable(viewer)).order_by(
            opened.desc(), ReleasePost.id.desc(),
        )
    else:
        stmt = select(ReleasePost).order_by(ReleasePost.updated_at.desc(), ReleasePost.id.desc())
        has_release = select(ItemRelease.id).where(ItemRelease.release_post_id == ReleasePost.id)
        has_opened = has_release.where(ItemRelease.available_from <= func.now())
        if status == "draft":
            stmt = stmt.where(~has_release.exists())
        elif status == "scheduled":
            stmt = stmt.where(has_release.exists(), ~has_opened.exists())
        elif status == "released":
            stmt = stmt.where(has_opened.exists())
    if title:
        stmt = stmt.where(ReleasePost.title.icontains(title, autoescape=True))
    rows = list((await session.execute(stmt.offset(offset).limit(limit + 1))).scalars())
    return rows[:limit], len(rows) > limit
