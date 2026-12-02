"""Remove imported files from the import folder after a set number of days.

Revision ID: 0142
Revises: 0141
Create Date: 2026-11-22

"""
import sqlalchemy as sa
from alembic import op

revision = "0142"
down_revision = "0141"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_settings", sa.Column(
        "import_cleanup_enabled", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("import_settings", sa.Column(
        "import_cleanup_days", sa.Integer(), nullable=False, server_default="7"))
    op.add_column("import_settings", sa.Column(
        "import_cleanup_last_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("import_settings", sa.Column(
        "import_cleanup_last_removed", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("import_settings", "import_cleanup_last_removed")
    op.drop_column("import_settings", "import_cleanup_last_at")
    op.drop_column("import_settings", "import_cleanup_days")
    op.drop_column("import_settings", "import_cleanup_enabled")
