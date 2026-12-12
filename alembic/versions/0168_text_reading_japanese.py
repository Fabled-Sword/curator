"""The switch that has the GPU agent re-read Japanese pages with manga-ocr.

Revision ID: 0168
Revises: 0167
Create Date: 2026-12-04

"""
import sqlalchemy as sa
from alembic import op

revision = "0168"
down_revision = "0167"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ml_settings",
        sa.Column("text_reading_japanese_enabled", sa.Boolean(), nullable=False,
                  server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("ml_settings", "text_reading_japanese_enabled")
