"""Collections have an owner, editors, and releases that open them from a date.

Revision ID: 0154
Revises: 0153
Create Date: 2026-11-26

Existing collections go to the first admin. On an install with no account yet
they stay unowned, and the first account made takes them. `item_release`
holds releases for artists too, which the artist page sets.
"""
import sqlalchemy as sa
from alembic import op

revision = "0154"
down_revision = "0153"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "collection",
        sa.Column(
            "user_id", sa.Integer(),
            sa.ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True,
        ),
    )
    op.execute(
        "UPDATE collection SET user_id = ("
        "SELECT id FROM user_account WHERE role = 'admin' "
        "ORDER BY created_at, id LIMIT 1)"
    )
    op.drop_index("uq_collection_name", table_name="collection")
    op.create_index(
        "uq_collection_owner_name", "collection",
        ["user_id", sa.text("lower(name)")], unique=True,
    )

    op.create_table(
        "item_release",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("artist_id", sa.Integer(),
                  sa.ForeignKey("artist.id", ondelete="CASCADE"), nullable=True),
        sa.Column("collection_id", sa.Integer(),
                  sa.ForeignKey("collection.id", ondelete="CASCADE"), nullable=True),
        sa.Column("user_id", sa.Integer(),
                  sa.ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True),
        sa.Column("group_id", sa.Integer(),
                  sa.ForeignKey("account_group.id", ondelete="CASCADE"), nullable=True),
        sa.Column("available_from", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("created_by", sa.Integer(),
                  sa.ForeignKey("user_account.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.CheckConstraint(
            "num_nonnulls(artist_id, collection_id) = 1", name="ck_item_release_one_item",
        ),
        sa.CheckConstraint(
            "num_nonnulls(user_id, group_id) <= 1", name="ck_item_release_one_audience",
        ),
    )
    op.create_index(
        "ix_item_release_artist", "item_release", ["artist_id"],
        postgresql_where=sa.text("artist_id IS NOT NULL"),
    )
    op.create_index(
        "ix_item_release_collection", "item_release", ["collection_id"],
        postgresql_where=sa.text("collection_id IS NOT NULL"),
    )

    op.create_table(
        "collection_editor",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("collection_id", sa.Integer(),
                  sa.ForeignKey("collection.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(),
                  sa.ForeignKey("user_account.id", ondelete="CASCADE"), nullable=True),
        sa.Column("group_id", sa.Integer(),
                  sa.ForeignKey("account_group.id", ondelete="CASCADE"), nullable=True),
        sa.CheckConstraint(
            "num_nonnulls(user_id, group_id) = 1", name="ck_collection_editor_one_editor",
        ),
    )
    op.create_index(
        "ix_collection_editor_collection_id", "collection_editor", ["collection_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_collection_editor_collection_id", table_name="collection_editor")
    op.drop_table("collection_editor")
    op.drop_index("ix_item_release_collection", table_name="item_release")
    op.drop_index("ix_item_release_artist", table_name="item_release")
    op.drop_table("item_release")
    op.drop_index("uq_collection_owner_name", table_name="collection")
    op.drop_column("collection", "user_id")
    op.create_index(
        "uq_collection_name", "collection", [sa.text("lower(name)")], unique=True,
    )
