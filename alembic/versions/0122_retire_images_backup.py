"""Retire the images tarball backup.

Images and attachments are backed up off-site, one object per file
(backup_blob). The tarball of /images that this replaces is gone, with its
retention setting, its path column, and any runs it left.

Revision ID: 0122
Revises: 0121
Create Date: 2026-11-08

"""
import sqlalchemy as sa
from alembic import op

revision = "0122"
down_revision = "0121"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM backup_run WHERE kind = 'images'")
    op.drop_column("backup_run", "tar_path")
    op.drop_column("import_settings", "backup_images_keep_last_n")


def downgrade() -> None:
    op.add_column("import_settings", sa.Column(
        "backup_images_keep_last_n", sa.Integer(), nullable=False, server_default="3"))
    op.add_column("backup_run", sa.Column("tar_path", sa.Text(), nullable=True))
