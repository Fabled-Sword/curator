"""Search by description gets an on/off switch.

Revision ID: 0160
Revises: 0159
Create Date: 2026-11-30

"""
import sqlalchemy as sa
from alembic import op

revision = "0160"
down_revision = "0159"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ml_settings",
        sa.Column(
            "describe_search_enabled", sa.Boolean(), nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.drop_column("ml_settings", "describe_search_enabled")
