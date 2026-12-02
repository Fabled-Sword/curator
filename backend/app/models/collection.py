"""Collection — a named group of pictures with no creator.

Memes, reaction images, references, wallpapers: pictures that belong together
by the user's say rather than by who made them or where they were posted. A
collection has a name and an optional description and nothing else. A picture
can be in several collections and keeps its own artist, posts and tags; a
collection is not a stand-in artist.

`slug` is the collection's folder name in the library (`_collections/<slug>/`)
for pictures imported into it, so it stays unique across every account.

A collection belongs to the account that made it (`user_id`); one made by the
import folder belongs to the first admin. Its owner shares it: editors may
change it (item_release.CollectionEditor), and releases open it to accounts,
groups or everyone signed in from a date (item_release.ItemRelease). Who sees
what is services/sharing.py. A collection made before accounts existed has no
owner until the first account is made, which takes it
(services.auth.adopt_unowned).

Deleting a collection removes only its membership rows (collection_image);
the pictures stay in the library.
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Table, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from ..utils.slug import slugify
from .base import Base

MAX_COLLECTION_NAME = 80

collection_image = Table(
    "collection_image",
    Base.metadata,
    Column(
        "collection_id",
        ForeignKey("collection.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "image_record_id",
        ForeignKey("image_record.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("added_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The PK leads with collection_id (a collection's pictures); this answers
    # the other direction (a picture's collections, and the gallery filter's
    # EXISTS per picture).
    Index("ix_collection_image_image", "image_record_id", "collection_id"),
)


class Collection(Base):
    __tablename__ = "collection"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True,
    )
    name: Mapped[str] = mapped_column(String(MAX_COLLECTION_NAME), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# An account's names are unique regardless of case, so it can't have both
# "Memes" and "memes"; two accounts may each have a "Memes".
Index(
    "uq_collection_owner_name", Collection.user_id, func.lower(Collection.name), unique=True,
)


def clean_collection_name(raw: str) -> str:
    """A collection name as it is stored: runs of whitespace collapsed to one
    space, trimmed, and cut to MAX_COLLECTION_NAME characters."""
    return " ".join(raw.split())[:MAX_COLLECTION_NAME].rstrip()


def slug_base(name: str) -> str:
    """The start of a collection's folder name, before any -2/-3 suffix. It is
    cut short enough that a suffix still fits the 120-character column, and is
    never empty ("collection" for a name that slugs to nothing)."""
    return slugify(name)[:110] or "collection"


def free_slug(base: str, taken: set[str]) -> str:
    """`base`, or base-2, base-3… — the first one not in `taken`. Two names can
    slug alike ("Memes!" and "Memes?" both give memes); each still needs a
    folder of its own."""
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug
