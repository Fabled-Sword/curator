"""SavedSearch — a gallery filter kept under a name, by the account that saved it.

Each account sees and changes only its own (`user_id`); sharing pictures with
others is what collections are for. A search saved before accounts existed
has no owner until the first account is made, which takes it
(services.auth.adopt_unowned).

`query` holds the gallery's URL query for the filter (the same keys the
gallery address bar carries: tag_id, tag_or, artist_id, date_from, describe…),
so opening a saved search is opening the gallery at that address, and its
picture count is always the live answer, never a stored list.

A pinned search shows as a chip at the top of the gallery, in `position`
order. `last_opened_at` is when it was last opened; pictures that came into
the library after that count as new.
"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class SavedSearch(Base):
    __tablename__ = "saved_search"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    query: Mapped[dict] = mapped_column(JSON, nullable=False)
    pinned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    position: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# An account's names are unique regardless of case, so it can't have both
# "Rain" and "rain"; two accounts may each have a "Rain".
Index(
    "uq_saved_search_owner_name", SavedSearch.user_id, func.lower(SavedSearch.name),
    unique=True,
)
