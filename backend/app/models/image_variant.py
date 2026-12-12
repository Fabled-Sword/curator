"""ImageVariant — a picture that is a near-identical copy of one its artist
posted earlier, in another post: a high-resolution pack, a repost, a fixed
upload.

The stacked gallery shows one copy (the lead: the one in the operator's
preferred language, else the earliest) and folds the others under it, so a
repost or a translation doesn't fill a second tile. Nothing is merged or
deleted: with stacking off every picture shows as before. The variant fold
rebuilds these rows from the perceptual hashes; a picture with no earlier
copy has no row.
"""

from sqlalchemy import ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ImageVariant(Base):
    __tablename__ = "image_variant"

    image_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True,
    )
    lead_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("image_record.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
