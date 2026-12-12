"""PictureText — the words a text reader found in a picture: each line with
its box and the reader's confidence, and all of them joined for searching.

The GPU agent's 'text' task fills it (see services/ml/picture_text.py). Each
reader keeps one row per picture, so reading a picture again replaces that
reader's row instead of adding to it, and a second reader (one better at a
single language, say) can sit beside the first without overwriting it.

`model` records exactly which models and library read it, so a later, better
reader can find the pictures read by an older one.
"""

from datetime import datetime

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class PictureText(Base):
    __tablename__ = "picture_text"
    __table_args__ = (
        UniqueConstraint("image_record_id", "reader", name="uq_picture_text_image_reader"),
        Index(
            "ix_picture_text_language_waiting", "id",
            postgresql_where=text("language_checked_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    image_record_id: Mapped[int] = mapped_column(
        ForeignKey("image_record.id", ondelete="CASCADE"), nullable=False,
    )
    # Which reader, as a short key: 'ppocr' (PP-OCRv5, every language it
    # reads), 'manga-ocr' (Japanese pages again), 'interpreter' (the
    # translation service's /v1/ocr).
    reader: Mapped[str] = mapped_column(String(32), nullable=False)
    # The reader's models and library version, e.g.
    # 'PP-OCRv5 server det+rec · RapidOCR 3.10.0'.
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    # [{text, score, box}], in the order the reader found them. `box` is the
    # line's four corners as [x, y] fractions of the picture's width and
    # height, so it places the line on the picture at any display size.
    lines: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"),
    )
    # Every line's text joined by newlines: what a text search looks in.
    text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # Why the reader could not read the picture (the translation service
    # refused it, or its file is gone), or null when it was read. A row with a
    # reason holds no text, and keeps the picture from being sent again.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Seconds the reader spent on the picture (the agent's GPU, or the
    # translation service's CPU).
    seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    # The language of this text, as Interpreter detected it, and Interpreter's
    # confidence in that, exactly as it reported them: Curator detects no
    # language itself. Whoever uses the language decides how much confidence
    # it needs, so a changed threshold never means asking again.
    # language_checked_at is null until Interpreter has been asked; a picture
    # with no readable line is checked without asking and keeps no language.
    # Reading the picture again clears all four, so the new text is asked.
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    language_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # How Interpreter answered: 'detect' when asked through /v1/detect; through
    # translate, its engine, where 'none' means it passed the text through
    # untranslated (already the target language, or a detection below its own
    # confidence floor).
    language_engine: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # How many letters Interpreter's answer rests on (/v1/detect's `chars`);
    # null when it was asked through translate, which does not say. A
    # Latin-script language named from a few letters is not trusted
    # (interpreter_client.MIN_LATIN_CHARS).
    language_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    language_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
