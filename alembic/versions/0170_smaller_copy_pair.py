"""Pairs a smaller-copies library audit finds: a smaller copy of a picture and
the larger copy that would take its place, with the operator's answer per pair.

Revision ID: 0170
Revises: 0169
Create Date: 2026-12-09

"""
import sqlalchemy as sa
from alembic import op

revision = "0170"
down_revision = "0169"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "smaller_copy_pair",
        sa.Column("audit_id", sa.Integer(), nullable=False),
        sa.Column("copy_id", sa.Integer(), nullable=False),
        sa.Column("keeper_id", sa.Integer(), nullable=False),
        sa.Column("detail", sa.Float(), nullable=False),
        sa.Column("keep", sa.Boolean(), server_default="false", nullable=False),
        sa.ForeignKeyConstraint(
            ["audit_id"], ["library_audit_run.id"],
            name=op.f("fk_smaller_copy_pair_audit_id_library_audit_run"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["copy_id"], ["image_record.id"],
            name=op.f("fk_smaller_copy_pair_copy_id_image_record"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["keeper_id"], ["image_record.id"],
            name=op.f("fk_smaller_copy_pair_keeper_id_image_record"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("audit_id", "copy_id", name=op.f("pk_smaller_copy_pair")),
    )
    op.create_index(
        op.f("ix_smaller_copy_pair_keeper_id"), "smaller_copy_pair", ["keeper_id"], unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_smaller_copy_pair_keeper_id"), table_name="smaller_copy_pair")
    op.drop_table("smaller_copy_pair")
