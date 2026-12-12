"""Each picture's language: the language Interpreter detects in the text read
from a picture, with its confidence, the engine that answered and when.

Revision ID: 0166
Revises: 0165
Create Date: 2026-12-04

"""
import sqlalchemy as sa
from alembic import op

revision = "0166"
down_revision = "0165"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("picture_text", sa.Column("language", sa.String(16), nullable=True))
    op.add_column("picture_text", sa.Column("language_confidence", sa.Float(), nullable=True))
    op.add_column("picture_text", sa.Column("language_engine", sa.String(32), nullable=True))
    op.add_column(
        "picture_text",
        sa.Column("language_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    # The language sweep looks only for text Interpreter has not been asked
    # about, which is a small part of the table once the backlog is done.
    op.create_index(
        "ix_picture_text_language_waiting", "picture_text", ["id"],
        postgresql_where=sa.text("language_checked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_picture_text_language_waiting", table_name="picture_text")
    op.drop_column("picture_text", "language_checked_at")
    op.drop_column("picture_text", "language_engine")
    op.drop_column("picture_text", "language_confidence")
    op.drop_column("picture_text", "language")
