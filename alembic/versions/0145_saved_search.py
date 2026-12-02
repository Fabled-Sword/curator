"""Saved searches: a gallery filter kept under a name, pinnable to the gallery.

Revision ID: 0145
Revises: 0144
Create Date: 2026-11-24

"""
import sqlalchemy as sa
from alembic import op

revision = "0145"
down_revision = "0144"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_search",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("query", sa.JSON(), nullable=False),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "uq_saved_search_name", "saved_search", [sa.text("lower(name)")], unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_saved_search_name", table_name="saved_search")
    op.drop_table("saved_search")
