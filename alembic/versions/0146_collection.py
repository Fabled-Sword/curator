"""Collections: named groups of pictures with no creator.

Revision ID: 0146
Revises: 0145
Create Date: 2026-11-24

"""
import sqlalchemy as sa
from alembic import op

revision = "0146"
down_revision = "0145"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "collection",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("slug", sa.String(120), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "uq_collection_name", "collection", [sa.text("lower(name)")], unique=True,
    )
    op.create_table(
        "collection_image",
        sa.Column(
            "collection_id", sa.Integer(),
            sa.ForeignKey("collection.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column(
            "image_record_id", sa.Integer(),
            sa.ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column(
            "added_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_collection_image_image", "collection_image", ["image_record_id", "collection_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_collection_image_image", table_name="collection_image")
    op.drop_table("collection_image")
    op.drop_index("uq_collection_name", table_name="collection")
    op.drop_table("collection")
