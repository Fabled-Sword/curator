"""What an account without `curate` may see: the one definition.

Editors and admins see the whole library. Everyone else (viewers, including a
viewer allowed to tag) sees a picture only when all of these hold:

- it isn't kept from viewers (`image_record.kept_from_viewers`);
- it isn't presentation chrome: a banner or an editor screenshot;
- something an editor or admin owns is released to them and has opened:
  - the picture's artist (`item_release.artist_id`),
  - a collection the picture is in, owned by an editor or admin, that they
    can read (owner, editor, or a release that reaches them), or
  - a post the picture is in whose release reaches them
    (`item_release.release_post_id`). Only editors and admins write and
    release posts (api/release_posts.py), so a post's author isn't checked.

A collection a viewer owns grants nothing: it shows each person who opens it
only what that person can already see, so early access can't leak through a
viewer's share.

Every read of pictures for a signed-in account goes through `image_visible`
with the account's id bound in, or through `viewer_id` returning None for an
account that sees everything. Nothing else decides.
"""

from __future__ import annotations

from quart import g, jsonify, request
from sqlalchemy import and_, exists, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from ..capabilities import CURATE, allows, capabilities_of
from ..extensions import get_session
from ..models import (
    ROLES,
    Collection,
    ImageRecord,
    ItemRelease,
    ReleasePost,
    ReleasePostImage,
    Tag,
    UserAccount,
    collection_image,
    image_tag,
)
from .sharing import collection_readable, post_readable, release_reaches

# The presentation chrome viewers never see. `wip` stays: unfinished art is
# often what an early-access audience is for.
VIEWER_HIDDEN_SYSTEM_TAGS = ("banner", "editor screenshot")

# The roles whose collections and releases can open pictures to viewers.
CURATOR_ROLES = tuple(r for r in ROLES if CURATE in capabilities_of(r, None))


def viewer_id(account) -> int | None:
    """The id to filter a request's pictures by, or None when the account
    sees the whole library (it curates). `account` is the signed-in account
    (gate's g.account)."""
    if account is None:
        raise ValueError("visibility needs the signed-in account")
    return None if allows(account.role, account.can_tag, CURATE) else account.id


def owned_by_a_curator(owner_col):
    return exists().where(UserAccount.id == owner_col, UserAccount.role.in_(CURATOR_ROLES))


def image_visible(uid: int):
    """A clause on ImageRecord: the picture is visible to the account `uid`."""
    artist_released = exists().where(
        ItemRelease.artist_id == ImageRecord.artist_id, release_reaches(uid),
    )
    in_a_readable_collection = exists().where(
        collection_image.c.image_record_id == ImageRecord.id,
        Collection.id == collection_image.c.collection_id,
        owned_by_a_curator(Collection.user_id),
        collection_readable(uid),
    )
    in_a_released_post = exists().where(
        ReleasePostImage.image_id == ImageRecord.id,
        ReleasePost.id == ReleasePostImage.release_post_id,
        post_readable(uid),
    )
    return and_(
        fit_for_viewers(),
        or_(artist_released, in_a_readable_collection, in_a_released_post),
    )


def fit_for_viewers():
    """A clause on ImageRecord: the picture may be shown to anyone who isn't
    an editor or admin, once something opens it to them. It isn't kept from
    viewers and isn't presentation chrome. Share links (services/
    share_links.py) show exactly these pictures of their item."""
    chrome = exists().where(
        image_tag.c.image_record_id == ImageRecord.id,
        Tag.id == image_tag.c.tag_id,
        Tag.is_system.is_(True),
        Tag.name.in_(VIEWER_HIDDEN_SYSTEM_TAGS),
    )
    return and_(ImageRecord.kept_from_viewers.is_(False), ~chrome)


def collection_open_to(collection_id: int, uid: int):
    """The collection exists and `uid` can read it: filtering by a collection
    you can't read finds nothing, so a count never says what is in it."""
    return exists().where(Collection.id == collection_id, collection_readable(uid))


def tag_on_a_seen_picture(tag_id: int, uid: int):
    """The tag is on a picture `uid` can see, or (for a fandom) one of its
    characters is."""
    member = select(Tag.id).where(or_(Tag.id == tag_id, Tag.fandom_id == tag_id))
    return exists().where(
        image_tag.c.image_record_id == ImageRecord.id,
        image_tag.c.tag_id.in_(member),
        image_visible(uid),
    )


def seen(uid: int | None):
    """A clause on ImageRecord: the picture is one `uid` sees. Always true for
    None (an account that sees everything)."""
    return true() if uid is None else image_visible(uid)


def scope(stmt, uid: int | None):
    """`stmt` (selecting from image_record) narrowed to what `uid` sees;
    unchanged for None (an account that sees everything)."""
    return stmt if uid is None else stmt.where(image_visible(uid))


async def can_see_image(session: AsyncSession, image_id: int, uid: int | None) -> bool:
    if uid is None:
        return (await session.get(ImageRecord, image_id)) is not None
    found = await session.execute(
        select(ImageRecord.id).where(ImageRecord.id == image_id, image_visible(uid))
    )
    return found.first() is not None


async def refuse_a_hidden_image():
    """A blueprint's before_request: answers 404 to a request whose URL names
    an `image_id` the signed-in account can't see, the same answer as for a
    picture that doesn't exist. Requests without an account (the GPU agent,
    signed in by its token) pass."""
    image_id = (request.view_args or {}).get("image_id")
    account = g.get("account")
    if image_id is None or account is None:
        return None
    uid = viewer_id(account)
    if uid is None:
        return None
    async with get_session() as session:
        if await can_see_image(session, image_id, uid):
            return None
    return jsonify({"error": "not found"}), 404


async def only_visible(session: AsyncSession, image_ids: list[int], uid: int | None) -> list[int]:
    """The ones of `image_ids` that `uid` sees, in the order given; for a
    request acting on a selection, which keeps only what the caller can see."""
    seen = await visible_ids(session, image_ids, uid)
    return [i for i in image_ids if i in seen]


async def visible_ids(session: AsyncSession, image_ids: list[int], uid: int | None) -> set[int]:
    """The ones of `image_ids` that `uid` sees (all that exist, for None)."""
    if not image_ids:
        return set()
    stmt = scope(select(ImageRecord.id).where(ImageRecord.id.in_(image_ids)), uid)
    return set((await session.execute(stmt)).scalars())
