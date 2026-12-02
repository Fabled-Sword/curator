"""Watch the import folder.

import_settings.import_watch_enabled turns on a scan of the import folder
every few minutes, so files another tool writes there are imported without a
manual trigger. Off for existing installs, which keep scanning on demand.

Revision ID: 0126
Revises: 0125
Create Date: 2026-11-14

"""
import sqlalchemy as sa
from alembic import op

revision = "0126"
down_revision = "0125"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_settings", sa.Column(
        "import_watch_enabled", sa.Boolean(), nullable=False,
        server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column("import_settings", "import_watch_enabled")
