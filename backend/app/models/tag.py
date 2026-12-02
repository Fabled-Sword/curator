"""Tag + ImageTag association.

Tags carry a ``kind`` enum and (for kind='character') an optional
``fandom_id`` FK to another tag of kind='fandom'. The uniqueness key is
(name, kind, COALESCE(fandom_id, 0)) so the same name can exist across
different kinds and the same character name can exist in different fandoms.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    false,
    func,
    text,
)
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


class TagKind(StrEnum):
    artist = "artist"
    character = "character"
    fandom = "fandom"
    general = "general"
    series = "series"
    archive = "archive"
    post = "post"
    # `meta` and `rating` retired (alembic 0023).
    # No `artist` kind — artists are first-class entities
    # via Artist/Source rows now, not tags — but the enum value stays
    # to keep historic tag rows queryable.


# The seeded system tags (migration 0075). Two behavior groups:
#   CHROME (banner): clusters on UI chrome, not content → HIDDEN from the default
#     gallery + from similarity; auto-applied via the sweep's chrome mode.
#   PROCESS (wip, editor screenshot): real-but-unfinished art / program screenshots
#     → SHOWN in the gallery, but excluded from the Explore
#     rabbit-hole; auto-applied via the sweep's process mode (provisional source,
#     ring-loud review guard).
# ALL three are excluded from OTHER concepts' head/CCIP training (training-hygiene,
# keyed on is_system); a system tag's OWN head trains on them — that's what makes
# auto-flagging work.
SYSTEM_TAG_NAMES = ("wip", "banner", "editor screenshot")
CHROME_SYSTEM_TAGS = ("banner",)
PROCESS_SYSTEM_TAGS = ("wip", "editor screenshot")
WIP_SYSTEM_TAG = "wip"

image_tag = Table(
    "image_tag",
    Base.metadata,
    Column(
        "image_record_id",
        ForeignKey("image_record.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("tag_id", ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True),
    Column("source", String(32), nullable=False, default="manual", server_default="manual"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The PK is (image_record_id, tag_id), which leads with the WRONG column
    # for the two things that matter most here: the gallery's tag
    # filter (tag_query.py builds `image_tag.c.tag_id == tid`) and the
    # ON DELETE CASCADE from tag, which has to find a tag's rows to remove
    # them. Without this index both scan the largest table in the schema.
    Index("ix_image_tag_tag_id", "tag_id"),
)


class Tag(Base):
    __tablename__ = "tag"
    __table_args__ = (
        # alembic 0002. An EXPRESSION index — COALESCE cannot be expressed as a
        # UniqueConstraint, which is why it only ever existed in a migration.
        Index("uq_tag_name_kind_fandom", "name", "kind", text("COALESCE(fandom_id, 0)"),
              unique=True),
        CheckConstraint(
            "(fandom_id IS NULL) OR (kind = 'character')",
            # Bare name: Base.metadata's naming convention prepends
            # ck_<table>_. Pre-prefixing it here doubles the prefix — see
            # alembic 0088, which renames the four constraints that shipped
            # that way.
            name="fandom_requires_character",
        ),
        CheckConstraint(
            "locked_pages IS NULL OR locked_pages IN ('show', 'skip')",
            name="locked_pages_choice",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[TagKind] = mapped_column(
        SQLEnum(TagKind, name="tag_kind", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=TagKind.general,
        server_default="general",
    )
    fandom_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # System tags ship with FC (wip / banner / editor screenshot, seeded in
    # migration 0075) and drive the training-hygiene exclusions: images
    # carrying one are excluded from OTHER concepts' head training and from
    # CCIP identity references. The mechanism keys on these exact rows, so
    # they're protected from rename/merge-away/re-fandom in TagService.
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    # A series only: whether readers see the pages they can't open yet,
    # blurred ('show'), or the series skips them ('skip'). NULL follows the
    # site default, ImportSettings.series_show_locked_pages.
    locked_pages: Mapped[str | None] = mapped_column(String(8), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    images = relationship("ImageRecord", secondary=image_tag, backref="tags")
    fandom = relationship("Tag", remote_side="Tag.id", foreign_keys=[fandom_id])
