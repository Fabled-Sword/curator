"""SeriesProposal — a series Curator found in one artist's post titles.

The detector groups an artist's posts that share a name and carry numbers
("Lighthouse #1", "#2", "#3") into a proposal. The operator makes it a series
or dismisses it. A proposal is kept after either, so a dismissed one stays
dismissed on the next scan and an accepted one knows which posts it has
already taken in: a new post with the same name joins its series, and a post
the operator removed from the series is not put back.

status is a plain string (no Postgres ENUM): pending | accepted | dismissed.
"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class SeriesProposal(Base):
    __tablename__ = "series_proposal"
    __table_args__ = (
        UniqueConstraint("artist_id", "key", name="uq_series_proposal_artist_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("artist.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The name the posts share, lower-cased with punctuation out.
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # The posts in reading order. Once accepted: every post the series has
    # taken in, including any the operator later removed from it.
    post_ids: Mapped[list] = mapped_column(JSON, nullable=False)
    # How much of an unbroken run the posts' numbers make, 0..1.
    score: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="pending", index=True
    )
    series_tag_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
