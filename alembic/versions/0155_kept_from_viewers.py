"""A picture can be kept from viewers, whatever its artist's releases.

Revision ID: 0155
Revises: 0154
Create Date: 2026-11-26

"""
import sqlalchemy as sa
from alembic import op

revision = "0155"
down_revision = "0154"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "image_record",
        sa.Column("kept_from_viewers", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("image_record", "kept_from_viewers")
