"""The languages the operator reads, most preferred first: the stacked gallery
puts the copy of a translated picture in the first of them on top.

Revision ID: 0167
Revises: 0166
Create Date: 2026-12-04

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0167"
down_revision = "0166"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "import_settings",
        sa.Column("preferred_languages", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    op.drop_column("import_settings", "preferred_languages")
