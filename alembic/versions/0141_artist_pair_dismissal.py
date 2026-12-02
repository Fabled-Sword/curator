"""Pairs of artists the operator has said are different people, so the
possible-duplicates list leaves them out.

Revision ID: 0141
Revises: 0140
Create Date: 2026-11-21

"""
import sqlalchemy as sa
from alembic import op

revision = "0141"
down_revision = "0140"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artist_pair_dismissal",
        sa.Column("low_id", sa.Integer(),
                  sa.ForeignKey("artist.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("high_id", sa.Integer(),
                  sa.ForeignKey("artist.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.CheckConstraint("low_id < high_id", name="ck_artist_pair_dismissal_ordered"),
    )
    op.create_index("ix_artist_pair_dismissal_high_id", "artist_pair_dismissal", ["high_id"])


def downgrade() -> None:
    op.drop_index("ix_artist_pair_dismissal_high_id", table_name="artist_pair_dismissal")
    op.drop_table("artist_pair_dismissal")
