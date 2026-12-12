"""SmallerCopyPair — a picture the library holds twice, found by a
`smaller_copies` library audit: a smaller copy, and the larger copy that would
take its place.

The audit compares each still picture in a copy group (image_variant) with the
group's largest, using the check import uses for near-duplicates
(utils/phash.same_picture), and records each match here for the operator to
review. `keep` is the operator's answer for one pair: a kept copy stays when
the audit is applied. Rows go with their audit run.
"""

from sqlalchemy import Boolean, Float, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class SmallerCopyPair(Base):
    __tablename__ = "smaller_copy_pair"

    audit_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("library_audit_run.id", ondelete="CASCADE"), primary_key=True,
    )
    copy_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True,
    )
    keeper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("image_record.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # The most different 32 px square's mean difference (phash.detail_diff),
    # shown beside the pair so a borderline match stands out.
    detail: Mapped[float] = mapped_column(Float, nullable=False)
    keep: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
