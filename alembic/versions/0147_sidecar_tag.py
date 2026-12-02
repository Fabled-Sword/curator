"""Sidecar tags: tags another tool wrote beside a picture, offered as suggestions.

Revision ID: 0147
Revises: 0146
Create Date: 2026-11-25

"""
import sqlalchemy as sa
from alembic import op

revision = "0147"
down_revision = "0146"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sidecar_tag",
        sa.Column(
            "image_record_id", sa.Integer(),
            sa.ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("source", sa.String(16), primary_key=True),
        sa.Column("name", sa.String(200), primary_key=True),
        sa.CheckConstraint("source in ('hydrus')", name="ck_sidecar_tag_source"),
    )


def downgrade() -> None:
    op.drop_table("sidecar_tag")
