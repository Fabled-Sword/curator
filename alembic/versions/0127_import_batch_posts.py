"""Count the post records an import batch filed.

An import folder can hold a post's own record (`_post.json`) beside its
files, or alone for a post with no files. The scan now imports those
records too, and import_batch.posts counts how many it filed, beside the
existing imported / attachments / skipped / failed counters.

Revision ID: 0127
Revises: 0126
Create Date: 2026-11-14

"""
import sqlalchemy as sa
from alembic import op

revision = "0127"
down_revision = "0126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_batch", sa.Column(
        "posts", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("import_batch", "posts")
