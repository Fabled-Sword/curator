"""Remember what an imported file looked like, so a changed one is re-read.

import_task.fingerprint holds the file's mtime and size and its sidecar's
mtime when the scan queued it. A quick scan compares it with the folder and
re-queues a path whose sidecar, post record or bytes changed, with
import_task.refresh set so the import updates the image it already holds.
Existing rows keep a NULL fingerprint and are not re-read.

Revision ID: 0128
Revises: 0127
Create Date: 2026-11-14

"""
import sqlalchemy as sa
from alembic import op

revision = "0128"
down_revision = "0127"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_task", sa.Column("fingerprint", sa.Text(), nullable=True))
    op.add_column("import_task", sa.Column(
        "refresh", sa.Boolean(), nullable=False, server_default="false"))


def downgrade() -> None:
    op.drop_column("import_task", "refresh")
    op.drop_column("import_task", "fingerprint")
