"""Artist — a creator: the gallery's ``artist:`` concept, owning the sources
their posts come from and the pictures those posts hold.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


class Artist(Base):
    __tablename__ = "artist"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Display name: freely editable, NON-unique (two real creators can share a
    # name). Decoupled from identity/storage in migration 0077 — renaming
    # touches ONLY this. Was unique until then.
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Storage/identity key: IMMUTABLE + unique. It names the artist's folder in
    # the library (content/<slug>/…), so it is set once at creation
    # (collision-suffixed) and NEVER changes — a rename must not move files.
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The profile (services/artist_profile.py), shown to everyone who can see
    # the artist. The bio is plain text, rendered to safe HTML when shown;
    # links are [{label, url}]. The banner and avatar are two of the artist's
    # own pictures.
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    links: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"),
    )
    # image_record points back at artist, so these keys close a loop; use_alter
    # lets the table order (tests' TRUNCATE and reseed) leave them out.
    banner_image_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("image_record.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    avatar_image_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("image_record.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    # The owner's own work: listed first for viewers and badged. It changes
    # nothing about who can see it; releases decide that.
    own_work: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    sources = relationship("Source", back_populates="artist", cascade="all, delete-orphan")
