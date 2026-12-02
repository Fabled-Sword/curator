"""The size cap for share copies ("Save for sharing").

Revision ID: 0144
Revises: 0143
Create Date: 2026-11-24

"""
import sqlalchemy as sa
from alembic import op

revision = "0144"
down_revision = "0143"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "import_settings",
        sa.Column("share_max_mb", sa.Integer(), nullable=False, server_default="10"),
    )


def downgrade() -> None:
    op.drop_column("import_settings", "share_max_mb")
