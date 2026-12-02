"""import_settings: a bandwidth limit for uploads to the off-site backup bucket.

In megabits per second; 0 means no limit. Every install starts at 200 Mbit/s,
which leaves room on a gigabit link for everything else the server does.

Revision ID: 0120
Revises: 0119
Create Date: 2026-11-07

"""
import sqlalchemy as sa
from alembic import op

revision = "0120"
down_revision = "0119"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "import_settings",
        sa.Column(
            "backup_upload_limit_mbps", sa.Integer(), nullable=False, server_default="200",
        ),
    )


def downgrade() -> None:
    op.drop_column("import_settings", "backup_upload_limit_mbps")
