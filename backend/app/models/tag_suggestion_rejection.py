"""TagSuggestionRejection — per-image dismissed suggestions.

Prevents re-suggestion AND prevents allowlist auto-apply on that image.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class TagSuggestionRejection(Base):
    __tablename__ = "tag_suggestion_rejection"


    __table_args__ = (
        # Named explicitly; see tag_alias for why.
        Index("ix_tag_suggestion_rejection_tag", "tag_id"),
    )
    # Both FKs named explicitly. alembic 0003 used a hand-shortened `tsr`
    # prefix; the convention would render the full table name.
    image_record_id: Mapped[int] = mapped_column(
        ForeignKey(
            "image_record.id",
            ondelete="CASCADE",
            name="fk_tsr_image_record_id_image_record",
        ),
        primary_key=True,
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tag.id", ondelete="CASCADE", name="fk_tsr_tag_id_tag"),
        primary_key=True,
    )
    rejected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
