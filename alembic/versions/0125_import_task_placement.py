"""How each imported file reached the library: linked or copied.

import_task.placement records whether the importer gave the library a hard
link to the import folder's file (no extra space, the folder left as it was)
or had to copy it because the two sit on different mounts. Existing rows stay
NULL: every file imported before this was copied.

Revision ID: 0125
Revises: 0124
Create Date: 2026-11-14

"""
import sqlalchemy as sa
from alembic import op

revision = "0125"
down_revision = "0124"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_task", sa.Column(
        "placement", sa.String(8), nullable=True))
    op.create_check_constraint(
        op.f("ck_import_task_placement"), "import_task",
        "placement IN ('linked', 'copied')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_import_task_placement"), "import_task", type_="check")
    op.drop_column("import_task", "placement")
