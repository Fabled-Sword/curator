"""ArtistPairDismissal — two artists the operator says are different people.

The possible-duplicates list (services.artist_duplicates) leaves a dismissed
pair out. The pair is stored lowest id first, so (a, b) and (b, a) are one
row.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ArtistPairDismissal(Base):
    __tablename__ = "artist_pair_dismissal"
    __table_args__ = (CheckConstraint("low_id < high_id", name="ordered"),)

    low_id: Mapped[int] = mapped_column(
        ForeignKey("artist.id", ondelete="CASCADE"), primary_key=True
    )
    high_id: Mapped[int] = mapped_column(
        ForeignKey("artist.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
