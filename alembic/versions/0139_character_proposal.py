"""Look-alike groups of untagged pictures offered to the operator to name,
the pictures the operator took out of a group, and what the groups were last
built from.

Revision ID: 0139
Revises: 0138
Create Date: 2026-11-21

"""
import sqlalchemy as sa
from alembic import op

revision = "0139"
down_revision = "0138"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ml_settings",
        sa.Column("character_groups_signature", sa.String(64), nullable=True),
    )
    op.create_table(
        "character_proposal",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("image_ids", sa.JSON(), nullable=False),
        sa.Column("region_ids", sa.JSON(), nullable=False),
        sa.Column("n_pictures", sa.Integer(), nullable=False),
        sa.Column("n_artists", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cohesion", sa.Float(), nullable=False, server_default="0"),
        sa.Column("near_tag_id", sa.Integer(),
                  sa.ForeignKey("tag.id", ondelete="SET NULL"), nullable=True),
        sa.Column("near_score", sa.Float(), nullable=True),
        sa.Column("name_votes", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("tag_id", sa.Integer(),
                  sa.ForeignKey("tag.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_character_proposal_status", "character_proposal", ["status"])
    op.create_table(
        "character_proposal_exclusion",
        sa.Column("proposal_id", sa.Integer(),
                  sa.ForeignKey("character_proposal.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("image_record_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("character_proposal_exclusion")
    op.drop_index("ix_character_proposal_status", table_name="character_proposal")
    op.drop_table("character_proposal")
    op.drop_column("ml_settings", "character_groups_signature")
