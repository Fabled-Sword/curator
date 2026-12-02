"""Posts an editor writes to show pictures to viewers: a title, a body, the
pictures in order and a cover.

A post is released like an artist or a collection, through `item_release`
rows naming it (`release_post_id`): to one account, a group, or everyone
signed in, each from a date. A post with no release is a draft; one whose
releases haven't opened yet is scheduled. Whoever a post is released to sees
its pictures through it (services/visibility.py), as they would through a
released collection.

These are kept apart from `post`, which records what was downloaded from a
platform; a release post is Curator's own.

The body is plain text: blank lines between paragraphs, **bold**, *italic*,
[a link](https://example.com) and bare http(s) links. It is rendered to safe
HTML by services/post_writing.py; no HTML the author types reaches the page.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

MAX_POST_TITLE = 200
# A long newsletter fits; a pasted novel doesn't.
MAX_POST_BODY = 50_000
# A post shows its pictures on one page.
MAX_POST_IMAGES = 500


class ReleasePost(Base):
    __tablename__ = "release_post"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    title: Mapped[str] = mapped_column(String(MAX_POST_TITLE), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    cover_image_id: Mapped[int | None] = mapped_column(
        ForeignKey("image_record.id", ondelete="SET NULL"), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
        onupdate=func.now(),
    )


class ReleasePostImage(Base):
    """A picture in a post, at its place in the post's order (0 first)."""

    __tablename__ = "release_post_image"

    release_post_id: Mapped[int] = mapped_column(
        ForeignKey("release_post.id", ondelete="CASCADE"), primary_key=True,
    )
    image_id: Mapped[int] = mapped_column(
        ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True, index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
