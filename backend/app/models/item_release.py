"""Releases: who an artist's pictures, a collection or a post are shown to,
and from when.

One row releases one item (an artist, a collection or a post) to one audience: one
account (`user_id`), one group (`group_id`), or every signed-in account (both
NULL). `available_from` is when it opens to that audience. Several rows on one
item make a schedule, such as a group from the 1st and everyone from the 15th;
a row whose date hasn't come yet is "scheduled" and opens nothing.

Who may make releases is the item's business (api/collections.py for
collections); what a release lets a viewer see is services/sharing.py.

`collection_editor` is the other half of sharing a collection: the accounts
or groups that may add and remove its pictures and rename it. An editor can
always see the collection; only its owner shares it or deletes it.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ItemRelease(Base):
    __tablename__ = "item_release"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(artist_id, collection_id, release_post_id) = 1", name="one_item",
        ),
        CheckConstraint("num_nonnulls(user_id, group_id) <= 1", name="one_audience"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    artist_id: Mapped[int | None] = mapped_column(
        ForeignKey("artist.id", ondelete="CASCADE"), nullable=True,
    )
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection.id", ondelete="CASCADE"), nullable=True,
    )
    release_post_id: Mapped[int | None] = mapped_column(
        ForeignKey("release_post.id", ondelete="CASCADE"), nullable=True,
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True,
    )
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("account_group.id", ondelete="CASCADE"), nullable=True,
    )
    available_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )


# One per item kind, each led by its item: "who is this released to" is the
# question every visibility check asks of an item.
Index(
    "ix_item_release_artist", ItemRelease.artist_id,
    postgresql_where=ItemRelease.artist_id.isnot(None),
)
Index(
    "ix_item_release_collection", ItemRelease.collection_id,
    postgresql_where=ItemRelease.collection_id.isnot(None),
)
Index(
    "ix_item_release_release_post", ItemRelease.release_post_id,
    postgresql_where=ItemRelease.release_post_id.isnot(None),
)


class CollectionEditor(Base):
    __tablename__ = "collection_editor"
    __table_args__ = (
        CheckConstraint("num_nonnulls(user_id, group_id) = 1", name="one_editor"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    collection_id: Mapped[int] = mapped_column(
        ForeignKey("collection.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True,
    )
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("account_group.id", ondelete="CASCADE"), nullable=True,
    )
