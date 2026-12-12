"""The text in pictures: what a text reader on the GPU agent found in each
picture (lines with their boxes, and the text joined for searching), one row
per picture and reader; and the setting that turns reading on.

Revision ID: 0165
Revises: 0164
Create Date: 2026-12-04

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0165"
down_revision = "0164"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "picture_text",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("image_record_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reader", sa.String(32), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("lines", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("seconds", sa.Float(), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("image_record_id", "reader",
                            name="uq_picture_text_image_reader"),
    )
    op.add_column(
        "ml_settings",
        sa.Column("text_reading_enabled", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("ml_settings", "text_reading_enabled")
    op.drop_table("picture_text")
