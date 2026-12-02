"""Each account's place in each series it reads.

Revision ID: 0161
Revises: 0160
Create Date: 2026-12-02

"""
import sqlalchemy as sa
from alembic import op

revision = "0161"
down_revision = "0160"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "series_progress",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "account_id", sa.Integer(),
            sa.ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "series_tag_id", sa.Integer(),
            sa.ForeignKey("tag.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "image_id", sa.Integer(),
            sa.ForeignKey("image_record.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "account_id", "series_tag_id", name="uq_series_progress_account_series",
        ),
    )
    op.create_index(
        "ix_series_progress_series_tag_id", "series_progress", ["series_tag_id"],
    )
    op.create_index("ix_series_progress_image_id", "series_progress", ["image_id"])


def downgrade() -> None:
    op.drop_table("series_progress")
