"""Remove an artist's posts by the people who posted them.

A shared channel or a group feed files other people's posts under the artist
whose channel it is. When a post's record names who posted it, the artist page
lists those posters; the person picks the ones to remove, previews what goes,
and confirms.

## Who posted

The post record's `author_id`, `author` and `author_name` keys. On the
records Curator receives today only Discord messages carry them, so on other
platforms the list is empty and the tool doesn't show. A poster is identified
by `author_id` when the record has one (a display name can change, an id can't),
and by the lowercased `author` otherwise. `author_name`, then `author`, is the
name shown.

Two kinds of post are never touched:

* a post whose record names no poster. Who posted it can't be told, so it is
  counted as `unknown_posts` and left alone;
* a grouped post (`synthesized_by`). Curator wrote it, not a poster, and it is
  handled below as a consequence of removing its members.

## What goes with a post

An image goes when every real post it belongs to is going. A link to a grouped
post doesn't keep an image, because the grouped post only points at its
members' images. An image that is also on a kept post stays: the artist
re-posting a picture someone else shared.

A grouped post that took in a removed message is deleted outright. Deleting it
is what ungroups it (see discord_grouping): its remaining members return to the
feed and the grouping sweep regroups them on its next run, so no grouped post
keeps text or thumbnails from someone it no longer contains.

Preview and apply build from the same conditions, so what the
preview counted is what apply deletes.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from sqlalchemy import String, and_, delete, exists, func, literal_column, or_, select
from sqlalchemy.orm import Session, aliased

from ..models import Artist, ImageProvenance, ImageRecord, Post, PostAttachment
from .cleanup_service import delete_images

log = logging.getLogger(__name__)


class PostAuthorCleanupError(ValueError):
    """The request can't be carried out (no poster chosen)."""


def _raw(key: str):
    return Post.raw_metadata[key].as_string()


def poster_key():
    """A poster's identity, as one string: `id:<author_id>` when the record has
    an id, `name:<author lowercased>` otherwise, NULL when it names nobody.

    The prefixes are written into the SQL rather than sent as parameters: the
    listing groups and sorts by this expression, and Postgres only accepts a
    GROUP BY that matches the selected expression exactly, which two separately
    bound parameters never do."""
    return func.coalesce(
        literal_column("'id:'", String) + _raw("author_id"),
        literal_column("'name:'", String) + func.lower(_raw("author")),
    )


def _poster_name():
    return func.coalesce(_raw("author_name"), _raw("author"), _raw("author_id"))


def _real_posts(artist_id: int) -> list:
    return [Post.artist_id == artist_id, Post.synthesized_by.is_(None)]


def _named_posts(artist_id: int) -> list:
    """A real post of this artist whose record says who posted it."""
    return [*_real_posts(artist_id), poster_key().isnot(None)]


def _chosen_posts(artist_id: int, keys: list[str]) -> list:
    """The posts that go: by one of the chosen posters."""
    return [*_real_posts(artist_id), poster_key().in_(keys)]


def _doomed_post_ids(artist_id: int, keys: list[str]):
    # correlate(None): this is used inside queries that are themselves over
    # `post` (the grouped posts, the delete), where auto-correlation would bind
    # it to the outer row instead of scanning the table.
    return select(Post.id).where(*_chosen_posts(artist_id, keys)).correlate(None)


def _image_conditions(artist_id: int, keys: list[str]) -> list:
    """Images that belong to a removed post and to no kept real post."""
    doomed = _doomed_post_ids(artist_id, keys)
    keeper = aliased(Post)
    on_doomed = or_(
        ImageRecord.primary_post_id.in_(doomed),
        exists().where(
            ImageProvenance.image_record_id == ImageRecord.id,
            ImageProvenance.post_id.in_(doomed),
        ),
    )
    on_kept = or_(
        and_(
            ImageRecord.primary_post_id.isnot(None),
            ImageRecord.primary_post_id.notin_(doomed),
        ),
        exists().where(
            ImageProvenance.image_record_id == ImageRecord.id,
            ImageProvenance.post_id == keeper.id,
            keeper.synthesized_by.is_(None),
            keeper.id.notin_(doomed),
        ),
    )
    return [on_doomed, ~on_kept]


def _grouped_conditions(artist_id: int, keys: list[str]) -> list:
    """The grouped posts that took in a removed post."""
    member = aliased(Post)
    return [
        Post.artist_id == artist_id,
        Post.synthesized_by.isnot(None),
        exists().where(
            member.absorbed_by_post_id == Post.id,
            member.id.in_(_doomed_post_ids(artist_id, keys)),
        ),
    ]


def _attachment_conditions(artist_id: int, keys: list[str]) -> list:
    return [PostAttachment.post_id.in_(_doomed_post_ids(artist_id, keys))]


def _count(session: Session, stmt) -> int:
    return session.execute(stmt).scalar_one()


def _artist(session: Session, artist_id: int) -> Artist:
    artist = session.get(Artist, artist_id)
    if artist is None:
        raise LookupError(artist_id)
    return artist


def _clean_keys(keys) -> list[str]:
    out = sorted({str(k) for k in keys or () if str(k).strip()})
    if not out:
        raise PostAuthorCleanupError("Choose at least one poster to remove.")
    return out


def posters(session: Session, *, artist_id: int) -> dict:
    """Everyone the artist's post records name as the poster, most posts
    first, and how many posts name nobody."""
    _artist(session, artist_id)
    key = poster_key()
    rows = session.execute(
        select(key, func.max(_poster_name()), func.count(Post.id))
        .where(*_named_posts(artist_id))
        .group_by(key)
        # The key last: two posters can share a display name and a count, and
        # without it their order would change from one load to the next.
        .order_by(func.count(Post.id).desc(), func.max(_poster_name()), key)
    ).all()
    unknown = _count(session, select(func.count(Post.id)).where(
        *_real_posts(artist_id), poster_key().is_(None),
    ))
    return {
        "posters": [{"key": k, "name": name, "posts": n} for k, name, n in rows],
        "unknown_posts": unknown,
    }


def preview(session: Session, *, artist_id: int, keys) -> dict:
    """What `apply` would remove for these posters. Nothing is touched."""
    _artist(session, artist_id)
    keys = _clean_keys(keys)
    return {
        "keys": keys,
        "posts": _count(session, select(func.count(Post.id)).where(
            *_chosen_posts(artist_id, keys))),
        "images": _count(session, select(func.count(ImageRecord.id)).where(
            *_image_conditions(artist_id, keys))),
        "attachments": _count(session, select(func.count(PostAttachment.id)).where(
            *_attachment_conditions(artist_id, keys))),
        "grouped": _count(session, select(func.count(Post.id)).where(
            *_grouped_conditions(artist_id, keys))),
    }


def confirm_token(projection: dict) -> str:
    """What the confirming request must send back: it names the counts the
    person was shown and the posters they chose, so a different choice, or a
    post that arrived since, can't delete a set nobody saw."""
    who = hashlib.sha256("\n".join(projection["keys"]).encode()).hexdigest()[:8]
    return f"remove-{projection['posts']}-posts-{projection['images']}-images-{who}"


def apply(session: Session, *, artist_id: int, keys, content_root: Path) -> dict:
    """Remove them. The counts are taken before the deletes they describe,
    since once the rows are gone there is nothing left to count."""
    projection = preview(session, artist_id=artist_id, keys=keys)
    keys = projection["keys"]

    image_ids = session.execute(
        select(ImageRecord.id).where(*_image_conditions(artist_id, keys))
    ).scalars().all()
    # Found before their members go, since the link that finds a grouped post
    # is its member's absorbed_by_post_id.
    grouped_ids = session.execute(
        select(Post.id).where(*_grouped_conditions(artist_id, keys))
    ).scalars().all()

    deleted = delete_images(session, image_ids=list(image_ids), content_root=content_root)
    # Attachments before posts: post_attachment.post_id is SET NULL, and an
    # attachment with no post collides on its partial unique index (see
    # cleanup_service.delete_artist_cascade).
    attachments = session.execute(
        delete(PostAttachment).where(*_attachment_conditions(artist_id, keys))
    ).rowcount or 0
    posts = session.execute(
        Post.__table__.delete().where(Post.id.in_(_doomed_post_ids(artist_id, keys)))
    ).rowcount or 0
    grouped = 0
    if grouped_ids:
        grouped = session.execute(
            Post.__table__.delete().where(Post.id.in_(grouped_ids))
        ).rowcount or 0
    session.commit()
    log.info(
        "post author cleanup (artist %s, posters %s): %d post(s), %d image(s), "
        "%d attachment(s), %d grouped post(s) removed",
        artist_id, keys, posts, deleted["images_deleted"], attachments, grouped,
    )
    return {
        **projection,
        "posts_deleted": posts,
        "images_deleted": deleted["images_deleted"],
        "files_deleted": deleted["files_deleted"],
        "attachments_deleted": attachments,
        "grouped_deleted": grouped,
    }
