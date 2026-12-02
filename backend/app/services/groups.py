"""Groups of accounts: making, renaming and deleting them, and who is in each.

A group is an audience: art can be released to it ahead of every viewer. The
admin keeps them in Settings › People. An invite can name groups, and the
account it makes joins them (auth.join_with_invite).
"""

from __future__ import annotations

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    AccountGroup,
    UserAccount,
    account_group_member,
    clean_group_name,
    user_invite_group,
)
from .auth import AccountError


async def _name_free(session: AsyncSession, name: str, *, besides: int | None = None) -> str:
    """`name` cleaned, once it is known to be non-empty and not another
    group's name (ignoring case). Raises AccountError otherwise."""
    cleaned = clean_group_name(name) if isinstance(name, str) else ""
    if not cleaned:
        raise AccountError("A group needs a name.")
    taken = select(AccountGroup.id).where(func.lower(AccountGroup.name) == cleaned.lower())
    if besides is not None:
        taken = taken.where(AccountGroup.id != besides)
    if (await session.execute(taken)).first() is not None:
        raise AccountError(f"There is already a group called {cleaned}.")
    return cleaned


async def create_group(session: AsyncSession, name: str) -> AccountGroup:
    group = AccountGroup(name=await _name_free(session, name))
    session.add(group)
    await session.flush()
    return group


async def rename_group(session: AsyncSession, group: AccountGroup, name: str) -> None:
    group.name = await _name_free(session, name, besides=group.id)
    await session.flush()


async def _existing_ids(session: AsyncSession, model_id, ids: object, what: str) -> list[int]:
    """`ids` as a list of distinct ids that all exist in `model_id`'s table.
    Raises AccountError for anything that isn't a list of whole numbers, or
    names one that doesn't exist."""
    if not isinstance(ids, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in ids
    ):
        raise AccountError(f"{what} must be a list of ids.")
    wanted = sorted(set(ids))
    if not wanted:
        return []
    found = set((await session.execute(
        select(model_id).where(model_id.in_(wanted))
    )).scalars())
    missing = [i for i in wanted if i not in found]
    if missing:
        raise AccountError(f"No such {what.rstrip('s')}: {missing[0]}.")
    return wanted


async def set_members(session: AsyncSession, group: AccountGroup, user_ids: object) -> None:
    """Make exactly `user_ids` the group's members."""
    wanted = await _existing_ids(session, UserAccount.id, user_ids, "accounts")
    await session.execute(
        delete(account_group_member).where(account_group_member.c.group_id == group.id)
    )
    if wanted:
        await session.execute(insert(account_group_member), [
            {"group_id": group.id, "user_id": u} for u in wanted
        ])
    await session.flush()


async def check_group_ids(session: AsyncSession, group_ids: object) -> list[int]:
    """`group_ids` as distinct existing group ids, or AccountError."""
    return await _existing_ids(session, AccountGroup.id, group_ids, "groups")


async def set_invite_groups(session: AsyncSession, invite_id: int, group_ids: list[int]) -> None:
    if group_ids:
        await session.execute(insert(user_invite_group), [
            {"invite_id": invite_id, "group_id": g} for g in group_ids
        ])


async def invite_group_ids(session: AsyncSession, invite_ids: list[int]) -> dict[int, list[int]]:
    """Each invite's groups, by invite id."""
    out: dict[int, list[int]] = {i: [] for i in invite_ids}
    if invite_ids:
        rows = await session.execute(
            select(user_invite_group.c.invite_id, user_invite_group.c.group_id)
            .where(user_invite_group.c.invite_id.in_(invite_ids))
            .order_by(user_invite_group.c.group_id)
        )
        for invite_id, group_id in rows:
            out[invite_id].append(group_id)
    return out


async def list_groups(session: AsyncSession) -> list[dict]:
    """Every group, by name, with its members' account ids."""
    groups = (await session.execute(
        select(AccountGroup).order_by(func.lower(AccountGroup.name))
    )).scalars().all()
    members: dict[int, list[int]] = {g.id: [] for g in groups}
    rows = await session.execute(
        select(account_group_member.c.group_id, account_group_member.c.user_id)
        .order_by(account_group_member.c.user_id)
    )
    for group_id, user_id in rows:
        members[group_id].append(user_id)
    return [group_json(g, members[g.id]) for g in groups]


async def members_of(session: AsyncSession, group_id: int) -> list[int]:
    return list((await session.execute(
        select(account_group_member.c.user_id)
        .where(account_group_member.c.group_id == group_id)
        .order_by(account_group_member.c.user_id)
    )).scalars())


def group_json(group: AccountGroup, member_ids: list[int]) -> dict:
    return {"id": group.id, "name": group.name, "member_ids": member_ids}
