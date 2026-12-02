"""A size limit on external downloads.

import_settings.extdl_max_file_mb caps any one file fetched from a file host
(0 = no limit); a link with a file over it is skipped. external_link.
ignore_size_limit lets one link past the cap, set when the operator re-fetches
a link that was skipped for size.

Revision ID: 0123
Revises: 0122
Create Date: 2026-11-08

"""
import sqlalchemy as sa
from alembic import op

revision = "0123"
down_revision = "0122"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_settings", sa.Column(
        "extdl_max_file_mb", sa.Integer(), nullable=False, server_default="2048"))
    op.add_column("external_link", sa.Column(
        "ignore_size_limit", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column("external_link", "ignore_size_limit")
    op.drop_column("import_settings", "extdl_max_file_mb")
