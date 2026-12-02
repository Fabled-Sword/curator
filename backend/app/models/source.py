"""Source — where an artist's posts come from: one platform account or channel
(a Patreon page, a Discord channel), named by its URL. A post and the pictures
it brought in point at their source; an artist can have several.
"""

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


class Source(Base):
    __tablename__ = "source"

    __table_args__ = (
        # One row per (artist, platform, url): importing another post from the
        # same account finds this row rather than adding a second. Named
        # explicitly because the naming convention would render it
        # `uq_source_artist_id`, which is not what the database has.
        UniqueConstraint(
            "artist_id", "platform", "url", name="uq_source_artist_platform_url"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("artist.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(64), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    # What the source is called on its platform, where the URL alone doesn't
    # say (a Discord link is two numbers). NULL when no sidecar has named it.
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    artist = relationship("Artist", back_populates="sources")
