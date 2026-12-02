"""Sidecar tags as suggestions: a switch per source, and dismissals of new tags.

Revision ID: 0148
Revises: 0147
Create Date: 2026-11-25

"""
import sqlalchemy as sa
from alembic import op

revision = "0148"
down_revision = "0147"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ml_settings",
        sa.Column(
            "sidecar_post_tags_enabled", sa.Boolean(), nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "ml_settings",
        sa.Column(
            "sidecar_hydrus_tags_enabled", sa.Boolean(), nullable=False,
            server_default=sa.false(),
        ),
    )
    op.create_table(
        "sidecar_tag_rejection",
        sa.Column(
            "image_record_id", sa.Integer(),
            sa.ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("key", sa.String(220), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("sidecar_tag_rejection")
    op.drop_column("ml_settings", "sidecar_hydrus_tags_enabled")
    op.drop_column("ml_settings", "sidecar_post_tags_enabled")
