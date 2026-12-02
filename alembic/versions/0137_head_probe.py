"""CCIP embeddings of head boxes, kept apart from the character references for
measuring head-crop identification.

Revision ID: 0137
Revises: 0136
Create Date: 2026-11-19

"""
import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0137"
down_revision = "0136"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "head_probe",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("image_record_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="CASCADE"), nullable=False),
        sa.Column("region_id", sa.Integer(),
                  sa.ForeignKey("image_region.id", ondelete="SET NULL"), nullable=True),
        sa.Column("rx", sa.Float(), nullable=False),
        sa.Column("ry", sa.Float(), nullable=False),
        sa.Column("rw", sa.Float(), nullable=False),
        sa.Column("rh", sa.Float(), nullable=False),
        sa.Column("label", sa.String(16), nullable=False),
        sa.Column("ccip_embedding", Vector(768), nullable=False),
        sa.Column("embedding_version", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_head_probe_image_record_id", "head_probe", ["image_record_id"])


def downgrade() -> None:
    op.drop_index("ix_head_probe_image_record_id", table_name="head_probe")
    op.drop_table("head_probe")
