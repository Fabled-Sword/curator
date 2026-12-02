"""The single-color filter's default becomes near-total: 0.95 → 0.995.

At 0.95 the filter rejected line art: a pencil doodle on white is
mostly white, and five of Wrenfield's Discord doodles were skipped on import as
"single color", leaving their posts with text and no image. The predicate now
samples real pixels instead of a blurred thumbnail, and the default only
calls an image blank when it essentially is one.

A stored 0.95 is the old default, so it moves with it. Any other value was
chosen by hand and is left alone.

Revision ID: 0116
Revises: 0115
Create Date: 2026-09-28

"""
from alembic import op

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("import_settings", "single_color_threshold", server_default="0.995")
    op.execute(
        "UPDATE import_settings SET single_color_threshold = 0.995 "
        "WHERE single_color_threshold = 0.95"
    )


def downgrade() -> None:
    op.alter_column("import_settings", "single_color_threshold", server_default="0.95")
