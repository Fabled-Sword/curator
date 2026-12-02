"""Artist profiles: a bio, links, a banner and an avatar, and an own-work mark.

Revision ID: 0158
Revises: 0157
Create Date: 2026-11-26

The banner and avatar are pictures from the library; removing the picture
clears the choice.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0158"
down_revision = "0157"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("artist", sa.Column("bio", sa.Text(), nullable=False, server_default=""))
    op.add_column(
        "artist",
        sa.Column("links", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    for column in ("banner_image_id", "avatar_image_id"):
        op.add_column(
            "artist",
            sa.Column(
                column, sa.Integer(),
                sa.ForeignKey("image_record.id", ondelete="SET NULL"), nullable=True,
            ),
        )
    op.add_column(
        "artist",
        sa.Column("own_work", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    for column in ("own_work", "avatar_image_id", "banner_image_id", "links", "bio"):
        op.drop_column("artist", column)
