"""A fresh install's import folder is /media/import, where the compose files put it.

The settings row is created by the first migration, so it took that
migration's default, `/import`. Later migrations moved the column's default
to `/media/import`, but a default only applies to a row created afterwards,
so a new install kept `/import`: a folder the shipped compose files never
mount, and an import that finds nothing.

This moves a stored `/import` to `/media/import`. A container that really has
a folder at `/import` keeps its setting, since someone mounted it on purpose.
Any other path was chosen by hand and is left alone.

Revision ID: 0159
Revises: 0158
Create Date: 2026-11-28

"""
import os

import sqlalchemy as sa
from alembic import op

revision = "0159"
down_revision = "0158"
branch_labels = None
depends_on = None

OLD, NEW = "/import", "/media/import"


def point_at_media_import(conn, folder_exists=os.path.isdir) -> None:
    if folder_exists(OLD):
        return
    conn.execute(
        sa.text("UPDATE import_settings SET import_scan_path = :new WHERE import_scan_path = :old"),
        {"old": OLD, "new": NEW},
    )


def upgrade() -> None:
    point_at_media_import(op.get_bind())


def downgrade() -> None:
    # Nothing to undo: /media/import is where every earlier release's
    # compose files mount the import folder too.
    pass
