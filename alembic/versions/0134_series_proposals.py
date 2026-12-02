"""Series Curator finds in an artist's post titles, and the switch that lets
a new post join its series on its own.

Revision ID: 0134
Revises: 0133
Create Date: 2026-11-18

"""
import sqlalchemy as sa
from alembic import op

revision = "0134"
down_revision = "0133"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "series_proposal",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("artist_id", sa.Integer(),
                  sa.ForeignKey("artist.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("post_ids", sa.JSON(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("series_tag_id", sa.Integer(),
                  sa.ForeignKey("tag.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("artist_id", "key", name="uq_series_proposal_artist_key"),
    )
    op.create_index("ix_series_proposal_artist_id", "series_proposal", ["artist_id"])
    op.create_index("ix_series_proposal_status", "series_proposal", ["status"])
    op.add_column("import_settings", sa.Column(
        "series_autojoin_enabled", sa.Boolean(), nullable=False, server_default="true",
    ))


def downgrade() -> None:
    op.drop_column("import_settings", "series_autojoin_enabled")
    op.drop_table("series_proposal")
