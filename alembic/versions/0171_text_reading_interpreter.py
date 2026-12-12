"""Reading the text in pictures with the translation service too: its switch,
and a reason column for a picture a reader could not read.

Revision ID: 0171
Revises: 0170
Create Date: 2026-12-12

"""
import sqlalchemy as sa
from alembic import op

revision = "0171"
down_revision = "0170"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ml_settings",
        sa.Column(
            "text_reading_interpreter_enabled", sa.Boolean(),
            nullable=False, server_default="false",
        ),
    )
    op.add_column("picture_text", sa.Column("error", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("picture_text", "error")
    op.drop_column("ml_settings", "text_reading_interpreter_enabled")
