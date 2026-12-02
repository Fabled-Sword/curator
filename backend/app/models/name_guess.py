"""NameGuess — a character or series name an anime tagger guessed for a
picture, or for one figure in it, with the tagger's confidence.

A guess is a suggestion to show the person tagging, never a tag. Nothing that
trains, builds character references, auto-applies or retracts tags reads this
table, so a wrong guess cannot spread. Each tagger's guesses for a picture are
replaced as a set when it runs on that picture again.

The name is the tagger's own spelling (Danbooru style, e.g.
`power_(chainsaw_man)`). Matching it to a Curator tag happens where the guess is
shown.

A figure guess keeps the figure's box as well as its region id: figures are
re-detected when the picture is processed again, which removes the old region,
and the box still places the guess on the picture.
"""

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

# The two kinds of name a tagger guesses.
NAME_CATEGORIES = ("character", "copyright")


class NameGuess(Base):
    __tablename__ = "name_guess"
    __table_args__ = (
        Index("ix_name_guess_image_model", "image_record_id", "model"),
        Index("ix_name_guess_name", "name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    image_record_id: Mapped[int] = mapped_column(
        ForeignKey("image_record.id", ondelete="CASCADE"), nullable=False,
    )
    # The figure this guess is for; NULL for a guess about the whole picture.
    region_id: Mapped[int | None] = mapped_column(
        ForeignKey("image_region.id", ondelete="SET NULL"), nullable=True,
    )
    # The figure's normalized box (x, y, w, h); NULL for the whole picture.
    rx: Mapped[float | None] = mapped_column(Float, nullable=True)
    ry: Mapped[float | None] = mapped_column(Float, nullable=True)
    rw: Mapped[float | None] = mapped_column(Float, nullable=True)
    rh: Mapped[float | None] = mapped_column(Float, nullable=True)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # 'character' or 'copyright' (the series or franchise).
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
