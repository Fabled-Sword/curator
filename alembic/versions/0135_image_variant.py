"""Pictures that are near-identical copies of an earlier one by the same
artist, so the stacked gallery can fold them under it.

Revision ID: 0135
Revises: 0134
Create Date: 2026-11-18

"""
import sqlalchemy as sa
from alembic import op

revision = "0135"
down_revision = "0134"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_variant",
        sa.Column("image_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("lead_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="CASCADE"), nullable=False),
    )
    op.create_index("ix_image_variant_lead_id", "image_variant", ["lead_id"])


def downgrade() -> None:
    op.drop_index("ix_image_variant_lead_id", table_name="image_variant")
    op.drop_table("image_variant")
