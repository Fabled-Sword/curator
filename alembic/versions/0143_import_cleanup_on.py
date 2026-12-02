"""Removing imported files from the import folder is on by default.

An install that added the setting switched off has it switched on; the
Import folder card turns it off.

Revision ID: 0143
Revises: 0142
Create Date: 2026-11-22

"""
import sqlalchemy as sa
from alembic import op

revision = "0143"
down_revision = "0142"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("import_settings", "import_cleanup_enabled", server_default=sa.true())
    op.execute("UPDATE import_settings SET import_cleanup_enabled = true")


def downgrade() -> None:
    op.alter_column("import_settings", "import_cleanup_enabled", server_default=sa.false())
