"""Posts an editor writes and releases to viewers.

Revision ID: 0156
Revises: 0155
Create Date: 2026-11-26

"""
import sqlalchemy as sa
from alembic import op

revision = "0156"
down_revision = "0155"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "release_post",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(),
                  sa.ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("cover_image_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_release_post_user_id", "release_post", ["user_id"])
    op.create_table(
        "release_post_image",
        sa.Column("release_post_id", sa.Integer(),
                  sa.ForeignKey("release_post.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("image_id", sa.Integer(),
                  sa.ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
    )
    op.create_index("ix_release_post_image_image_id", "release_post_image", ["image_id"])

    op.add_column("item_release", sa.Column(
        "release_post_id", sa.Integer(),
        sa.ForeignKey("release_post.id", ondelete="CASCADE"), nullable=True,
    ))
    op.drop_constraint("ck_item_release_one_item", "item_release", type_="check")
    op.create_check_constraint(
        "ck_item_release_one_item", "item_release",
        "num_nonnulls(artist_id, collection_id, release_post_id) = 1",
    )
    op.create_index(
        "ix_item_release_release_post", "item_release", ["release_post_id"],
        postgresql_where=sa.text("release_post_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_item_release_release_post", table_name="item_release")
    op.execute("DELETE FROM item_release WHERE release_post_id IS NOT NULL")
    op.drop_constraint("ck_item_release_one_item", "item_release", type_="check")
    op.create_check_constraint(
        "ck_item_release_one_item", "item_release",
        "num_nonnulls(artist_id, collection_id) = 1",
    )
    op.drop_column("item_release", "release_post_id")
    op.drop_index("ix_release_post_image_image_id", table_name="release_post_image")
    op.drop_table("release_post_image")
    op.drop_index("ix_release_post_user_id", table_name="release_post")
    op.drop_table("release_post")
