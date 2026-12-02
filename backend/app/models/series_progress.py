"""SeriesProgress — where each account is in each series it has read.

One row per (account, series), holding the page the reader last showed. The
page is kept as the picture (image_id), so a series reordered after you read
it still opens on the page you were looking at. `page` is that page's place in
the series when it was saved, the fallback when the picture has since left
the series. Chapter read marks are derived from this row: a chapter is read
once the saved page is past its last page.
"""

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class SeriesProgress(Base):
    __tablename__ = "series_progress"
    __table_args__ = (
        UniqueConstraint("account_id", "series_tag_id", name="uq_series_progress_account_series"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False,
    )
    series_tag_id: Mapped[int] = mapped_column(
        ForeignKey("tag.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    image_id: Mapped[int | None] = mapped_column(
        ForeignKey("image_record.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
        onupdate=func.now(),
    )
