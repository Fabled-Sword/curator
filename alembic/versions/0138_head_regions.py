"""Head crops become image regions of kind 'head', and each character
prototype records whether it is a figure or a head.

The head embeddings already measured are copied into 'head' regions so those
pictures need no second pass, and the measurement table goes. The prototype
signature is cleared so the next refresh rebuilds every character with its
heads.

Revision ID: 0138
Revises: 0137
Create Date: 2026-11-20

"""
import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0138"
down_revision = "0137"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "character_prototype",
        sa.Column("kind", sa.String(8), nullable=False, server_default="figure"),
    )
    op.execute(
        """
        INSERT INTO image_region
            (image_record_id, kind, rx, ry, rw, rh, detector_version,
             embedding_version, ccip_embedding)
        SELECT image_record_id, 'head', rx, ry, rw, rh, 'booru:' || label,
               embedding_version, ccip_embedding
        FROM head_probe
        """
    )
    op.drop_index("ix_head_probe_image_record_id", table_name="head_probe")
    op.drop_table("head_probe")
    op.execute("UPDATE ml_settings SET ccip_ref_signature = NULL")


def downgrade() -> None:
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
    op.execute("DELETE FROM character_prototype WHERE kind = 'head'")
    op.execute("DELETE FROM image_region WHERE kind = 'head'")
    op.drop_column("character_prototype", "kind")
    op.execute("UPDATE ml_settings SET ccip_ref_signature = NULL")
