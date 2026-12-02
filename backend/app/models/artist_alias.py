"""ArtistAlias — another name one artist is known by.

An import names a new artist after the folder its files arrive in, and an
upstream service may name that folder by the creator's handle
(`wrenfieldart`) rather than the name Curator already has (`Wrenfield`). Each
alias points such a name at the artist it belongs to, so the import files
the pictures under that artist instead of creating a second one.

Merging artist B into artist A saves B's name and slug here as aliases of A.

`key` is the name folded by `services.artist_merge.fold_artist_name`
(lowercase, letters and digits only), so "KASUGA MINORI", "kasuga-minori"
and "KasugaMinori" are one alias.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ArtistAlias(Base):
    __tablename__ = "artist_alias"
    __table_args__ = (Index("ix_artist_alias_artist", "artist_id"),)

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("artist.id", ondelete="CASCADE"), nullable=False
    )
    # The name as it was seen, for showing the alias to the operator.
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
