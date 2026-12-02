"""Groups: named sets of accounts an admin keeps in Settings › People.

A group is who something is released to: art can go to one group first and to
every viewer later. An account can be in several groups. An invite can name
groups (user_invite_group), and the account it makes joins them.

Deleting a group or an account removes only the membership rows.
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Index, String, Table, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

MAX_GROUP_NAME = 64

account_group_member = Table(
    "account_group_member",
    Base.metadata,
    Column("group_id", ForeignKey("account_group.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("user_account.id", ondelete="CASCADE"), primary_key=True),
    # The PK leads with group_id (a group's members); this answers the other
    # direction (an account's groups), which every visibility check asks.
    Index("ix_account_group_member_user", "user_id", "group_id"),
)

user_invite_group = Table(
    "user_invite_group",
    Base.metadata,
    Column("invite_id", ForeignKey("user_invite.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("account_group.id", ondelete="CASCADE"), primary_key=True),
)


class AccountGroup(Base):
    __tablename__ = "account_group"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(MAX_GROUP_NAME), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# Names are unique regardless of case, so "Patrons" and "patrons" can't both exist.
Index("uq_account_group_name", func.lower(AccountGroup.name), unique=True)


def clean_group_name(raw: str) -> str:
    """A group name as it is stored: runs of whitespace collapsed to one space,
    trimmed, and cut to MAX_GROUP_NAME characters."""
    return " ".join(raw.split())[:MAX_GROUP_NAME].rstrip()
