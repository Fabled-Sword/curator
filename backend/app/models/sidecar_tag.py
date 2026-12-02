"""sidecar_tag — tags another tool wrote beside a picture, kept to be offered
as suggestions and never applied on their own.

Today the one source is a Hydrus export folder's sidecars (`x.jpg.txt`, one
tag per line, or `x.jpg.json`). The platform's own post tags are not copied
here: they are read from the stored post record on each provenance row
(`image_provenance.captured_metadata`), which every download and import keeps.

A re-export of the same file replaces that picture's rows for its source, so
a tag removed in Hydrus stops being suggested.
"""

from sqlalchemy import CheckConstraint, Column, ForeignKey, String, Table

from .base import Base

MAX_SIDECAR_TAG = 200

# Where a sidecar tag came from. A new value needs its CHECK widened in the
# same migration that adds it.
SIDECAR_SOURCES = ("hydrus",)

sidecar_tag = Table(
    "sidecar_tag",
    Base.metadata,
    Column(
        "image_record_id",
        ForeignKey("image_record.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("source", String(16), primary_key=True),
    Column("name", String(MAX_SIDECAR_TAG), primary_key=True),
    CheckConstraint("source in ('hydrus')", name="source"),
)

# A sidecar tag dismissed on one picture that names no existing tag, keyed
# `kind:name` lowercased (`general:blue sky`). A dismissed sidecar tag that
# does name an existing tag is a TagSuggestionRejection instead, like any
# other suggestion.
MAX_SIDECAR_KEY = 220

sidecar_tag_rejection = Table(
    "sidecar_tag_rejection",
    Base.metadata,
    Column(
        "image_record_id",
        ForeignKey("image_record.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("key", String(MAX_SIDECAR_KEY), primary_key=True),
)
