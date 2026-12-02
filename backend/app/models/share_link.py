"""Share links: anyone holding the link sees one collection or one post,
read-only, without an account (api/shared.py serves it at /s/<token>).

The link's token is shown once, when it is made; only its SHA-256 is kept,
as for sessions and invites. A link names one item (`collection_id` or
`release_post_id`), may stop working at `expires_at`, and stops for good
once `revoked_at` is set. Deleting the item deletes its links.

What a link shows is the item's pictures minus those kept from viewers and
presentation chrome (services/share_links.py). It honours the item's
schedule: while the item has releases and none has opened yet, the link
says when it opens and shows nothing else.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

# A name for the link in the list of links, such as where it was posted.
MAX_LINK_LABEL = 80


class ShareLink(Base):
    __tablename__ = "share_link"
    __table_args__ = (
        CheckConstraint("num_nonnulls(collection_id, release_post_id) = 1", name="one_item"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection.id", ondelete="CASCADE"), nullable=True,
    )
    release_post_id: Mapped[int | None] = mapped_column(
        ForeignKey("release_post.id", ondelete="CASCADE"), nullable=True,
    )
    label: Mapped[str] = mapped_column(String(MAX_LINK_LABEL), nullable=False, server_default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


Index(
    "ix_share_link_collection", ShareLink.collection_id,
    postgresql_where=ShareLink.collection_id.isnot(None),
)
Index(
    "ix_share_link_release_post", ShareLink.release_post_id,
    postgresql_where=ShareLink.release_post_id.isnot(None),
)
