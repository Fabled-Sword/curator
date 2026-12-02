"""When the first admin finished or skipped the guided setup.

Revision ID: 0151
Revises: 0150
Create Date: 2026-11-25

An install that already holds pictures was set up before the guide existed,
so it starts with the guide done; an empty one starts with it waiting.
"""
import sqlalchemy as sa
from alembic import op

revision = "0151"
down_revision = "0150"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "auth_settings",
        sa.Column("setup_guide_done_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE auth_settings SET setup_guide_done_at = now() "
        "WHERE EXISTS (SELECT 1 FROM image_record)"
    )


def downgrade() -> None:
    op.drop_column("auth_settings", "setup_guide_done_at")
