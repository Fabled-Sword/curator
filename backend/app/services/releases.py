"""Reading and replacing an item's releases (models/item_release.py): who an
artist or a collection is opened to, and from when.

A release body is a list of entries, each naming one audience and an optional
`available_from`:

    {"user_id": 3} | {"username": "mira"} | {"group_id": 2} | {"everyone": true}
    + "available_from": ISO 8601, or absent/null for now

Naming a group or everyone needs `curate` (the caller says whether it has it);
an account that only views releases to chosen accounts. The same audience
named twice keeps its earliest date.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AccountGroup, ItemRelease, UserAccount

Audience = tuple[str, int | None]


class NotAllowedError(Exception):
    """The caller may not name this audience; the message says why."""


def parse_when(raw) -> datetime | None:
    """An `available_from`: ISO 8601 (a time with no zone is UTC), or None
    for now. Raises ValueError for anything else."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("available_from must be a date and time, or null")
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        raise ValueError(f"available_from {raw!r} is not a date and time") from None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


async def parse_audience(
    session: AsyncSession, entry, *, curates: bool, everyone_ok: bool = True,
) -> Audience:
    """("account", id), ("group", id) or ("everyone", None) for one entry.
    Raises ValueError for a malformed entry or an unknown account or group,
    and NotAllowedError for a group or everyone from an account without curate."""
    if not isinstance(entry, dict):
        raise ValueError("each entry must be an object")
    if entry.get("everyone") is True:
        if not everyone_ok:
            raise ValueError("editors are accounts or groups, not everyone")
        if not curates:
            raise NotAllowedError("Opening it to everyone needs an editor or admin.")
        return "everyone", None
    if "group_id" in entry:
        if not curates:
            raise NotAllowedError("Sharing with a group needs an editor or admin.")
        gid = entry["group_id"]
        if isinstance(gid, bool) or not isinstance(gid, int) or (
            await session.get(AccountGroup, gid)) is None:
            raise ValueError(f"no such group: {gid!r}")
        return "group", gid
    if "username" in entry:
        name = entry["username"]
        uid = None
        if isinstance(name, str) and name.strip():
            uid = (await session.execute(
                select(UserAccount.id)
                .where(func.lower(UserAccount.username) == name.strip().lower())
            )).scalar_one_or_none()
        if uid is None:
            raise ValueError(f"no account is named {name!r}")
        return "account", uid
    if "user_id" in entry:
        uid = entry["user_id"]
        if isinstance(uid, bool) or not isinstance(uid, int) or (
            await session.get(UserAccount, uid)) is None:
            raise ValueError(f"no such account: {uid!r}")
        return "account", uid
    raise ValueError("each entry names a user_id, username, group_id or everyone")


async def parse_releases(
    session: AsyncSession, entries, *, curates: bool, besides: int | None = None,
) -> dict[Audience, datetime | None]:
    """A release body as {audience: available_from or None (now)}. `besides`
    is an account left out (the owner, who sees it anyway)."""
    if not isinstance(entries, list):
        raise ValueError("releases must be a list")
    out: dict[Audience, datetime | None] = {}
    for entry in entries:
        audience = await parse_audience(session, entry, curates=curates)
        if audience == ("account", besides):
            continue
        when = parse_when(entry.get("available_from"))
        if audience in out and (out[audience] is None or when is None):
            out[audience] = None
        elif audience in out:
            out[audience] = min(out[audience], when)
        else:
            out[audience] = when
    return out


async def replace_releases(
    session: AsyncSession, column, item_id: int,
    releases: dict[Audience, datetime | None], *, by: int,
) -> None:
    """Make `releases` the item's whole set. `column` names the item:
    ItemRelease.collection_id, artist_id or release_post_id."""
    await session.execute(delete(ItemRelease).where(column == item_id))
    for (kind, ident), when in releases.items():
        row = ItemRelease(
            created_by=by,
            user_id=ident if kind == "account" else None,
            group_id=ident if kind == "group" else None,
            **{column.key: item_id},
        )
        if when is not None:
            row.available_from = when
        session.add(row)
    await session.flush()


def who_json(uid, username, gid, group_name) -> dict:
    """An audience as the API answers it."""
    if uid is not None:
        return {"user_id": uid, "username": username}
    if gid is not None:
        return {"group_id": gid, "name": group_name}
    return {"everyone": True}


async def releases_json(session: AsyncSession, column, item_ids: list[int]) -> dict[int, list]:
    """Each item's releases, earliest first: who and `available_from`."""
    out: dict[int, list] = {i: [] for i in item_ids}
    if not item_ids:
        return out
    rows = await session.execute(
        select(column, ItemRelease.user_id, UserAccount.username,
               ItemRelease.group_id, AccountGroup.name, ItemRelease.available_from)
        .outerjoin(UserAccount, UserAccount.id == ItemRelease.user_id)
        .outerjoin(AccountGroup, AccountGroup.id == ItemRelease.group_id)
        .where(column.in_(item_ids))
        .order_by(ItemRelease.available_from, ItemRelease.id)
    )
    for item_id, uid, username, gid, group_name, when in rows:
        out[item_id].append({
            **who_json(uid, username, gid, group_name), "available_from": when.isoformat(),
        })
    return out
