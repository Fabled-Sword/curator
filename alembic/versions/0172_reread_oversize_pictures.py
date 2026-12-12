"""Read again the pictures the translation service refused as over its upload
limit: they are now sent as a copy that fits under it.

Revision ID: 0172
Revises: 0171
Create Date: 2026-12-12

"""
from alembic import op

revision = "0172"
down_revision = "0171"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A picture's refusal is kept so it is not sent again; removing these lets
    # the reading sweep pick the pictures up as unread.
    op.execute(
        "DELETE FROM picture_text "
        "WHERE reader = 'interpreter' AND error LIKE 'HTTP 413%'"
    )


def downgrade() -> None:
    # Nothing to restore: the pictures are read again either way.
    pass
