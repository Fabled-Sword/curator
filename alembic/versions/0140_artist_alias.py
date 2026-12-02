"""Other names an artist is known by, so an import finds the artist it
already has instead of creating a second one.

Revision ID: 0140
Revises: 0139
Create Date: 2026-11-21

"""
import sqlalchemy as sa
from alembic import op

revision = "0140"
down_revision = "0139"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artist_alias",
        sa.Column("key", sa.String(255), primary_key=True),
        sa.Column("artist_id", sa.Integer(),
                  sa.ForeignKey("artist.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_artist_alias_artist", "artist_alias", ["artist_id"])


def downgrade() -> None:
    op.drop_index("ix_artist_alias_artist", table_name="artist_alias")
    op.drop_table("artist_alias")
