"""Who can see or change a shared item: a collection's owner, its editors, and
the releases that open it to accounts, groups or everyone signed in.

Every query that lists or loads a collection for someone goes through these
clauses, with the caller's account id bound in (rule: owner + direct shares +
group shares, enforced here and nowhere else).

- `collection_readable(uid)`: the owner, an editor (named, or through a group),
  or a release that reaches the account and has opened (`available_from` has
  passed). A scheduled release opens nothing until its date.
- `collection_editable(uid)`: the owner or an editor.
- `access(...)`: "owner", "edit", "view" or None, for one collection.

`release_reaches(uid)` is the audience test on an item_release row, shared
by every item kind that is released.
"""

from __future__ import annotations

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Collection,
    CollectionEditor,
    ItemRelease,
    ReleasePost,
    account_group_member,
)


def _groups_of(uid: int):
    return select(account_group_member.c.group_id).where(account_group_member.c.user_id == uid)


def release_reaches(uid: int):
    """An item_release row whose audience includes the account, and which has
    opened: named for it, for one of its groups, or for everyone signed in."""
    return and_(
        ItemRelease.available_from <= func.now(),
        or_(
            ItemRelease.user_id == uid,
            ItemRelease.group_id.in_(_groups_of(uid)),
            and_(ItemRelease.user_id.is_(None), ItemRelease.group_id.is_(None)),
        ),
    )


def _editor_reaches(uid: int):
    return or_(
        CollectionEditor.user_id == uid,
        CollectionEditor.group_id.in_(_groups_of(uid)),
    )


def collection_editable(uid: int):
    return or_(
        Collection.user_id == uid,
        exists().where(CollectionEditor.collection_id == Collection.id, _editor_reaches(uid)),
    )


def collection_readable(uid: int):
    return or_(
        collection_editable(uid),
        exists().where(ItemRelease.collection_id == Collection.id, release_reaches(uid)),
    )


def post_readable(uid: int):
    """A clause on ReleasePost: a release of the post reaches the account and
    has opened. Editors and admins read every post; this is for the rest."""
    return exists().where(ItemRelease.release_post_id == ReleasePost.id, release_reaches(uid))


async def access(session: AsyncSession, collection_id: int, uid: int) -> str | None:
    """What the account may do with the collection: "owner", "edit", "view",
    or None when it can't see it at all (the caller answers 404, so a
    collection someone can't see is indistinguishable from none)."""
    row = (await session.execute(
        select(
            Collection.user_id == uid,
            collection_editable(uid),
            collection_readable(uid),
        ).where(Collection.id == collection_id)
    )).first()
    if row is None:
        return None
    owner, editable, readable = row
    if owner:
        return "owner"
    if editable:
        return "edit"
    return "view" if readable else None


async def accesses(session: AsyncSession, collection_ids: list[int], uid: int) -> dict[int, str]:
    """`access` for several collections at once, leaving out the unreadable."""
    if not collection_ids:
        return {}
    rows = await session.execute(
        select(Collection.id, Collection.user_id == uid, collection_editable(uid))
        .where(Collection.id.in_(collection_ids), collection_readable(uid))
    )
    return {
        cid: "owner" if owner else "edit" if editable else "view"
        for cid, owner, editable in rows
    }
