"""Share links: one collection or post, read-only, for anyone with the link.

Revision ID: 0157
Revises: 0156
Create Date: 2026-11-26

"""
import sqlalchemy as sa
from alembic import op

revision = "0157"
down_revision = "0156"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "share_link",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("token_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("collection_id", sa.Integer(),
                  sa.ForeignKey("collection.id", ondelete="CASCADE"), nullable=True),
        sa.Column("release_post_id", sa.Integer(),
                  sa.ForeignKey("release_post.id", ondelete="CASCADE"), nullable=True),
        sa.Column("label", sa.String(80), nullable=False, server_default=""),
        sa.Column("created_by", sa.Integer(),
                  sa.ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "num_nonnulls(collection_id, release_post_id) = 1", name="ck_share_link_one_item",
        ),
    )
    op.create_index(
        "ix_share_link_collection", "share_link", ["collection_id"],
        postgresql_where=sa.text("collection_id IS NOT NULL"),
    )
    op.create_index(
        "ix_share_link_release_post", "share_link", ["release_post_id"],
        postgresql_where=sa.text("release_post_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_share_link_release_post", table_name="share_link")
    op.drop_index("ix_share_link_collection", table_name="share_link")
    op.drop_table("share_link")
