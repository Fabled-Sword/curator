"""Share links (models/share_link.py): making them, finding the live one a
token names, and what it shows.

A link shows one item, read-only, to anyone holding it:

- a collection: its name, description and pictures, newest added first;
- a post: its title, author, release date, rendered body and pictures, in
  the post's order.

The pictures are the item's own, minus those kept from viewers and
presentation chrome (visibility.fit_for_viewers). Nothing else in the
library is reachable through a link: a picture is served only while it is
in the link's item.

While the item has releases and none of them has opened, the link shows only
the item's name and when it opens: a link never shows an item before its
audience sees it. An item with no release at all is shown; the link is how
it is shared.

An unknown, revoked or expired token finds nothing, and its routes answer a
bare 404, the same as for a token that never existed.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Collection,
    ImageRecord,
    ItemRelease,
    ReleasePost,
    ReleasePostImage,
    ShareLink,
    UserAccount,
    collection_image,
)
from ..models.share_link import MAX_LINK_LABEL
from . import auth
from .post_writing import render_body
from .visibility import fit_for_viewers

# Pictures per page of a shared item; the page asks for more as it scrolls.
PAGE = 120


def clean_label(raw) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("label must be text")
    label = " ".join(raw.split())
    if len(label) > MAX_LINK_LABEL:
        raise ValueError(f"label is at most {MAX_LINK_LABEL} characters")
    return label


def parse_expiry(raw) -> datetime | None:
    """`expires_at`: ISO 8601 in the future (a time with no zone is UTC), or
    None for a link that doesn't expire."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("expires_at must be a date and time, or null")
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        raise ValueError(f"expires_at {raw!r} is not a date and time") from None
    when = when if when.tzinfo else when.replace(tzinfo=UTC)
    if when <= datetime.now(UTC):
        raise ValueError("expires_at must be in the future")
    return when


def _column(link: ShareLink):
    return ItemRelease.collection_id if link.collection_id else ItemRelease.release_post_id


async def make(
    session: AsyncSession, *, collection_id: int | None, post_id: int | None,
    label: str, expires_at: datetime | None, by: int,
) -> tuple[ShareLink, str]:
    """A new link and its token, which is readable only now."""
    token = auth.new_token()
    link = ShareLink(
        token_sha256=auth.token_sha256(token), collection_id=collection_id,
        release_post_id=post_id, label=label, expires_at=expires_at, created_by=by,
    )
    session.add(link)
    await session.flush()
    return link, token


async def live(session: AsyncSession, token: str) -> ShareLink | None:
    """The link `token` names, if it hasn't been revoked or expired."""
    if not token or len(token) > 128:
        return None
    try:
        digest = auth.token_sha256(token)
    except UnicodeEncodeError:
        return None
    return (await session.execute(
        select(ShareLink).where(
            ShareLink.token_sha256 == digest,
            ShareLink.revoked_at.is_(None),
            (ShareLink.expires_at.is_(None)) | (ShareLink.expires_at > func.now()),
        )
    )).scalar_one_or_none()


async def links_of(
    session: AsyncSession, *, collection_id: int | None = None, post_id: int | None = None,
) -> list[dict]:
    """An item's links that haven't been revoked, newest first."""
    column = ShareLink.collection_id if collection_id else ShareLink.release_post_id
    rows = (await session.execute(
        select(ShareLink, UserAccount.username)
        .outerjoin(UserAccount, UserAccount.id == ShareLink.created_by)
        .where(column == (collection_id or post_id), ShareLink.revoked_at.is_(None))
        .order_by(ShareLink.created_at.desc(), ShareLink.id.desc())
    )).all()
    return [link_json(link, username) for link, username in rows]


def link_json(link: ShareLink, username: str | None = None) -> dict:
    now = datetime.now(UTC)
    return {
        "id": link.id, "label": link.label,
        "created_at": link.created_at.isoformat() if link.created_at else None,
        "created_by": username,
        "expires_at": link.expires_at.isoformat() if link.expires_at else None,
        "expired": bool(link.expires_at and link.expires_at <= now),
    }


async def opens_at(session: AsyncSession, link: ShareLink) -> datetime | None:
    """When the item opens, while it has releases and none has opened yet;
    None once it is open, or when it has no release."""
    column = _column(link)
    first, opened = (await session.execute(
        select(
            func.min(ItemRelease.available_from),
            func.min(ItemRelease.available_from).filter(ItemRelease.available_from <= func.now()),
        ).where(column == (link.collection_id or link.release_post_id))
    )).one()
    if first is None or opened is not None:
        return None
    return first


def _pictures_stmt(link: ShareLink):
    """The link's item's pictures that it shows, in the item's order."""
    if link.collection_id:
        return (
            select(ImageRecord)
            .join(collection_image, collection_image.c.image_record_id == ImageRecord.id)
            .where(collection_image.c.collection_id == link.collection_id, fit_for_viewers())
            .order_by(collection_image.c.added_at.desc(), ImageRecord.id.desc())
        )
    return (
        select(ImageRecord)
        .join(ReleasePostImage, ReleasePostImage.image_id == ImageRecord.id)
        .where(ReleasePostImage.release_post_id == link.release_post_id, fit_for_viewers())
        .order_by(ReleasePostImage.position)
    )


async def picture(session: AsyncSession, link: ShareLink, image_id: int) -> ImageRecord | None:
    """The picture, if the link shows it and its item is open."""
    if await opens_at(session, link) is not None:
        return None
    return (await session.execute(
        _pictures_stmt(link).where(ImageRecord.id == image_id).limit(1)
    )).scalar_one_or_none()


def _picture_json(token: str, img: ImageRecord) -> dict:
    base = f"/s/{token}"
    return {
        "id": img.id, "mime": img.mime, "width": img.width, "height": img.height,
        "thumbnail_url": f"{base}/thumbs/{img.id}", "image_url": f"{base}/content/{img.id}",
    }


async def shown(session: AsyncSession, link: ShareLink, token: str, *, offset: int) -> dict:
    """The page a link shows: the item, or when it opens, and a page of its
    pictures from `offset`, with where the next page starts (None at the
    end). Picture URLs carry the token, so they work without an account."""
    if link.collection_id:
        item = await session.get(Collection, link.collection_id)
        out = {"kind": "collection", "title": item.name, "description": item.description or ""}
    else:
        item = await session.get(ReleasePost, link.release_post_id)
        out = {"kind": "post", "title": item.title}
    when = await opens_at(session, link)
    if when is not None:
        return {**out, "opens_at": when.isoformat()}
    if not link.collection_id:
        author = await session.get(UserAccount, item.user_id) if item.user_id else None
        released = (await session.execute(
            select(func.min(ItemRelease.available_from))
            .where(ItemRelease.release_post_id == item.id)
        )).scalar_one_or_none()
        out.update({
            "author": author.username if author else None,
            "released_at": released.isoformat() if released else None,
            "body_html": render_body(item.body),
        })
    stmt = _pictures_stmt(link)
    total = (await session.execute(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    )).scalar_one()
    rows = list((await session.execute(stmt.offset(offset).limit(PAGE + 1))).scalars())
    return {
        **out, "opens_at": None, "image_count": int(total),
        "images": [_picture_json(token, img) for img in rows[:PAGE]],
        "next_offset": offset + PAGE if len(rows) > PAGE else None,
    }
